/* Progressive enhancement. Public content and filtering also work without JS. */
(() => {
  'use strict';
  const $ = (s, root = document) => root.querySelector(s);
  let noticeTimer;
  function notice(text) {
    const dialog = document.querySelector('dialog[open]');
    let node = dialog?.querySelector('.dialog-feedback');
    if (dialog && !node) { node = document.createElement('p'); node.className = 'dialog-feedback'; node.setAttribute('role', 'status'); dialog.querySelector('.dialog-header').append(node); }
    node = node || $('#notice'); node.textContent = text; node.hidden = false;
    clearTimeout(noticeTimer); noticeTimer = setTimeout(() => { node.hidden = true; }, 5000);
  }
  window.neuroNotice = notice;
  const store = window.neuroStore, key = store.key;
  function load() { try { return store.read().library; } catch { return {}; } }
  function makeRoom(state, id) {
    if (state[id] || Object.keys(state).length < 1000) return true;
    const disposable = Object.keys(state).find(key => !state[key]?.saved && !state[key]?.note && !state[key]?.collections?.length);
    if (disposable) { delete state[disposable]; return true; }
    notice('Your reading list contains 1,000 saved papers. Remove one to save another.'); return false;
  }
  function persist(value) { return store.update(state => { state.library = value; }); }
  function sync() {
    const state = load();
    $('#saved-count').textContent = String(Object.values(state).filter(v => v && v.saved).length);
    document.querySelectorAll('.save-button').forEach(button => {
      const saved = !!state[button.dataset.id]?.saved;
      button.setAttribute('aria-pressed', String(saved)); button.textContent = saved ? 'Saved ✓' : 'Save';
    });
    document.querySelectorAll('.read-button').forEach(button => {
      const read = !!state[button.dataset.id]?.read;
      button.setAttribute('aria-pressed', String(read)); button.textContent = read ? 'Read ✓' : 'Mark read';
    });
    document.querySelectorAll('[data-article]').forEach(card => card.classList.toggle('is-read', !!state[card.dataset.article]?.read));
    document.dispatchEvent(new Event('neuro:cards'));
  }
  document.addEventListener('click', event => {
    const button = event.target.closest('.save-button,.read-button');
    if (!button) return;
    const state = load(), id = button.dataset.id;
    if (!makeRoom(state, id)) return;
    const field = button.matches('.save-button') ? 'saved' : 'read';
    state[id] = { ...state[id], [field]: !state[id]?.[field] };
    if (state[id][field]) state[id][field + '_at'] = new Date().toISOString();
    else delete state[id][field + '_at'];
    if (persist(state)) { sync(); if ($('#library-grid')) renderLibrary(); }
  });
  try { const theme = localStorage.getItem('neuro-theme'); if (theme === 'dark' || theme === 'light') document.documentElement.dataset.theme = theme; }
  catch { /* Theme is optional. */ }
  $('#theme-toggle').addEventListener('click', () => {
    const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('neuro-theme', theme); } catch { /* Keep session theme. */ }
  });
  $('#copy-citation')?.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('#citation-text').textContent); notice('Citation copied.'); }
    catch { notice('Select and copy the citation text above.'); }
  });
  document.querySelectorAll('.search-form[action]').forEach(form => form.addEventListener('submit', () => {
    if ((form.getAttribute('method') || 'get').toLowerCase() !== 'get') return;
    Array.from(form.elements).forEach(input => { if (input.name && input.value === '') input.disabled = true; });
  }));
  window.addEventListener('pageshow', () => {
    document.querySelectorAll('.search-form :disabled').forEach(input => { input.disabled = false; }); sync();
  });
  window.addEventListener('storage', event => { if (event.key === key || event.key === null) { sync(); if ($('#library-grid')) { renderCollections(); renderLibrary(); } } });
  const detail = $('[data-detail-id]');
  if (detail) {
    const state = load(), id = detail.dataset.detailId;
    if (makeRoom(state, id)) { state[id] = { ...state[id], viewed_at: new Date().toISOString() }; persist(state); }
  }
  function element(tag, text, className) {
    const node = document.createElement(tag); if (text) node.textContent = text; if (className) node.className = className; return node;
  }
  let libraryGeneration = 0;
  const organizationDrafts = new Map();
  window.addEventListener('beforeunload', event => {
    if (organizationDrafts.size) { event.preventDefault(); event.returnValue = ''; }
  });
  function renderCollections() {
    const select = $('#library-collection'); if (!select) return;
    const selected = select.value;
    let collections = [];
    try { collections = store.read().collections; } catch { /* Storage unavailable. */ }
    select.replaceChildren();
    for (const name of ['', ...collections]) { const option = element('option', name || 'All collections'); option.value = name; select.append(option); }
    select.value = collections.includes(selected) ? selected : '';
  }
  function paperOrganization(id, entry) {
    const draft = organizationDrafts.get(id), displayed = draft || entry;
    const details = element('details', null, 'paper-organization');
    details.open = !!draft;
    details.append(element('summary', 'Collections and notes'));
    const form = element('form', null, 'stack'), group = element('fieldset');
    group.append(element('legend', 'Collections'));
    let names = []; try { names = store.read().collections; } catch { /* Optional storage. */ }
    if (!names.length) group.append(element('p', 'Create a collection above to organize papers.', 'small muted'));
    for (const name of names) {
      const label = element('label', null, 'check-label'), checkbox = element('input');
      checkbox.type = 'checkbox'; checkbox.name = 'collection'; checkbox.value = name; checkbox.checked = displayed.collections?.includes(name) || false;
      label.append(checkbox, document.createTextNode(name)); group.append(label);
    }
    const label = element('label', 'Your note'), note = element('textarea');
    note.name = 'note'; note.maxLength = 2000; note.rows = 3; note.value = displayed.note || ''; label.append(note);
    const save = element('button', 'Save organization', 'secondary'); save.type = 'submit';
    form.append(group, label, save); details.append(form);
    form.addEventListener('input', () => {
      const value = {note:note.value, collections:new FormData(form).getAll('collection')};
      if (value.note === (entry.note || '') && JSON.stringify(value.collections) === JSON.stringify(entry.collections || [])) organizationDrafts.delete(id);
      else organizationDrafts.set(id, value);
    });
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (store.update(state => {
        if (!state.library[id]) throw new Error('This paper is no longer in your library. Reload the page.');
        state.library[id].note = note.value;
        state.library[id].collections = new FormData(form).getAll('collection').filter(name => state.collections.includes(name));
      })) { organizationDrafts.delete(id); entry.note = note.value; entry.collections = new FormData(form).getAll('collection'); notice('Collections and note saved on this browser.'); details.open = false; }
    });
    return details;
  }
  $('#create-collection')?.addEventListener('submit', event => {
    event.preventDefault(); const input = event.target.elements.name, name = input.value.trim();
    if (!name) return;
    let state; try { state = store.read(); } catch { notice('Browser storage is unavailable.'); return; }
    if (state.collections.includes(name)) { notice('A collection with this name already exists.'); return; }
    if (state.collections.length >= 50) { notice('You can keep up to 50 collections.'); return; }
    if (store.update(state => state.collections.push(name))) { input.value = ''; renderCollections(); renderLibrary(); notice('Collection created. Assign papers using “Collections and notes”.'); }
  });
  $('#rename-collection')?.addEventListener('click', () => {
    const old = $('#library-collection').value;
    if (!old) { notice('Choose a collection first.'); return; }
    const name = prompt('New collection name', old)?.trim();
    if (!name || name === old) return;
    if (name.length > 80) { notice('Use up to 80 characters.'); return; }
    if (store.update(state => {
      if (state.collections.includes(name)) throw new Error('Invalid collection name: it is already in use.');
      state.collections = state.collections.map(value => value === old ? name : value);
      for (const entry of Object.values(state.library)) entry.collections = (entry.collections || []).map(value => value === old ? name : value);
    })) { renderCollections(); $('#library-collection').value = name; renderLibrary(); }
  });
  $('#delete-collection')?.addEventListener('click', () => {
    const name = $('#library-collection').value;
    if (!name) { notice('Choose a collection first.'); return; }
    if (!confirm(`Delete the collection “${name}”? Saved papers and notes will be kept.`)) return;
    if (store.update(state => {
      state.collections = state.collections.filter(value => value !== name);
      for (const entry of Object.values(state.library)) entry.collections = (entry.collections || []).filter(value => value !== name);
    })) { renderCollections(); renderLibrary(); }
  });

  function downloadFile(data, name, type) {
    const url = URL.createObjectURL(new Blob([data], {type})), link = element('a');
    link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  $('#backup-library')?.addEventListener('click', () => {
    try { downloadFile(JSON.stringify({...store.read(), exported_at:new Date().toISOString()}, null, 2), 'neuroreadout-library.json', 'application/json'); }
    catch { notice('The library could not be exported. Browser storage is unavailable.'); }
  });
  let pendingImport = null, importVersion = 0;
  $('#import-library')?.addEventListener('change', async event => {
    const version = ++importVersion;
    pendingImport = null; $('#confirm-import').hidden = true;
    const file = event.target.files[0]; if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('The file exceeds 5 MB. Nothing was changed.');
      const imported = store.validate(JSON.parse(await file.text()));
      if (version !== importVersion) return;
      store.merge(store.read(), imported); // Validate capacity before showing the preview.
      pendingImport = imported;
      $('#import-preview').textContent = `${Object.keys(imported.library).length} paper records, ${imported.searches.length} saved searches, ${imported.collections.length} collections. Merge keeps existing notes and combines saved/read flags and collection memberships.`;
      $('#confirm-import').hidden = false;
    } catch (error) { if (version === importVersion) $('#import-preview').textContent = error instanceof SyntaxError ? 'This is not a valid JSON library file. Nothing was changed.' : error.message; }
    event.target.value = '';
  });
  $('#confirm-import')?.addEventListener('click', () => {
    if (!pendingImport) return;
    try {
      const merged = store.merge(store.read(), pendingImport);
      if (store.update(state => Object.assign(state, merged))) {
        pendingImport = null; $('#confirm-import').hidden = true; $('#import-preview').textContent = 'Library merged successfully.';
        renderCollections(); renderLibrary();
      }
    } catch (error) { $('#import-preview').textContent = error.message; }
  });
  async function renderLibrary() {
    const grid = $('#library-grid'), status = $('#library-status'), generation = ++libraryGeneration;
    const state = load(), filter = $('#library-filter').value;
    const collection = $('#library-collection').value;
    const ids = Object.keys(state).filter(id => /^\d+$/.test(id) && state[id]?.saved && (!collection || state[id].collections?.includes(collection)) && (filter === 'all' || !!state[id].read === (filter === 'read')))
      .sort((a,b) => (state[b].saved_at || '').localeCompare(state[a].saved_at || '') || Number(b)-Number(a));
    grid.replaceChildren(); status.textContent = ids.length ? 'Loading saved papers…' : 'No papers here yet. Save a paper from the research feed.';
    let unavailable = 0;
    // Small batches avoid flooding the API on a large local reading list.
    for (let i = 0; i < ids.length; i += 5) {
      const rows = await Promise.all(ids.slice(i, i + 5).map(async id => {
        try { const response = await fetch('/api/articles/' + id); if (!response.ok) return null; return await response.json(); }
        catch { return null; }
      }));
      if (generation !== libraryGeneration) return;
      rows.forEach((article, index) => {
        const id = ids[i + index];
        const card = element('article', null, 'article-card'); card.dataset.article = id;
        if (!article) {
          unavailable++; card.append(element('h2', 'Paper unavailable'), element('p', 'This paper may be hidden, removed, or temporarily unavailable.'));
        } else {
          const meta = element('div', null, 'card-meta'); meta.append(element('span', article.category_name, 'topic-label topic-' + article.category_id), element('span', article.source + ' · ' + article.date_label)); card.append(meta);
          if (article.source_text_notice) card.append(element('p', 'Source: ' + article.source_text_label, 'small muted'));
          const heading = element('h2'), link = element('a', article.title); link.href = article.path; heading.append(link);
          card.append(heading, element('p', article.summary || (article.summary_unavailable ? 'No summary is available for this record.' : 'Summary is being prepared.'), 'article-summary'));
          if (!article.in_collection) card.append(element('p', article.collection_notice || 'Outside the current research collection; saved link retained.', 'status-note'));
        }
        const actions = element('div', null, 'card-actions');
        const save = element('button', 'Saved', 'save-button secondary'); save.dataset.id = id; save.type = 'button'; actions.append(save);
        const read = element('button', 'Mark read', 'read-button text-button'); read.dataset.id = id; read.type = 'button'; actions.append(read);
        if (article?.in_collection) { const compare = element('button', 'Compare', 'compare-button text-button'); compare.dataset.id = String(article.id); compare.type = 'button'; actions.append(compare); }
        card.append(actions);
        if (state[id].viewed_at) card.append(element('p', 'Last opened: ' + new Date(state[id].viewed_at).toLocaleString(), 'small muted'));
        card.append(paperOrganization(id, state[id])); grid.append(card);
      });
      sync();
    }
    if (ids.length) status.textContent = `${ids.length} saved paper${ids.length === 1 ? '' : 's'}${unavailable ? ` · ${unavailable} unavailable` : ''}. Stored only on this browser.`;
  }
  $('#library-collection')?.addEventListener('change', renderLibrary);
  $('#library-filter')?.addEventListener('change', renderLibrary);
  $('#export-library')?.addEventListener('click', async event => {
    const state = load(), ids = Object.keys(state).filter(id => /^\d+$/.test(id) && state[id]?.saved);
    if (!ids.length) { notice('Save a paper first.'); return; }
    if (ids.length > 100) { notice('RIS export includes the first 100 saved papers.'); }
    event.target.disabled = true;
    try {
      const entries = [];
      for (const id of ids.slice(0, 100)) {
        const response = await fetch(`/api/articles/${id}/citation?format=ris`);
        if (response.ok) entries.push(await response.text());
      }
      if (!entries.length) throw new Error('No available papers');
      const url = URL.createObjectURL(new Blob(entries, { type: 'application/x-research-info-systems' }));
      const link = element('a'); link.href = url; link.download = 'reading-list.ris'; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000); notice(`Exported ${entries.length} papers.`);
    } catch { notice('Export could not complete. Please try again.'); }
    finally { event.target.disabled = false; }
  });
  document.addEventListener('neuro:workspace', sync);
  sync(); if ($('#library-grid')) { renderCollections(); renderLibrary(); }
})();
