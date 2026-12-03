/* Run with: node --test tests/library_actions.test.cjs
 * Contract tests execute the shipping store and the exact pure action helpers
 * from library.js. DOM rendering and browser interactions are tested separately. */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const storeSource = fs.readFileSync(path.join(__dirname, '../static/workspace.js'), 'utf8');
const librarySource = fs.readFileSync(path.join(__dirname, '../static/library.js'), 'utf8');
const blank = () => ({format:'neuroreadout-workspace', version:2, library:{}, searches:[], collections:[]});
const copy = value => JSON.parse(JSON.stringify(value));
function extracted(from, to) {
  const begin = librarySource.indexOf(from), end = librarySource.indexOf(to, begin);
  assert.ok(begin >= 0 && end > begin, 'Shipping helper boundaries changed; update the test adapter.');
  return librarySource.slice(begin, end);
}
function harness(initial = blank()) {
  const storage = new Map([['neuro-workspace-v2', JSON.stringify(initial)]]), notices = [];
  const context = {
    URL, Date,
    window:{neuroNotice:message => notices.push(message)},
    document:{dispatchEvent() {}}, Event:class {},
    localStorage:{getItem:key => storage.get(key) ?? null, setItem:(key, value) => storage.set(key, value)}
  };
  vm.createContext(context); vm.runInContext(storeSource, context);
  context.store = context.window.neuroStore;
  context.readable = () => context.store.read();
  context.notice = message => notices.push(message);
  vm.runInContext(extracted('  const clone =', '  const cache ='), context);
  vm.runInContext(extracted('  function snapshotFrom(', '  function paperSnapshot('), context);
  vm.runInContext(extracted('  function saveEntry(', '  function announce('), context);
  return {store:context.store, mutate:context.mutate, saveEntry:context.saveEntry, snapshotFrom:context.snapshotFrom, notices, storage};
}

function requestHarness(fetchResponse) {
  const timers = [], requests = [];
  const context = {
    AbortController,
    fetch:(url, options) => { requests.push({url, ...options}); return fetchResponse(url, options); },
    setTimeout:(callback, delay) => { const timer = {callback, delay, cleared:false}; timers.push(timer); return timer; },
    clearTimeout:timer => { timer.cleared = true; }
  };
  vm.createContext(context);
  vm.runInContext(extracted('  async function request(', '  async function fetchArticle('), context);
  return {request:context.request, timers, requests};
}

test('Save then Undo at capacity does not resurrect an evicted visit or lose explicit read marks', () => {
  const initial = blank();
  for (let id = 1; id <= 999; id++) initial.library[id] = {read:true};
  initial.library['1000'] = {viewed_at:'2026-12-01T00:00:00Z', snapshot:{title:'Disposable visit'}};
  const h = harness(initial);
  const action = h.mutate(state => {
    h.store.ensureRoom(state.library, '1001');
    const entry = state.library['1001'] = {snapshot:{title:'New paper'}};
    h.saveEntry(entry);
  });
  assert.ok(action);
  assert.equal(h.store.read().library['1000'], undefined);
  action.undo();
  const state = h.store.read();
  assert.equal(Object.keys(state.library).length, 1000);
  assert.equal(state.library['1001'].saved, false);
  assert.equal(state.library['1001'].saved_at, undefined);
  assert.equal(state.library['1001'].snapshot.title, 'New paper');
  assert.equal(state.library['1'].read, true);
  assert.equal(state.library['999'].read, true);
  assert.equal(h.notices.at(-1), 'Change undone.');
});

test('Undo Save preserves an independent read mark added after the save', () => {
  const h = harness();
  const action = h.mutate(state => { const entry = state.library['1'] = {}; h.saveEntry(entry); });
  h.store.update(state => { state.library['1'].read = true; state.library['1'].read_at = '2026-12-03T12:00:00Z'; });
  action.undo();
  const entry = h.store.read().library['1'];
  assert.equal(entry.saved, false);
  assert.equal(entry.saved_at, undefined);
  assert.equal(entry.read, true);
  assert.equal(entry.read_at, '2026-12-03T12:00:00.000Z');
  assert.equal(h.notices.at(-1), 'Change undone.');
});

test('Undo removal restores all annotations and the original save date while keeping a later read mark', () => {
  const initial = blank(); initial.collections = ['A', 'B'];
  initial.library['1'] = {saved:true, saved_at:'2026-11-15T00:00:00Z', read:false, note:'Reason to keep', collections:['A', 'B']};
  const h = harness(initial);
  const action = h.mutate(state => {
    const entry = state.library['1']; entry.saved = false; delete entry.saved_at; entry.note = ''; entry.collections = [];
  });
  h.store.update(state => { state.library['1'].read = true; state.library['1'].read_at = '2026-12-03T12:00:00Z'; });
  action.undo();
  const entry = h.store.read().library['1'];
  assert.equal(entry.saved, true);
  assert.equal(entry.saved_at, '2026-11-15T00:00:00.000Z');
  assert.equal(entry.note, 'Reason to keep');
  assert.deepEqual(copy(entry.collections), ['A', 'B']);
  assert.equal(entry.read_at, '2026-12-03T12:00:00.000Z');
});

test('Undo refuses to overwrite a newer note after removing a paper', () => {
  const initial = blank(); initial.library['1'] = {saved:true, note:'Original note'};
  const h = harness(initial);
  const action = h.mutate(state => { state.library['1'].saved = false; state.library['1'].note = ''; });
  h.store.update(state => { state.library['1'].note = 'New note in another tab'; });
  const beforeUndo = h.storage.get(h.store.key);
  action.undo();
  assert.equal(h.storage.get(h.store.key), beforeUndo);
  assert.equal(h.store.read().library['1'].note, 'New note in another tab');
  assert.match(h.notices.at(-1), /changed since that action/);
});

test('Undo adding a collection refuses to overwrite a later membership change', () => {
  const initial = blank(); initial.collections = ['A', 'B']; initial.library['1'] = {saved:true, collections:[]};
  const h = harness(initial);
  const action = h.mutate(state => { state.library['1'].collections = ['A']; });
  h.store.update(state => { state.library['1'].collections = ['A', 'B']; });
  const beforeUndo = h.storage.get(h.store.key);
  action.undo();
  assert.equal(h.storage.get(h.store.key), beforeUndo);
  assert.deepEqual(copy(h.store.read().library['1'].collections), ['A', 'B']);
});

test('Undo collection rename preserves a note edited after the rename', () => {
  const initial = blank(); initial.collections = ['Original'];
  initial.library['1'] = {saved:true, note:'Original note', collections:['Original']};
  const h = harness(initial);
  const action = h.mutate(state => { state.collections = ['Renamed']; state.library['1'].collections = ['Renamed']; });
  h.store.update(state => { state.library['1'].note = 'New note'; });
  action.undo();
  const state = h.store.read();
  assert.deepEqual(copy(state.collections), ['Original']);
  assert.deepEqual(copy(state.library['1'].collections), ['Original']);
  assert.equal(state.library['1'].note, 'New note');
});

test('Create and add can be undone once without turning unrelated read marks off', () => {
  const initial = blank(); initial.library['1'] = {read:true, read_at:'2026-12-01T00:00:00Z'};
  const h = harness(initial);
  const action = h.mutate(state => { state.collections.push('New'); state.library['1'].collections = ['New']; h.saveEntry(state.library['1']); });
  action.undo(); const after = h.storage.get(h.store.key), notices = h.notices.length;
  action.undo();
  assert.equal(h.storage.get(h.store.key), after);
  assert.equal(h.notices.length, notices);
  const state = h.store.read();
  assert.deepEqual(copy(state.collections), []);
  assert.deepEqual(copy(state.library['1'].collections), []);
  assert.equal(state.library['1'].saved, false);
  assert.equal(state.library['1'].read, true);
});

test('optional identity sanitization never makes Save fail because of an invalid source URL or alias path', () => {
  const h = harness();
  const identity = h.snapshotFrom({title:'Identifiable study', path:'/articles/2-canonical', url:'https://example.com/a b', doi:'d'.repeat(400), source:'s'.repeat(100), source_id:'i'.repeat(250)}, '1');
  assert.equal(identity.path, '/articles/1');
  assert.equal(identity.url, undefined);
  assert.equal(identity.doi.length, 300);
  assert.equal(identity.source.length, 80);
  assert.equal(identity.source_id.length, 200);
  const action = h.mutate(state => { const entry = state.library['1'] = {snapshot:identity}; h.saveEntry(entry); });
  assert.ok(action);
  assert.equal(h.store.read().library['1'].saved, true);
  assert.equal(h.store.read().library['1'].snapshot.title, 'Identifiable study');
});

for (const format of ['json', 'text']) {
  test(`the ${format} request deadline remains active after headers and aborts a stalled body`, async () => {
    let bodyStarted;
    const started = new Promise(resolve => { bodyStarted = resolve; });
    const h = requestHarness(async (_url, {signal}) => ({
      ok:true,
      [format]:() => {
        bodyStarted();
        return new Promise((_resolve, reject) => {
          signal.addEventListener('abort', () => reject(Object.assign(new Error('Body aborted'), {name:'AbortError'})), {once:true});
        });
      }
    }));
    const pending = h.request('/local-test-response', format);
    await started;
    assert.equal(h.timers.length, 1);
    assert.ok(h.timers[0].delay > 0);
    assert.equal(h.timers[0].cleared, false, 'headers must not cancel the deadline while the body is pending');
    assert.equal(h.requests[0].signal.aborted, false);
    const rejection = assert.rejects(pending, {name:'AbortError'});
    h.timers[0].callback();
    await rejection;
    assert.equal(h.requests[0].signal.aborted, true);
    assert.equal(h.timers[0].cleared, true, 'the completed failed request must clean up its deadline');
  });

  test(`a successful ${format} request returns its body and clears the deadline`, async () => {
    const expected = format === 'json' ? {id:1, title:'Test paper'} : 'TY  - JOUR\nER  -\n';
    const h = requestHarness(async () => ({ok:true, [format]:async () => expected}));
    const actual = format === 'json' ? await h.request('/local-test-response') : await h.request('/local-test-response', 'text');
    assert.deepEqual(actual, expected);
    assert.equal(h.timers.length, 1);
    assert.equal(h.timers[0].cleared, true);
    assert.equal(h.requests[0].signal.aborted, false);
  });
}

test('HTTP failures clear the deadline without parsing the error response as a paper', async () => {
  let bodyRead = false;
  const h = requestHarness(async () => ({ok:false, json:async () => { bodyRead = true; return {error:'Missing'}; }}));
  assert.equal(await h.request('/local-missing-paper'), null);
  assert.equal(bodyRead, false);
  assert.equal(h.timers[0].cleared, true);
});
