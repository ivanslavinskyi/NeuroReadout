/* Run with: node --test tests/workspace.test.cjs
 * Execute the shipping store against isolated storage. No browser data or network. */
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../static/workspace.js'), 'utf8');
const KEY = 'neuro-workspace-v2', V1 = 'neuro-workspace-v1';
const blank = (version = 2) => ({format:'neuroreadout-workspace', version, library:{}, searches:[], collections:[]});
const clone = value => JSON.parse(JSON.stringify(value));
function harness(initial = {}) {
  const values = new Map(Object.entries(initial)), writes = [], notices = [], events = [];
  const fault = {read:false, write:null};
  const context = {
    URL, Date,
    window:{neuroNotice:message => notices.push(message)},
    document:{dispatchEvent:event => events.push(event.type)},
    Event:class { constructor(type) { this.type = type; } },
    localStorage:{
      getItem(key) {
        if (fault.read) throw Object.assign(new Error('Storage denied'), {name:'SecurityError'});
        return values.get(key) ?? null;
      },
      setItem(key, value) {
        if (fault.write?.(key, value)) throw Object.assign(new Error('Quota exceeded'), {name:'QuotaExceededError'});
        writes.push({key, value}); values.set(key, value);
      }
    }
  };
  vm.runInNewContext(source, context);
  return {store:context.window.neuroStore, values, writes, notices, events, fault};
}

test('fresh storage reads as an empty v2 workspace without writing anything', () => {
  const h = harness();
  assert.deepEqual(clone(h.store.read()), blank());
  assert.deepEqual(clone(h.store.inspect()), {state:blank(), recoveredCount:0, error:null, reason:null});
  assert.deepEqual(clone(h.store.raw()), {key:KEY, value:null});
  assert.equal(h.writes.length, 0);
});

test('v1 migration recovers hidden annotations but preserves read-only intent and old data', () => {
  const old = blank(1);
  old.collections = ['Thesis'];
  old.library = {
    '1':{saved:false, read:true, read_at:'2026-12-01T12:00:00Z'},
    '2':{saved:false, note:'Why this matters'},
    '3':{saved:false, collections:['Thesis'], viewed_at:'2026-12-02T12:00:00Z'}
  };
  const original = JSON.stringify(old), h = harness({[V1]:original});
  const info = h.store.inspect();
  assert.equal(info.recoveredCount, 2);
  assert.equal(info.state.library['1'].saved, false);
  assert.equal(info.state.library['1'].read, true);
  assert.equal(info.state.library['2'].saved, true);
  assert.equal(info.state.library['3'].saved, true);
  assert.equal(info.state.library['3'].saved_at, undefined, 'migration must not invent a save date');
  assert.equal(h.writes.length, 0, 'read-only migration must not write');
  assert.equal(h.store.update(state => { state.library['1'].read = false; }), true);
  assert.equal(h.values.get(V1), original);
  assert.equal(JSON.parse(h.values.get(KEY)).version, 2);
  assert.equal(h.store.inspect().recoveredCount, 0);
  assert.deepEqual(h.events, ['neuro:workspace']);
});

test('old split library and search keys migrate together without losing metadata or old values', () => {
  const library = JSON.stringify({'7':{saved:false, read:true, note:'Legacy note', collections:['Project'], read_at:'2026-11-29T00:00:00Z'}});
  const searches = JSON.stringify([{name:'Imaging', query:'method=fmri&sort_by=id&order=asc'}]);
  const h = harness({'neuro-library-v2':library, 'neuro-searches-v1':searches});
  const raw = h.store.raw(), state = h.store.read();
  assert.equal(raw.key, 'neuro-legacy-workspace');
  assert.deepEqual(JSON.parse(raw.value), {library, searches});
  assert.deepEqual(clone(state.collections), ['Project']);
  assert.equal(state.library['7'].note, 'Legacy note');
  assert.equal(state.library['7'].saved, true);
  assert.equal(state.library['7'].read_at, '2026-11-29T00:00:00.000Z');
  assert.equal(state.searches[0].query, 'method=fmri&sort_by=id&order=asc');
  assert.equal(h.store.update(() => {}), true);
  assert.equal(h.values.get('neuro-library-v2'), library);
  assert.equal(h.values.get('neuro-searches-v1'), searches);
});

test('malformed split legacy data is reported, never silently discarded by a later save', () => {
  const h = harness({'neuro-library-v2':'{"1":{"saved":true}}', 'neuro-searches-v1':'{broken'});
  assert.equal(h.store.inspect().reason, 'corrupt');
  assert.equal(h.store.update(state => { state.library['2'] = {saved:true}; }), false);
  assert.equal(h.values.has(KEY), false);
  assert.equal(h.values.get('neuro-searches-v1'), '{broken');
  assert.equal(h.writes.length, 0);
});

test('corrupt current workspace does not fall back to an older apparently healthy library', () => {
  const old = blank(1); old.library['1'] = {saved:true};
  const h = harness({[KEY]:'{broken', [V1]:JSON.stringify(old)});
  assert.equal(h.store.inspect().state, null);
  assert.equal(h.store.inspect().reason, 'corrupt');
  assert.throws(() => h.store.read(), /could not be read/);
  assert.equal(h.store.update(() => {}), false);
  assert.equal(h.values.get(KEY), '{broken');
});

test('each import normalizes annotations, including v1 backups imported after migration', () => {
  for (const version of [1, 2]) {
    const incoming = blank(version); incoming.collections = ['Review'];
    incoming.library = {'1':{saved:false, note:'Keep'}, '2':{collections:['Review']}, '3':{read:true}};
    const h = harness(), preview = h.store.inspectImport(incoming);
    assert.equal(preview.recoveredCount, 2);
    const combined = h.store.merge(blank(), incoming);
    assert.equal(combined.library['1'].saved, true);
    assert.equal(combined.library['2'].saved, true);
    assert.equal(combined.library['3'].saved, false);
    assert.equal(combined.library['3'].read, true);
    assert.equal(incoming.library['1'].saved, false, 'preview must not mutate its input');
  }
});

test('merge preserves local notes and snapshot values, combines marks, and is idempotent', () => {
  const current = blank(), incoming = blank(1);
  current.collections = ['Local']; incoming.collections = ['Imported'];
  current.library['1'] = {saved:false, read:false, note:'Current note', collections:['Local'], snapshot:{title:'Current title'}, viewed_at:'2026-12-01T00:00:00Z'};
  incoming.library['1'] = {saved:true, read:true, note:'Old note', collections:['Imported'], snapshot:{title:'Old title', url:'https://example.com/paper', path:'/articles/1-paper'}, viewed_at:'2026-12-02T00:00:00Z'};
  incoming.searches = [{name:'Topic', query:'q=brain'}];
  const h = harness(), result = h.store.merge(current, incoming);
  assert.equal(result.library['1'].saved, true);
  assert.equal(result.library['1'].read, true);
  assert.equal(result.library['1'].note, 'Current note');
  assert.deepEqual(clone(result.library['1'].collections), ['Local', 'Imported']);
  assert.equal(result.library['1'].snapshot.title, 'Current title');
  assert.equal(result.library['1'].snapshot.url, 'https://example.com/paper');
  assert.equal(result.library['1'].viewed_at, '2026-12-02T00:00:00.000Z');
  assert.deepEqual(clone(h.store.merge(result, incoming)), clone(result));
  assert.equal(current.library['1'].saved, false);
});

test('merge rejects capacity overflow without changing either input or browser storage', () => {
  const current = blank(), incoming = blank();
  for (let i = 1; i <= 1000; i++) current.library[i] = {read:true};
  incoming.library['1001'] = {saved:true};
  const h = harness(), before = JSON.stringify(current);
  assert.throws(() => h.store.merge(current, incoming), /exceeds 1,000/);
  assert.equal(JSON.stringify(current), before);
  assert.equal(h.writes.length, 0);
});

test('capacity protects all explicit user work, including read-only records', () => {
  const h = harness(), library = {};
  for (let i = 1; i <= 1000; i++) library[i] = i % 4 === 0 ? {saved:true} : i % 4 === 1 ? {read:true} : i % 4 === 2 ? {note:'Annotation'} : {collections:['Project']};
  const before = JSON.stringify(library);
  assert.equal(h.store.ensureRoom(library, '1001', {optional:true}), false);
  assert.equal(JSON.stringify(library), before);
  assert.throws(() => h.store.ensureRoom(library, '1001'), /1,000 paper records/);
  assert.equal(JSON.stringify(library), before);
  assert.equal(h.store.ensureRoom(library, '1'), true, 'existing records remain editable at capacity');
});

test('capacity evicts only the oldest disposable visit, preserving recent visits and read marks', () => {
  const h = harness(), library = {};
  for (let i = 1; i <= 1000; i++) library[i] = {read:true};
  library['800'] = {viewed_at:'2026-12-02T00:00:00Z'};
  library['900'] = {viewed_at:'2026-12-01T00:00:00Z'};
  assert.equal(h.store.ensureRoom(library, '1001'), true);
  assert.equal(library['900'], undefined);
  assert.equal(library['800'].viewed_at, '2026-12-02T00:00:00Z');
  assert.equal(library['1'].read, true);
});

test('shared selection respects saved filters while read history includes unsaved marks', () => {
  const value = blank(); value.collections = ['A', 'B'];
  value.library = {
    '1':{saved:true, read:false, collections:['A'], saved_at:'2026-12-01T00:00:00Z'},
    '2':{saved:true, read:true, collections:['A'], saved_at:'2026-12-02T00:00:00Z', read_at:'2026-12-01T00:00:00Z'},
    '3':{saved:false, read:true, read_at:'2026-12-03T00:00:00Z'},
    '4':{saved:true, read:true, collections:['B'], saved_at:'2026-12-02T00:00:00Z', read_at:'2026-12-02T00:00:00Z'},
    '5':{saved:true}
  };
  const h = harness(), state = h.store.validate(value), select = options => clone(h.store.selectIds(state, options));
  assert.deepEqual(select({}), ['4', '2', '1', '5']);
  assert.deepEqual(select({collection:'A'}), ['2', '1']);
  assert.deepEqual(select({collection:'A', filter:'unread'}), ['1']);
  assert.deepEqual(select({collection:'A', filter:'read'}), ['2']);
  assert.deepEqual(select({view:'read', filter:'unread', collection:'A'}), ['3', '4', '2'], 'history ignores stale saved-list filters');
});

test('snapshot accepts plain-text identity and safe links without introducing HTML or unknown fields', () => {
  const h = harness(), value = blank();
  value.library['1'] = {saved:true, snapshot:{title:'A < B & C', path:'/articles/1-study', url:'https://example.com/paper?id=1', doi:null, source:'PubMed', source_id:'1234', html:'<script>bad()</script>'}};
  const result = h.store.validate(value).library['1'].snapshot;
  assert.equal(result.title, 'A < B & C');
  assert.equal(result.path, '/articles/1-study');
  assert.equal(result.html, undefined);
  assert.equal(result.doi, undefined);
});

test('snapshot rejects executable, credentialed, protocol-relative and mismatched links', () => {
  const h = harness();
  for (const url of ['javascript:alert(1)', 'data:text/html,test', '//example.com/paper', 'https://user:secret@example.com/paper', ' https://example.com', 'https://example.com\\evil']) {
    const value = blank(); value.library['1'] = {saved:true, snapshot:{url}};
    assert.throws(() => h.store.validate(value), /Invalid library data/, url);
  }
  for (const path of ['/admin', '//example.com', '/articles/2-other', '/articles/1-study?x=1', '/articles/1-%2fadmin', '/articles/1-foo\\bar']) {
    const value = blank(); value.library['1'] = {saved:true, snapshot:{path}};
    assert.throws(() => h.store.validate(value), /Invalid library data/, path);
  }
  const tooLong = blank(); tooLong.library['1'] = {snapshot:{title:'x'.repeat(4001)}};
  assert.throws(() => h.store.validate(tooLong), /Invalid library data/);
});

test('storage failure and validation errors do not publish a successful change', () => {
  const initial = blank(); initial.library['1'] = {saved:true};
  const original = JSON.stringify(initial), h = harness({[KEY]:original});
  h.fault.write = () => true;
  assert.equal(h.store.update(state => { state.library['2'] = {read:true}; }), false);
  assert.equal(h.values.get(KEY), original);
  assert.match(h.notices.at(-1), /storage is full/);
  h.fault.write = null;
  assert.equal(h.store.update(state => { state.library['1'].note = 'x'.repeat(2001); }), false);
  assert.equal(h.values.get(KEY), original);
  assert.equal(h.events.length, 0);
});

test('failed first v2 write preserves the complete old workspace for another attempt', () => {
  const old = blank(1); old.library['1'] = {read:true};
  const original = JSON.stringify(old), h = harness({[V1]:original});
  h.fault.write = () => true;
  assert.equal(h.store.update(state => { state.library['2'] = {saved:true}; }), false);
  assert.equal(h.values.get(V1), original);
  assert.equal(h.values.has(KEY), false);
  assert.equal(h.store.read().library['1'].read, true);
});

test('an update refuses to overwrite a workspace changed during its mutation', () => {
  const current = blank(), newer = blank();
  current.library['1'] = {saved:true, note:'Original note'};
  newer.library['1'] = {saved:true, note:'Newer note from another tab'};
  const h = harness({[KEY]:JSON.stringify(current)}), newerRaw = JSON.stringify(newer);
  const success = h.store.update(state => {
    state.library['1'].note = 'Stale local edit';
    h.values.set(KEY, newerRaw);
  });
  assert.equal(success, false);
  assert.equal(h.values.get(KEY), newerRaw);
  assert.match(h.notices.at(-1), /another tab/);
  assert.equal(h.events.length, 0);
});

test('unavailable storage is distinguishable from an empty or corrupt library', () => {
  const h = harness(); h.fault.read = true;
  const info = h.store.inspect();
  assert.equal(info.state, null);
  assert.equal(info.reason, 'unavailable');
  assert.match(info.error, /storage is unavailable/);
  assert.equal(h.store.update(() => {}), false);
  assert.equal(h.writes.length, 0);
});

test('recovery preserves exact damaged data before replacing it with a valid backup', () => {
  const damaged = '{broken', h = harness({[KEY]:damaged}), incoming = blank(1);
  incoming.library['4'] = {read:true, note:'Recovered note'};
  assert.equal(h.store.recover(incoming, h.store.raw()), true);
  assert.match(h.writes[0].key, /^neuro-workspace-recovery-/);
  assert.deepEqual(JSON.parse(h.writes[0].value).source, {key:KEY, value:damaged});
  assert.equal(h.writes[1].key, KEY);
  assert.equal(h.store.read().library['4'].saved, true);
  assert.equal(h.store.read().library['4'].note, 'Recovered note');
  assert.deepEqual(h.events, ['neuro:workspace']);
});

test('recovery refuses a stale preview and any readable or unsupported workspace', () => {
  const h = harness({[KEY]:'{broken'}), preview = h.store.raw();
  h.values.set(KEY, '{changed');
  assert.equal(h.store.recover(blank(), preview), false);
  assert.equal(h.values.get(KEY), '{changed');
  assert.equal(h.writes.length, 0);
  h.values.set(KEY, JSON.stringify(blank()));
  assert.equal(h.store.recover(blank(), h.store.raw()), false);
  h.values.set(KEY, JSON.stringify(blank(999)));
  assert.equal(h.store.inspect().reason, 'unsupported');
  assert.equal(h.store.update(() => {}), false);
  assert.equal(h.store.recover(blank(), h.store.raw()), false);
  assert.equal(JSON.parse(h.values.get(KEY)).version, 999);
  assert.equal(h.writes.length, 0);
});

test('recovery detects changes to either original split key', () => {
  const h = harness({'neuro-library-v2':'{bad', 'neuro-searches-v1':'[]'}), preview = h.store.raw();
  h.values.set('neuro-searches-v1', '[{"name":"New","query":"q=new"}]');
  assert.equal(h.store.recover(blank(), preview), false);
  assert.equal(h.values.has(KEY), false);
  assert.equal(h.writes.length, 0);
});

test('recovery quota failures never replace the damaged original or signal success', () => {
  for (const failBackup of [true, false]) {
    const h = harness({[KEY]:'{broken'});
    h.fault.write = name => failBackup ? name.startsWith('neuro-workspace-recovery-') : name === KEY;
    assert.equal(h.store.recover(blank(), h.store.raw()), false);
    assert.equal(h.values.get(KEY), '{broken');
    assert.equal(h.events.length, 0);
    assert.equal(h.writes.length, failBackup ? 0 : 1);
    if (!failBackup) assert.equal(JSON.parse(h.writes[0].value).source.value, '{broken');
  }
});
