/* Execute the complete shipping consent client with isolated DOM/storage.
 * Script insertion is recorded; no network or third-party JavaScript runs. */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const KEY = 'neuro-analytics-consent-v1';
const ID = 'G-TEST123456';
const NOW = Date.parse('2026-12-04T12:00:00Z');
const MAX_AGE = 180 * 24 * 60 * 60 * 1000;
const copy = value => JSON.parse(JSON.stringify(value));
const consent = (choice = 'accepted', changes = {}) => ({
  version:1, measurement_id:ID, choice, saved_at:NOW - 1000,
  expires_at:NOW - 1000 + MAX_AGE, ...changes
});

function harness(options = {}) {
  const clock = {now:options.now ?? NOW};
  const requests = [], cookieWrites = [], timers = [], reloads = [];
  const events = new Map();
  const local = new Map(Object.entries(options.local || {}));
  const session = new Map(Object.entries(options.session || {}));
  const cookies = new Map(Object.entries(options.cookies || {}));
  const faults = {
    localRead:false, localWrite:false, localRemove:false,
    sessionRead:false, sessionWrite:false, sessionRemove:false,
    ...options.faults
  };
  let document;
  class Element {
    constructor(tag) {
      this.tagName = tag.toUpperCase(); this.children = []; this.attributes = {};
      this.dataset = {}; this.listeners = new Map(); this.hidden = false;
      this.textContent = ''; this.parentNode = null;
    }
    setAttribute(name, value) {
      this.attributes[name] = String(value);
      if (name === 'id' || name === 'src') this[name] = String(value);
      if (name === 'hidden') this.hidden = true;
      if (name.startsWith('data-')) this.dataset[name.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(value);
    }
    getAttribute(name) { return this.attributes[name] ?? this[name] ?? null; }
    append(...nodes) {
      for (const node of nodes) {
        if (typeof node === 'string') { this.textContent += node; continue; }
        node.parentNode = this; this.children.push(node);
        if (node.tagName === 'SCRIPT' && node.src) requests.push(node.src);
      }
    }
    appendChild(node) { this.append(node); return node; }
    addEventListener(type, handler) {
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(handler);
    }
    dispatchEvent(event) {
      event.target ||= this;
      for (const handler of this.listeners.get(event.type) || []) handler(event);
      return !event.defaultPrevented;
    }
    click() { this.dispatchEvent({type:'click', target:this, preventDefault() { this.defaultPrevented = true; }}); }
    focus() { document.activeElement = this; }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    querySelectorAll(selector) {
      const matches = node => selector.startsWith('#') ? node.id === selector.slice(1)
        : selector === 'button' ? node.tagName === 'BUTTON'
        : selector === 'script' ? node.tagName === 'SCRIPT'
        : false;
      const result = [];
      for (const child of this.children) {
        if (matches(child)) result.push(child);
        result.push(...child.querySelectorAll(selector));
      }
      return result;
    }
  }
  const head = new Element('head'), body = new Element('body');
  const config = new Element('script');
  config.id = 'analytics-config'; config.dataset.measurementId = options.id === undefined ? ID : options.id;
  head.append(config);
  const preferences = new Element('button'); preferences.id = 'analytics-preferences'; body.append(preferences);
  const location = new URL(options.url || 'https://neuroreadout.com/articles/42-paper?q=private#note');
  location.reload = () => reloads.push(true);
  const storage = (values, prefix) => ({
    getItem(key) { if (faults[prefix + 'Read']) throw new Error('Storage unavailable'); return values.get(key) ?? null; },
    setItem(key, value) { if (faults[prefix + 'Write']) throw new Error('Storage unavailable'); values.set(key, String(value)); },
    removeItem(key) { if (faults[prefix + 'Remove']) throw new Error('Storage unavailable'); values.delete(key); }
  });
  const localStorage = storage(local, 'local'), sessionStorage = storage(session, 'session');
  document = {
    head, body, documentElement:new Element('html'), readyState:'complete',
    referrer:options.referrer ?? 'https://search.example/results?private=history#section',
    title:'Private title must not reach analytics', currentScript:config,
    createElement:tag => new Element(tag), createTextNode:text => String(text),
    getElementById:id => head.querySelector('#' + id) || body.querySelector('#' + id),
    querySelector:selector => head.querySelector(selector) || body.querySelector(selector),
    querySelectorAll:selector => [...head.querySelectorAll(selector), ...body.querySelectorAll(selector)],
    addEventListener(type, handler) { if (!events.has(type)) events.set(type, []); events.get(type).push(handler); }
  };
  Object.defineProperty(document, 'cookie', {
    get:() => [...cookies].map(([key, value]) => key + '=' + value).join('; '),
    set:value => {
      cookieWrites.push(value);
      const [pair] = value.split(';'), separator = pair.indexOf('=');
      const name = pair.slice(0, separator).trim(), content = pair.slice(separator + 1);
      if (/max-age\s*=\s*0(?:;|$)/i.test(value) || /expires\s*=\s*(?:thu, 01 jan 1970|[^;]*1969)/i.test(value)) cookies.delete(name);
      else cookies.set(name, content);
    }
  });
  class ClockDate extends Date {
    constructor(...args) { super(...(args.length ? args : [clock.now])); }
    static now() { return clock.now; }
  }
  const context = {
    URL, Date:ClockDate, document, location, localStorage, sessionStorage,
    navigator:{}, console,
    setTimeout(callback, delay) { const timer = {callback, at:clock.now + Number(delay || 0), active:true}; timers.push(timer); return timer; },
    clearTimeout(timer) { if (timer) timer.active = false; },
    addEventListener(type, handler) { if (!events.has(type)) events.set(type, []); events.get(type).push(handler); },
    removeEventListener(type, handler) { events.set(type, (events.get(type) || []).filter(item => item !== handler)); }
  };
  context.window = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/analytics.js'), 'utf8'), context);
  return {
    context, document, requests, cookieWrites, cookies, local, session, faults, reloads, timers, clock,
    get:id => document.getElementById(id),
    click(id) {
      const element = document.getElementById(id);
      assert.ok(element, 'Missing #' + id);
      for (let node = element; node; node = node.parentNode) assert.equal(node.hidden, false, '#' + id + ' must be visible to click');
      element.click();
    },
    commands:() => (context.dataLayer || []).filter(value => value && typeof value.length === 'number').map(value => copy(Array.from(value))),
    storageEvent(value, key = KEY) {
      if (value === null) local.delete(key); else local.set(key, value);
      for (const callback of events.get('storage') || []) callback({key, newValue:value, storageArea:localStorage});
    },
    advance(milliseconds) {
      const destination = clock.now + milliseconds;
      let turns = 0;
      while (true) {
        const timer = timers.filter(value => value.active && value.at <= destination).sort((a, b) => a.at - b.at)[0];
        if (!timer) break;
        assert.ok(++turns < 100, 'Timer loop did not converge');
        timer.active = false; clock.now = timer.at; timer.callback();
      }
      clock.now = destination;
    }
  };
}

const pageViews = h => h.commands().filter(value => value[0] === 'event' && value[1] === 'page_view');
const googleScripts = h => h.requests.filter(value => value.startsWith('https://www.googletagmanager.com/gtag/js?'));
const consentCommands = h => h.commands().filter(value => value[0] === 'consent');
function assertGranted(h) {
  const latest = consentCommands(h).at(-1);
  assert.ok(latest);
  assert.equal(latest[2].analytics_storage, 'granted');
  for (const name of ['ad_storage', 'ad_user_data', 'ad_personalization']) assert.equal(latest[2][name], 'denied');
  assert.equal(h.context['ga-disable-' + ID], false);
}

test('analytics starts fully by default; closing the informational notice changes no tracking state', () => {
  const h = harness();
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
  assertGranted(h);
  assert.equal(h.get('analytics-consent').hidden, false);
  assert.equal(h.get('analytics-consent-title').textContent, 'We use cookies and analytics.');
  assert.equal(h.get('analytics-decline').hidden, true);
  const commands = h.commands();
  h.click('analytics-close');
  assert.equal(h.get('analytics-consent').hidden, true);
  assert.equal(h.local.has(KEY), false, 'Closing does not save an acknowledgement');
  assert.equal(h.session.has(KEY), false, 'Closing does not save an acknowledgement');
  assert.deepEqual(h.commands(), commands);
  assertGranted(h);
  h.click('analytics-preferences');
  assert.equal(h.get('analytics-decline').hidden, false);
  h.click('analytics-decline');
  assert.equal(h.context['ga-disable-' + ID], true);
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
  assert.equal(h.reloads.length, 1);
  assert.equal(JSON.parse(h.local.get(KEY)).choice, 'declined');
  const next = harness({local:Object.fromEntries(h.local), session:Object.fromEntries(h.session)});
  assert.equal(googleScripts(next).length, 0);
  assert.equal(pageViews(next).length, 0);
});

test('Got it only records acknowledgement; repeated clicks never add a tag, consent transition, or page view', () => {
  const h = harness();
  const before = h.commands();
  h.click('analytics-accept');
  assert.equal(h.get('analytics-consent').hidden, true);
  assert.deepEqual(h.commands(), before);
  h.click('analytics-preferences');
  h.click('analytics-accept');
  assert.deepEqual(h.commands(), before);
  assert.deepEqual(googleScripts(h), ['https://www.googletagmanager.com/gtag/js?id=' + ID]);
  assert.equal(h.document.head.children.find(node => node.src?.startsWith('https://www.googletagmanager.com/')).referrerPolicy, 'origin');
  assert.equal(pageViews(h).length, 1);
  const payload = pageViews(h)[0][2];
  assert.equal(payload.page_location, 'https://neuroreadout.com/articles/42-paper');
  assert.equal(payload.page_referrer, 'https://search.example');
  assert.equal(payload.page_title, 'NeuroReadout');
  assert.doesNotMatch(JSON.stringify(h.commands()), /private=history|q=private|#note|Private title/);
  const config = h.commands().find(value => value[0] === 'config');
  assert.equal(config[1], ID); assert.equal(config[2].send_page_view, false);
  assert.equal(config[2].allow_google_signals, false);
  assert.equal(config[2].allow_ad_personalization_signals, false);
  const global = h.commands().find(value => value[0] === 'set');
  assert.equal(global[1].send_page_view, false, 'Disable migrated Google tags automatic page views before config');
  assert.equal(global[1].page_location, payload.page_location);
  assert.equal(global[1].page_referrer, payload.page_referrer);
  for (const settings of [global[1], config[2]]) {
    assert.equal(settings.cookie_path, '/');
    assert.equal(settings.cookie_expires, MAX_AGE / 1000);
    assert.equal(settings.cookie_update, false);
  }
  assert.ok(h.commands().findIndex(value => value[0] === 'set') < h.commands().findIndex(value => value[0] === 'js'));
  const updates = consentCommands(h);
  assert.equal(updates.length, 1);
  assert.equal(updates[0][1], 'default');
  assertGranted(h);
  const saved = JSON.parse(h.local.get(KEY));
  assert.equal(saved.choice, 'accepted'); assert.equal(saved.measurement_id, ID);
  assert.equal(saved.version, 1); assert.ok(saved.expires_at - saved.saved_at <= MAX_AGE);
});

test('remembered acknowledgement starts once without a notice while remembered decline stays completely off', () => {
  const accepted = harness({local:{[KEY]:JSON.stringify(consent())}});
  assert.equal(googleScripts(accepted).length, 1);
  assert.equal(pageViews(accepted).length, 1);
  assertGranted(accepted);
  assert.equal(accepted.get('analytics-consent').hidden, true);
  const declined = harness({local:{[KEY]:JSON.stringify(consent('declined'))}});
  assert.equal(googleScripts(declined).length, 0);
  assert.equal(pageViews(declined).length, 0);
  assert.equal(declined.context['ga-disable-' + ID], true);
  assert.equal(declined.get('analytics-consent').hidden, true);
});

test('referrers are empty or origin-only and never retain credentials, searches, or fragments', () => {
  for (const [referrer, expected] of [
    ['', ''], ['not a URL', ''], ['javascript:alert(1)', ''],
    ['https://name:secret@search.example/private?q=health#notes', 'https://search.example']
  ]) {
    const h = harness({referrer, local:{[KEY]:JSON.stringify(consent())}});
    assert.equal(pageViews(h)[0][2].page_referrer, expected);
    assert.doesNotMatch(JSON.stringify(h.commands()), /name:secret|q=health|#notes/);
  }
});

test('malformed, expired, future, excessive-lifetime and wrong-property choices use full default tracking and show the notice', () => {
  const invalid = [
    '{broken', 'null', '[]',
    JSON.stringify(consent('accepted', {version:2})),
    JSON.stringify(consent('yes')),
    JSON.stringify(consent('accepted', {measurement_id:'G-OTHER12345'})),
    JSON.stringify(consent('accepted', {expires_at:NOW})),
    JSON.stringify(consent('declined', {expires_at:NOW})),
    JSON.stringify(consent('accepted', {saved_at:NOW + 60000, expires_at:NOW + MAX_AGE})),
    JSON.stringify(consent('accepted', {expires_at:NOW + MAX_AGE * 2})),
    JSON.stringify(consent('accepted', {saved_at:'yesterday'})),
    JSON.stringify(consent('accepted', {expires_at:String(NOW + 5000)})),
    JSON.stringify(consent('accepted', {saved_at:NOW - 1000.5})),
    JSON.stringify(consent('accepted', {expires_at:NOW - 2000}))
  ];
  for (const raw of invalid) {
    const h = harness({local:{[KEY]:raw}});
    assert.equal(googleScripts(h).length, 1, raw);
    assert.equal(pageViews(h).length, 1, raw);
    assertGranted(h);
    assert.equal(h.get('analytics-consent').hidden, false, raw);
  }
});

test('session storage remembers a consent choice when persistent storage is unavailable', () => {
  const h = harness({faults:{localRead:true, localWrite:true, localRemove:true}});
  h.click('analytics-accept');
  assert.equal(googleScripts(h).length, 1);
  assert.equal(JSON.parse(h.session.get(KEY)).choice, 'accepted');
  const next = harness({session:Object.fromEntries(h.session), faults:{localRead:true, localWrite:true, localRemove:true}});
  assert.equal(googleScripts(next).length, 1);
  assert.equal(pageViews(next).length, 1);
});

test('withdrawal disables analytics, clears only GA cookies, and durably prevents reloading the tag', () => {
  const h = harness({local:{[KEY]:JSON.stringify(consent())}, cookies:{_ga:'one', _ga_TEST123456:'two', _gid:'three', neuro_session:'keep', theme:'dark'}});
  h.click('analytics-preferences');
  h.click('analytics-decline');
  assert.equal(h.context['ga-disable-' + ID], true);
  assert.equal(h.commands().filter(value => value[0] === 'consent').at(-1)[2].analytics_storage, 'denied');
  assert.equal(JSON.parse(h.local.get(KEY)).choice, 'declined');
  assert.equal(h.cookies.has('_ga'), false);
  assert.equal(h.cookies.has('_ga_TEST123456'), false);
  assert.equal(h.cookies.get('_gid'), 'three', 'An unrelated legacy tracker cookie is not owned by this GA4 integration');
  assert.equal(h.cookies.get('neuro_session'), 'keep');
  assert.equal(h.cookies.get('theme'), 'dark');
  assert.equal(h.reloads.length, 1);
  const next = harness({local:Object.fromEntries(h.local), session:Object.fromEntries(h.session)});
  assert.equal(googleScripts(next).length, 0);
});

test('memory-only consent can be refused without reload when both storage areas reject writes', () => {
  const h = harness({faults:{localRead:true, localWrite:true, localRemove:true, sessionRead:true, sessionWrite:true, sessionRemove:true}});
  h.click('analytics-accept');
  assert.equal(googleScripts(h).length, 1);
  h.click('analytics-preferences'); h.click('analytics-decline');
  assert.equal(h.context['ga-disable-' + ID], true);
  assert.equal(h.reloads.length, 0);
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
});

test('quota failures keep analytics disabled without reload even when old choices can be removed', () => {
  for (const previous of [null, JSON.stringify(consent())]) {
    const stored = previous ? {[KEY]:previous} : {};
    const h = harness({local:stored, session:stored, faults:{localWrite:true, sessionWrite:true}});
    h.click('analytics-preferences'); h.click('analytics-decline');
    assert.equal(h.context['ga-disable-' + ID], true);
    assert.equal(consentCommands(h).at(-1)[2].analytics_storage, 'denied');
    assert.equal(h.local.has(KEY), false, 'Quota failure still permits removal');
    assert.equal(h.session.has(KEY), false, 'Quota failure still permits removal');
    assert.equal(h.reloads.length, 0, 'Reload with no saved refusal would re-enable default tracking');
    assert.equal(h.get('analytics-consent').hidden, false);
    assert.equal(h.get('analytics-status').textContent, 'Analytics is off. This choice could not be saved.');
    assert.equal(googleScripts(h).length, 1);
    assert.equal(pageViews(h).length, 1);
    h.advance(2147483647);
    assert.equal(h.context['ga-disable-' + ID], true, 'Memory refusal survives timer rescheduling');
    assert.equal(h.reloads.length, 0);
  }
});

test('a newer session refusal overrides an older persistent grant after a quota failure', () => {
  const h = harness({local:{[KEY]:JSON.stringify(consent())}});
  h.faults.localWrite = true; h.faults.localRemove = true;
  h.click('analytics-preferences'); h.click('analytics-decline');
  assert.equal(h.context['ga-disable-' + ID], true);
  assert.equal(JSON.parse(h.local.get(KEY)).choice, 'accepted', 'Fixture retains the old grant');
  assert.equal(JSON.parse(h.session.get(KEY)).choice, 'declined');
  assert.equal(h.reloads.length, 1);
  const next = harness({local:Object.fromEntries(h.local), session:Object.fromEntries(h.session)});
  assert.equal(googleScripts(next).length, 0);
  assert.equal(pageViews(next).length, 0);
});

test('memory-only consent can be accepted again after refusal without duplicating the loader or page view', () => {
  const h = harness({faults:{localRead:true, localWrite:true, localRemove:true, sessionRead:true, sessionWrite:true, sessionRemove:true}});
  h.click('analytics-accept'); h.click('analytics-preferences'); h.click('analytics-decline');
  assert.equal(h.context['ga-disable-' + ID], true);
  h.advance(1); h.click('analytics-accept');
  assert.equal(h.context['ga-disable-' + ID], false);
  assert.equal(h.commands().filter(value => value[0] === 'consent').at(-1)[2].analytics_storage, 'granted');
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
});

test('private routes do not initialize analytics even with remembered acceptance and a config tag', () => {
  for (const route of ['/admin', '/admin/', '/admin/pages', '/api/articles', '/library/', '/searches/', '/compare/', '/health', '/page-media/photo.png', '/static/app.js', '/robots.txt', '/sitemap-pages.xml', '/%61dmin', '/ADMIN/', '/%zz']) {
    const h = harness({url:'https://neuroreadout.com' + route, local:{[KEY]:JSON.stringify(consent())}});
    assert.equal(googleScripts(h).length, 0, route);
    assert.equal(pageViews(h).length, 0, route);
  }
});

test('invalid configuration never initializes analytics', () => {
  for (const id of ['', 'G-xx', 'UA-1234567', 'G-TEST<script>', 'G-' + 'A'.repeat(21)]) {
    const h = harness({id, local:{[KEY]:JSON.stringify(consent('accepted', {measurement_id:id}))}});
    assert.equal(googleScripts(h).length, 0, id);
    assert.equal(pageViews(h).length, 0, id);
  }
});

test('acknowledgement expiry reopens the notice without stopping or restarting analytics', () => {
  const h = harness({local:{[KEY]:JSON.stringify(consent('accepted', {expires_at:NOW + 20}))}});
  assert.equal(googleScripts(h).length, 1);
  const before = h.commands();
  h.advance(21);
  assertGranted(h);
  assert.deepEqual(h.commands(), before);
  assert.equal(h.reloads.length, 0);
  assert.equal(pageViews(h).length, 1);
  assert.equal(h.get('analytics-consent').hidden, false);
  const next = harness({now:NOW + 21, local:Object.fromEntries(h.local), session:Object.fromEntries(h.session)});
  assert.equal(googleScripts(next).length, 1);
  assert.equal(pageViews(next).length, 1);
  assertGranted(next);
  assert.equal(next.get('analytics-consent').hidden, false);
});

test('a saved disable choice stays off until its expiry, then defaults to full analytics with the notice', () => {
  const h = harness({local:{[KEY]:JSON.stringify(consent('declined', {expires_at:NOW + 20}))}});
  assert.equal(googleScripts(h).length, 0);
  h.advance(19);
  assert.equal(googleScripts(h).length, 0);
  h.advance(2);
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
  assertGranted(h);
  assert.equal(h.reloads.length, 0);
  assert.equal(h.get('analytics-consent').hidden, false);
});

test('withdrawal in another tab disables the active tracker and unrelated storage events do nothing', () => {
  const h = harness({local:{[KEY]:JSON.stringify(consent())}});
  h.storageEvent('unrelated value', 'neuro-workspace-v2');
  assert.notEqual(h.context['ga-disable-' + ID], true);
  h.storageEvent(JSON.stringify(consent('declined', {saved_at:NOW, expires_at:NOW + MAX_AGE})));
  assert.equal(h.context['ga-disable-' + ID], true);
  assert.equal(h.commands().filter(value => value[0] === 'consent').at(-1)[2].analytics_storage, 'denied');
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
});

test('clearing the choice in another tab restores the notice without interrupting default analytics', () => {
  const raw = JSON.stringify(consent());
  const h = harness({local:{[KEY]:raw}, session:{[KEY]:raw}});
  const before = h.commands();
  h.storageEvent(null);
  assertGranted(h);
  assert.equal(h.session.has(KEY), false);
  assert.deepEqual(h.commands(), before);
  assert.equal(h.reloads.length, 0);
  assert.equal(h.get('analytics-consent').hidden, false);
  const next = harness({local:Object.fromEntries(h.local), session:Object.fromEntries(h.session)});
  assert.equal(googleScripts(next).length, 1);
  assertGranted(next);
});

test('acknowledgement in another tab hides the notice without another page view or consent command', () => {
  const h = harness();
  const before = h.commands();
  h.storageEvent(JSON.stringify(consent()));
  assertGranted(h);
  assert.equal(h.get('analytics-consent').hidden, true);
  assert.deepEqual(h.commands(), before);
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
});

test('a saved opt-out can be re-enabled from Cookie settings and starts exactly once', () => {
  const h = harness({local:{[KEY]:JSON.stringify(consent('declined'))}});
  assert.equal(googleScripts(h).length, 0);
  h.click('analytics-preferences');
  h.click('analytics-accept');
  assertGranted(h);
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
  assert.equal(JSON.parse(h.local.get(KEY)).choice, 'accepted');
  const before = h.commands();
  h.click('analytics-preferences');
  h.click('analytics-accept');
  assert.deepEqual(h.commands(), before);
});

test('clearing a saved disable choice in another tab starts default analytics and shows the notice', () => {
  const raw = JSON.stringify(consent('declined'));
  const h = harness({local:{[KEY]:raw}, session:{[KEY]:raw}});
  assert.equal(googleScripts(h).length, 0);
  h.storageEvent(null);
  assertGranted(h);
  assert.equal(googleScripts(h).length, 1);
  assert.equal(pageViews(h).length, 1);
  assert.equal(h.get('analytics-consent').hidden, false);
  assert.equal(h.session.has(KEY), false);
  assert.equal(h.reloads.length, 0);
});
