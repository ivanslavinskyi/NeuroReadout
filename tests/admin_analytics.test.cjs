const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../static/admin-analytics.js'), 'utf8');
const clone = value => JSON.parse(JSON.stringify(value));
const flush = () => new Promise(resolve => setImmediate(resolve));

class Node {
  constructor() {
    this.value = ''; this.checked = false; this.disabled = false;
    this.hidden = false; this.textContent = ''; this.listeners = new Map();
  }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  emit(type, detail) {
    const event = {type, detail, preventDefault() {}, target:this};
    return Promise.all((this.listeners.get(type) || []).map(fn => fn(event)));
  }
  setAttribute(name, value) { this[name] = value; }
  focus() { this.focused = true; }
}

function harness() {
  const form = new Node(), measurement = new Node(), enabled = new Node();
  form.elements = {measurement_id:measurement, enabled};
  const nodes = {'#analytics-form':form};
  for (const id of ['analytics-save','analytics-reload','analytics-error','analytics-message']) nodes['#' + id] = new Node();
  const window = new Node(), requests = [];
  window.neuroAdmin = {signedIn:false, api(path, method='GET', body) {
    return new Promise((resolve, reject) => requests.push({path, method, body:body && clone(body), resolve, reject}));
  }};
  vm.runInNewContext(script, {window, document:{querySelector:selector => nodes[selector]}});
  const edit = async (id, on=false) => {
    measurement.value = id; enabled.checked = on;
    await form.emit('input');
  };
  async function signIn(data={measurement_id:'', enabled:false, revision:0}) {
    await window.emit('neuro:admin-session', {signedIn:true});
    requests.at(-1).resolve(data); await flush();
  }
  return {window, form, measurement, enabled, requests, edit, signIn,
    save:nodes['#analytics-save'], reload:nodes['#analytics-reload'],
    error:nodes['#analytics-error'], message:nodes['#analytics-message']};
}

test('sign-in loads disabled defaults; enabling requires a measurement ID', async () => {
  const h = harness();
  assert.equal(h.requests.length, 0);
  assert.equal(h.save.disabled, true);
  await h.signIn();
  assert.equal(h.measurement.value, '');
  assert.equal(h.enabled.checked, false);
  assert.equal(h.save.disabled, true);
  await h.edit('', true);
  await h.form.emit('submit');
  assert.equal(h.requests.length, 1, 'invalid enable must not reach PUT');
  assert.match(h.error.textContent, /Measurement ID before enabling/);
});

test('save sends normalized settings and current revision, then adopts server revision', async () => {
  const h = harness();
  await h.signIn({measurement_id:'', enabled:false, revision:4});
  await h.edit(' g-ab12cd34ef ', true);
  const saving = h.form.emit('submit');
  assert.equal(h.requests.length, 2);
  assert.deepEqual(h.requests[1].body, {measurement_id:'G-AB12CD34EF', enabled:true, revision:4});
  assert.equal(h.requests[1].method, 'PUT');
  assert.equal(h.measurement.disabled, true);
  h.requests[1].resolve({measurement_id:'G-AB12CD34EF', enabled:true, revision:5});
  await saving;
  assert.equal(h.measurement.value, 'G-AB12CD34EF');
  assert.equal(h.save.disabled, true);
  await h.edit('G-AB12CD34EF', false);
  const next = h.form.emit('submit');
  assert.equal(h.requests[2].body.revision, 5);
  h.requests[2].resolve({measurement_id:'G-AB12CD34EF', enabled:false, revision:6});
  await next;
});

test('tab switching and a late refresh preserve unsaved fields', async () => {
  const h = harness();
  await h.signIn({measurement_id:'G-ORIGINAL00', enabled:false, revision:0});
  await h.window.emit('neuro:admin-tab', {tab:'analytics'});
  assert.equal(h.requests.length, 2);
  await h.edit('G-UNSAVED001', true);
  h.requests[1].resolve({measurement_id:'G-REMOTE0001', enabled:false, revision:1});
  await flush();
  assert.equal(h.measurement.value, 'G-UNSAVED001');
  assert.equal(h.enabled.checked, true);
  await h.window.emit('neuro:admin-tab', {tab:'articles'});
  await h.window.emit('neuro:admin-tab', {tab:'analytics'});
  assert.equal(h.requests.length, 2, 'dirty tab must not automatically reload');
  assert.equal(h.save.disabled, false);
});

test('409 keeps edits and requires explicit reload before another save', async () => {
  const h = harness();
  await h.signIn({measurement_id:'G-ORIGINAL00', enabled:false, revision:1});
  await h.edit('G-UNSAVED001', true);
  const saving = h.form.emit('submit');
  h.requests[1].reject(Object.assign(new Error('Conflict'), {status:409}));
  await saving;
  assert.equal(h.measurement.value, 'G-UNSAVED001');
  assert.equal(h.enabled.checked, true);
  assert.match(h.error.textContent, /Reload saved settings/);
  assert.equal(h.save.disabled, true);
  await h.window.emit('neuro:admin-tab', {tab:'analytics'});
  await h.form.emit('submit');
  assert.equal(h.requests.length, 2);
  const reloading = h.reload.emit('click');
  h.requests[2].resolve({measurement_id:'G-REMOTE0001', enabled:false, revision:2});
  await reloading;
  assert.equal(h.measurement.value, 'G-REMOTE0001');
  assert.equal(h.error.hidden, true);
  await h.edit('G-REMOTE0001', true);
  const retry = h.form.emit('submit');
  assert.equal(h.requests[3].body.revision, 2);
  h.requests[3].resolve({measurement_id:'G-REMOTE0001', enabled:true, revision:3});
  await retry;
});

test('a response from the signed-out session cannot overwrite the next session', async () => {
  const h = harness();
  await h.window.emit('neuro:admin-session', {signedIn:true});
  const oldRequest = h.requests[0];
  await h.window.emit('neuro:admin-session', {signedIn:false});
  await h.signIn({measurement_id:'G-CURRENT001', enabled:false, revision:10});
  oldRequest.resolve({measurement_id:'G-OLD0000001', enabled:true, revision:1});
  await flush();
  assert.equal(h.measurement.value, 'G-CURRENT001');
  assert.equal(h.enabled.checked, false);
  assert.equal(h.measurement.disabled, false);
});

test('save errors retain editable fields and permit a retry', async () => {
  const h = harness();
  await h.signIn();
  await h.edit('G-RETRY00001', true);
  const saving = h.form.emit('submit');
  h.requests[1].reject(new Error('Connection interrupted'));
  await saving;
  assert.equal(h.measurement.value, 'G-RETRY00001');
  assert.equal(h.enabled.checked, true);
  assert.equal(h.measurement.disabled, false);
  assert.equal(h.save.disabled, false);
  assert.match(h.error.textContent, /Connection interrupted/);
});
