/* Browser-local library. A successful write commits one complete, validated workspace.
 * Legacy keys remain intact; reading/migrating never clears the previous data. */
(() => {
  'use strict';
  const key = 'neuro-workspace-v2', legacyKey = 'neuro-workspace-v1';
  const legacyKeys = [legacyKey, 'neuro-library-v2', 'neuro-searches-v1'];
  const limits = {papers:1000, collections:50, searches:50};
  const blank = () => ({format:'neuroreadout-workspace', version:2, library:{}, searches:[], collections:[]});
  const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
  const id = value => typeof value === 'string' && /^[1-9]\d{0,9}$/.test(value);
  const text = (value, max) => typeof value === 'string' && value.length <= max;
  const own = (value, name) => Object.prototype.hasOwnProperty.call(value, name);
  function problem(message, reason = 'corrupt') {
    const error = new Error(message); error.reason = reason; return error;
  }
  function fail() { throw problem('Invalid library data. Nothing was changed.'); }
  function externalURL(value) {
    if (!text(value, 2048) || /[\s\\\u0000-\u001f\u007f]/.test(value)) return false;
    try {
      const url = new URL(value);
      return ['https:', 'http:'].includes(url.protocol) && !!url.hostname && !url.username && !url.password;
    } catch { return false; }
  }
  function snapshot(value, paper) {
    if (!object(value)) fail();
    const result = {}, sizes = {title:4000, path:2048, url:2048, doi:300, source:80, source_id:200};
    for (const [name, max] of Object.entries(sizes)) {
      const field = value[name];
      if (field === undefined || field === null || field === '') continue;
      if (!text(field, max) || /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/.test(field)) fail();
      if (name === 'url' && !externalURL(field)) fail();
      if (name === 'path') {
        // Only this paper's local article route; never a protocol-relative or arbitrary URL.
        const match = /^\/articles\/([1-9]\d{0,9})(?:-[^\s/?#\\]+)?\/?$/.exec(field);
        if (!match || match[1] !== paper || /%(?:2f|5c|00|0a|0d)/i.test(field)) fail();
      }
      // These values are plain text. Callers must render them with textContent.
      result[name] = field;
    }
    return result;
  }
  function inspectImport(value) {
    if (!object(value) || value.format !== 'neuroreadout-workspace') fail();
    if (![1, 2].includes(value.version)) {
      throw problem('Unsupported library version. Update the app before opening this data. Nothing was changed.', 'unsupported');
    }
    if (!object(value.library) || !Array.isArray(value.searches) || !Array.isArray(value.collections)) fail();
    if (Object.keys(value.library).length > limits.papers || value.searches.length > limits.searches || value.collections.length > limits.collections) fail();
    const result = blank(); let recoveredCount = 0;
    for (const name of value.collections) {
      if (!text(name, 80) || !name.trim() || name !== name.trim() || result.collections.includes(name)) fail();
      result.collections.push(name);
    }
    for (const [paper, entry] of Object.entries(value.library)) {
      if (!id(paper) || !object(entry)) fail();
      const clean = {};
      for (const field of ['saved', 'read']) {
        if (entry[field] !== undefined && typeof entry[field] !== 'boolean') fail();
        clean[field] = entry[field] === true;
      }
      for (const field of ['saved_at', 'read_at', 'viewed_at']) {
        if (entry[field] === undefined) continue;
        if (!text(entry[field], 32) || !Number.isFinite(Date.parse(entry[field]))) fail();
        clean[field] = new Date(entry[field]).toISOString();
      }
      if (entry.note !== undefined && !text(entry.note, 2000)) fail();
      clean.note = entry.note || '';
      if (entry.collections !== undefined && (!Array.isArray(entry.collections) || entry.collections.length > limits.collections || entry.collections.some(name => !result.collections.includes(name)))) fail();
      clean.collections = [...new Set(entry.collections || [])];
      if ((clean.note || clean.collections.length) && !clean.saved) { clean.saved = true; recoveredCount++; }
      if (entry.snapshot !== undefined) clean.snapshot = snapshot(entry.snapshot, paper);
      result.library[paper] = clean;
    }
    for (const search of value.searches) {
      if (!object(search) || !text(search.name, 100) || !search.name.trim() || !text(search.query, 2000)) fail();
      result.searches.push({name:search.name.trim(), query:search.query});
    }
    return {state:result, recoveredCount};
  }
  function validate(value) { return inspectImport(value).state; }
  function raw() {
    const current = localStorage.getItem(key);
    if (current !== null) return {key, value:current};
    const previous = localStorage.getItem(legacyKey);
    if (previous !== null) return {key:legacyKey, value:previous};
    const library = localStorage.getItem('neuro-library-v2'), searches = localStorage.getItem('neuro-searches-v1');
    // The two original keys form one recovery token, so either changing invalidates a preview.
    if (library !== null || searches !== null) return {key:'neuro-legacy-workspace', value:JSON.stringify({library, searches})};
    return {key, value:null};
  }
  function decode(source) {
    if (source.value === null) return {state:blank(), recoveredCount:0};
    if (source.key !== 'neuro-legacy-workspace') return inspectImport(JSON.parse(source.value));
    const legacy = JSON.parse(source.value), state = blank();
    const library = legacy.library === null ? {} : JSON.parse(legacy.library);
    const searches = legacy.searches === null ? [] : JSON.parse(legacy.searches);
    if (!object(library) || !Array.isArray(searches)) fail();
    // Preserve all valid legacy fields instead of silently discarding annotations or dates.
    state.library = library; state.searches = searches;
    for (const entry of Object.values(library)) {
      if (!object(entry)) fail();
      if (entry.collections !== undefined) {
        if (!Array.isArray(entry.collections)) fail();
        for (const name of entry.collections) if (!state.collections.includes(name)) state.collections.push(name);
      }
    }
    return inspectImport(state);
  }
  function storageMessage(error) {
    if (error?.name === 'QuotaExceededError' || error?.name === 'NS_ERROR_DOM_QUOTA_REACHED') return 'Browser storage is full. Nothing was changed. Back up your library before removing data.';
    if (error?.name === 'SecurityError' || error?.name === 'NotAllowedError') return 'Browser storage is unavailable. Allow storage for this site to use your library.';
    return error?.message || 'Browser storage is unavailable. Your changes could not be saved.';
  }
  function inspect() {
    let source;
    try { source = raw(); }
    catch (error) { return {state:null, error:storageMessage(error), reason:'unavailable', recoveredCount:0}; }
    try { return {...decode(source), error:null, reason:null}; }
    catch (error) {
      const unsupported = error?.reason === 'unsupported';
      return {state:null, error:unsupported ? error.message : 'Your library data could not be read. Download the original data before restoring a valid backup.', reason:unsupported ? 'unsupported' : 'corrupt', recoveredCount:0};
    }
  }
  function read() {
    const result = inspect();
    if (result.error) throw problem(result.error, result.reason);
    return result.state;
  }
  function changed() { document.dispatchEvent(new Event('neuro:workspace')); }
  function update(change) {
    try {
      const original = raw(), state = read(); change(state);
      const payload = JSON.stringify(validate(state)), latest = raw();
      if (latest.key !== original.key || latest.value !== original.value) {
        throw problem('Your library changed in another tab. Try this action again; nothing was overwritten.', 'conflict');
      }
      localStorage.setItem(key, payload);
      changed(); return true;
    } catch (error) { window.neuroNotice?.(storageMessage(error)); return false; }
  }
  function recover(imported, expectedRaw) {
    try {
      const state = validate(imported), current = raw();
      if (!expectedRaw || current.key !== expectedRaw.key || current.value !== expectedRaw.value) {
        throw problem('The library changed after the preview. Choose your backup again before restoring.', 'conflict');
      }
      if (inspect().reason !== 'corrupt') throw problem('Only damaged library data can be restored this way. Use Add data from backup for a readable library.', 'conflict');
      const payload = JSON.stringify(state), prefix = 'neuro-workspace-recovery-' + Date.now();
      let recoveryKey = prefix, suffix = 0;
      while (localStorage.getItem(recoveryKey) !== null) recoveryKey = prefix + '-' + (++suffix);
      // Keep the exact damaged data before replacing anything. A full store aborts safely.
      localStorage.setItem(recoveryKey, JSON.stringify({format:'neuroreadout-workspace-recovery', version:1, created_at:new Date().toISOString(), source:current}));
      const latest = raw();
      if (latest.key !== current.key || latest.value !== current.value) throw problem('The library changed while restoring. Nothing was replaced; choose the backup again.', 'conflict');
      localStorage.setItem(key, payload);
      changed(); return true;
    } catch (error) { window.neuroNotice?.(storageMessage(error)); return false; }
  }
  function ensureRoom(library, paper, {optional = false} = {}) {
    if (!id(paper) || !object(library)) fail();
    if (own(library, paper) || Object.keys(library).length < limits.papers) return true;
    const disposable = Object.keys(library).filter(name => {
      const entry = library[name];
      return entry && !entry.saved && !entry.read && !entry.note && !entry.collections?.length;
    }).sort((a, b) => (library[a].viewed_at || '').localeCompare(library[b].viewed_at || '') || Number(a) - Number(b))[0];
    if (disposable) { delete library[disposable]; return true; }
    if (optional) return false;
    throw problem('Your library has reached 1,000 paper records with saved work or read marks. Back it up and remove an unneeded record before adding another.', 'capacity');
  }
  function selectIds(state, {view = 'saved', filter = 'all', collection = ''} = {}) {
    const library = state.library, date = view === 'read' ? 'read_at' : 'saved_at';
    return Object.keys(library).filter(paper => {
      const entry = library[paper];
      if (view === 'read') return !!entry.read;
      return entry.saved && (!collection || entry.collections.includes(collection)) && (filter === 'all' || !!entry.read === (filter === 'read'));
    }).sort((a, b) => (library[b][date] || '').localeCompare(library[a][date] || '') || Number(b) - Number(a));
  }
  function merge(current, imported) {
    const result = validate(current), incoming = validate(imported);
    result.collections = [...new Set([...result.collections, ...incoming.collections])];
    for (const [paper, entry] of Object.entries(incoming.library)) {
      const old = result.library[paper];
      if (!old) { result.library[paper] = entry; continue; }
      const combined = {...old, saved:old.saved || entry.saved, read:old.read || entry.read,
        note:old.note || entry.note, collections:[...new Set([...old.collections, ...entry.collections])]};
      if (old.snapshot || entry.snapshot) combined.snapshot = {...entry.snapshot, ...old.snapshot};
      for (const field of ['saved_at', 'read_at', 'viewed_at']) {
        const dates = [old[field], entry[field]].filter(Boolean).sort();
        if (dates.length) combined[field] = dates.at(-1);
      }
      result.library[paper] = combined;
    }
    for (const search of incoming.searches) if (!result.searches.some(s => s.name === search.name && s.query === search.query)) result.searches.push(search);
    if (Object.keys(result.library).length > limits.papers || result.searches.length > limits.searches || result.collections.length > limits.collections) {
      throw problem('The merged library exceeds 1,000 papers, 50 searches or 50 collections. Nothing was changed.', 'capacity');
    }
    return validate(result);
  }
  window.neuroStore = {key, legacyKey, legacyKeys, limits, read, update, validate, inspectImport, merge, inspect, raw, recover, ensureRoom, selectIds};
})();
