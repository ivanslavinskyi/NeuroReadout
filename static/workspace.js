/* Versioned browser workspace. Imports commit atomically in one storage write. */
(() => {
  'use strict';
  const key = 'neuro-workspace-v1';
  const blank = () => ({format:'neuroreadout-workspace', version:1, library:{}, searches:[], collections:[]});
  const object = value => value && typeof value === 'object' && !Array.isArray(value);
  const id = value => /^[1-9]\d{0,9}$/.test(value);
  const text = (value, max) => typeof value === 'string' && value.length <= max;
  function fail() { throw new Error('Invalid or unsupported library file. Nothing was changed.'); }
  function validate(value) {
    if (!object(value) || value.format !== 'neuroreadout-workspace' || value.version !== 1 || !object(value.library) || !Array.isArray(value.searches) || !Array.isArray(value.collections)) fail();
    if (Object.keys(value.library).length > 1000 || value.searches.length > 50 || value.collections.length > 50) fail();
    const result = blank();
    for (const name of value.collections) {
      if (!text(name, 80) || !name.trim() || name !== name.trim() || result.collections.includes(name)) fail();
      result.collections.push(name);
    }
    for (const [paper, entry] of Object.entries(value.library)) {
      if (!id(paper) || !object(entry)) fail();
      const clean = {};
      for (const field of ['saved','read']) {
        if (entry[field] !== undefined && typeof entry[field] !== 'boolean') fail();
        clean[field] = entry[field] === true;
      }
      for (const field of ['saved_at','read_at','viewed_at']) {
        if (entry[field] === undefined) continue;
        if (!text(entry[field], 32) || !Number.isFinite(Date.parse(entry[field]))) fail();
        clean[field] = new Date(entry[field]).toISOString();
      }
      if (entry.note !== undefined && !text(entry.note, 2000)) fail();
      clean.note = entry.note || '';
      if (entry.collections !== undefined && (!Array.isArray(entry.collections) || entry.collections.length > 50 || entry.collections.some(name => !result.collections.includes(name)))) fail();
      clean.collections = [...new Set(entry.collections || [])];
      result.library[paper] = clean;
    }
    for (const search of value.searches) {
      if (!object(search) || !text(search.name,100) || !search.name.trim() || !text(search.query,2000)) fail();
      result.searches.push({name:search.name.trim(), query:search.query});
    }
    return result;
  }
  function read() {
    const raw = localStorage.getItem(key);
    if (raw !== null) return validate(JSON.parse(raw));
    // Keep legacy keys intact. The first successful edit writes the new format.
    const state = blank();
    try {
      const old = JSON.parse(localStorage.getItem('neuro-library-v2') || '{}');
      if (object(old)) for (const [paper, entry] of Object.entries(old)) {
        if (id(paper) && object(entry) && Object.keys(state.library).length < 1000) state.library[paper] = {saved:!!entry.saved, read:!!entry.read};
      }
      const searches = JSON.parse(localStorage.getItem('neuro-searches-v1') || '[]');
      if (Array.isArray(searches)) state.searches = searches.filter(s => object(s) && text(s.name,100) && s.name.trim() && text(s.query,2000)).slice(0,50);
    } catch { /* Invalid legacy entries are not imported. */ }
    return state;
  }
  function update(change) {
    try {
      const state = read(); change(state);
      localStorage.setItem(key, JSON.stringify(validate(state)));
      document.dispatchEvent(new Event('neuro:workspace'));
      return true;
    } catch (error) {
      window.neuroNotice?.(error.message.startsWith('Invalid') ? error.message : 'Browser storage is unavailable or full. Your changes could not be saved.');
      return false;
    }
  }
  function merge(current, imported) {
    const result = validate(current), incoming = validate(imported);
    result.collections = [...new Set([...result.collections, ...incoming.collections])];
    for (const [paper, entry] of Object.entries(incoming.library)) {
      const old = result.library[paper];
      if (!old) { result.library[paper] = entry; continue; }
      const combined = {...old, saved:old.saved || entry.saved, read:old.read || entry.read,
        note:old.note || entry.note, collections:[...new Set([...old.collections, ...entry.collections])]};
      for (const field of ['saved_at','read_at','viewed_at']) {
        const dates = [old[field], entry[field]].filter(Boolean).sort();
        if (dates.length) combined[field] = dates.at(-1);
      }
      result.library[paper] = combined;
    }
    for (const search of incoming.searches) if (!result.searches.some(s => s.name === search.name && s.query === search.query)) result.searches.push(search);
    if (Object.keys(result.library).length > 1000 || result.searches.length > 50 || result.collections.length > 50) throw new Error('The merged library exceeds 1,000 papers, 50 searches or 50 collections. Nothing was changed.');
    return validate(result);
  }
  window.neuroStore = {key, read, update, validate, merge};
})();
