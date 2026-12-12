/* Browser-local library: explicit saves, independent read marks and personal collections. */
(() => {
  'use strict';
  const $ = (selector, root = document) => root.querySelector(selector);
  const store = window.neuroStore, notice = window.neuroNotice;
  const clone = value => value === undefined ? undefined : JSON.parse(JSON.stringify(value));
  const equal = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const personalFields = ['saved', 'read', 'saved_at', 'read_at', 'note', 'collections'];
  const cache = new Map(), pendingFetches = new Map();
  let generation = 0, metadataCommit = false, exporting = false, recoveredCount = store.inspect().recoveredCount || 0;
  let shownStorageError = null;
  let pickerId = null, noteDraft = null, pendingImport = null, importVersion = 0;
  const params = new URLSearchParams(location.search);
  let selection = {
    view: params.get('view') === 'read' ? 'read' : 'saved',
    filter: ['read', 'unread'].includes(params.get('status')) ? params.get('status') : 'all',
    collection: params.get('collection') || ''
  };
  if (selection.view === 'read') { selection.filter = 'all'; selection.collection = ''; }

  function node(tag, text, className) {
    const result = document.createElement(tag);
    if (text) result.textContent = text;
    if (className) result.className = className;
    return result;
  }
  function button(text, className, id) {
    const result = node('button', text, className); result.type = 'button';
    if (id) result.id = id;
    return result;
  }
  function link(text, href, className) { const result = node('a', text, className); result.href = href; return result; }
  function readable() {
    const info = store.inspect();
    if (!info.state) { notice(info.error || 'Your library could not be opened. Open Library to recover your data.', {href:'/library/'}); return null; }
    return info.state;
  }
  function snapshotFrom(article, id) {
    const result = {};
    for (const [field, max] of Object.entries({title:4000, doi:300, source:80, source_id:200})) {
      if (article[field]) result[field] = String(article[field]).replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, '').slice(0, max);
    }
    // An old catalogue ID can redirect to a canonical source record with a different ID.
    // Keep a valid link for the saved ID; optional identity must never block a personal action.
    result.path = `/articles/${id}`;
    if (typeof article.path === 'string' && article.path.length <= 2048 &&
        new RegExp(`^/articles/${id}(?:-[^\\s/?#\\\\]+)?/?$`).test(article.path) && !/%(?:2f|5c|00|0a|0d)/i.test(article.path)) result.path = article.path;
    try {
      const url = new URL(article.url);
      if (String(article.url).length <= 2048 && !/[\s\\\u0000-\u001f\u007f]/.test(article.url) && ['https:', 'http:'].includes(url.protocol) && !url.username && !url.password) result.url = url.href;
    } catch { /* Missing or unusable original links do not prevent saving a paper. */ }
    return result;
  }
  function paperSnapshot(id) {
    const article = cache.get(id);
    if (article) return snapshotFrom(article, id);
    const root = document.querySelector(`[data-article="${id}"], [data-detail-id="${id}"]`);
    if (!root) return {};
    return snapshotFrom({title:root.dataset.paperTitle, path:root.dataset.paperPath, url:root.dataset.paperUrl,
      doi:root.dataset.paperDoi, source:root.dataset.paperSource, source_id:root.dataset.paperSourceId}, id);
  }
  function entryFor(state, id) {
    store.ensureRoom(state.library, id);
    const entry = state.library[id] ||= {};
    const snapshot = paperSnapshot(id);
    if (snapshot.title) entry.snapshot = {...entry.snapshot, ...snapshot};
    return entry;
  }
  function saveEntry(entry) {
    if (!entry.saved) { entry.saved = true; entry.saved_at = new Date().toISOString(); }
  }

  // Undo changes only fields touched by this action and refuses to overwrite newer edits.
  function mutate(change) {
    const before = readable(); if (!before) return null;
    if (!store.update(change)) return null;
    const after = store.read(), changes = [];
    const emptyEntry = {saved:false, read:false, note:'', collections:[]};
    for (const id of new Set([...Object.keys(before.library), ...Object.keys(after.library)])) {
      const previous = before.library[id];
      if (!after.library[id] && previous && !previous.saved && !previous.read && !previous.note && !previous.collections?.length) continue;
      for (const field of personalFields) {
        const oldValue = (before.library[id] || emptyEntry)[field], newValue = (after.library[id] || emptyEntry)[field];
        if (!equal(oldValue, newValue)) changes.push({id, field, before:clone(oldValue), after:clone(newValue)});
      }
    }
    const changedCollections = !equal(before.collections, after.collections);
    let undone = false;
    return {undo: () => {
      if (undone) return;
      if (store.update(state => {
        if ((changedCollections && !equal(state.collections, after.collections)) ||
            changes.some(item => !equal(state.library[item.id]?.[item.field], item.after))) {
          throw new Error('This paper or collection changed since that action. Undo would overwrite newer work.');
        }
        if (changedCollections) state.collections = clone(before.collections);
        for (const item of changes) {
          const entry = state.library[item.id] ||= {};
          if (item.before === undefined) delete entry[item.field]; else entry[item.field] = clone(item.before);
        }
      })) { undone = true; notice('Change undone.'); }
    }};
  }
  function announce(result, text, options = {}) { if (result) notice(text, {...options, undo:result.undo}); }

  function restoreFocus(opener) {
    if (opener?.isConnected && !opener.closest('[hidden]')) { opener.focus(); return; }
    if (opener?.dataset.id) {
      const className = [...opener.classList].find(value => value.endsWith('-button'));
      const replacement = className && document.querySelector(`.${className}[data-id="${opener.dataset.id}"]`);
      if (replacement) { replacement.focus(); return; }
    }
    $('#library-view-title')?.focus();
  }
  function makeDialog(id, title) {
    const dialog = node('dialog'); dialog.id = id; dialog.setAttribute('aria-labelledby', id + '-title');
    const header = node('div', null, 'dialog-header'), heading = node('h2', title); heading.id = id + '-title';
    const close = button('Close', 'text-button'); close.dataset.dialogClose = '';
    header.append(heading, close); const body = node('div', null, 'dialog-body'); dialog.append(header, body);
    dialog.addEventListener('close', () => restoreFocus(dialog.opener));
    document.body.append(dialog); return {dialog, body, heading, close};
  }
  const picker = makeDialog('paper-collections-dialog', 'Organize paper');
  const pickerTitle = node('p', '', 'paper-dialog-title'); pickerTitle.id = 'paper-collections-title';
  const pickerHelp = node('p', 'Adding to a collection also saves this paper to your Library.', 'small muted');
  const choices = node('fieldset'); choices.id = 'paper-collection-choices';
  const createForm = node('form', null, 'stack'); createForm.id = 'paper-create-collection';
  const createLabel = node('label', 'New collection'), createInput = node('input');
  createInput.name = 'name'; createInput.maxLength = 80; createInput.required = true;
  createLabel.append(createInput); const createSubmit = button('Create and add'); createSubmit.type = 'submit';
  createForm.append(createLabel, createSubmit);
  const pickerNote = button('Edit note', 'secondary');
  const removePaper = button('Remove from library', 'text-button danger', 'remove-paper');
  picker.body.append(pickerTitle, pickerHelp, choices, createForm, pickerNote, removePaper);

  const note = makeDialog('paper-note-dialog', 'Your note');
  const noteTitle = node('p', '', 'paper-dialog-title');
  const noteForm = node('form', null, 'stack'); noteForm.id = 'paper-note-form';
  const noteLabel = node('label', 'Why this paper matters to you'), noteInput = node('textarea');
  noteInput.name = 'note'; noteInput.maxLength = 2000; noteInput.rows = 6; noteLabel.append(noteInput);
  const noteConflict = node('div', null, 'status-note'); noteConflict.id = 'note-conflict'; noteConflict.hidden = true;
  const conflictText = node('p', 'This note or saved paper changed in another tab. Copy your draft before loading the current note.');
  const reloadNote = button('Load current note', 'secondary', 'reload-note'); noteConflict.append(conflictText, reloadNote);
  const noteSubmit = button('Save note'); noteSubmit.type = 'submit';
  noteForm.append(noteLabel, node('p', 'Notes stay in this browser and are included in library backups. Saving a note also saves the paper.', 'small muted'), noteConflict, noteSubmit);
  note.body.append(noteTitle, noteForm);

  const confirmation = makeDialog('library-confirm', 'Confirm action');
  const confirmationText = node('p'), confirmButton = button('Continue', null, 'confirm-action');
  const cancelButton = button('Cancel', 'secondary'); const confirmActions = node('div', null, 'detail-actions');
  confirmActions.append(cancelButton, confirmButton); confirmation.body.append(confirmationText, confirmActions);
  let confirmResolve = null;
  function confirmAction(title, text, label) {
    if (confirmResolve) return Promise.resolve(false);
    confirmation.heading.textContent = title; confirmationText.textContent = text; confirmButton.textContent = label;
    confirmation.dialog.opener = document.activeElement; confirmation.dialog.returnValue = '';
    confirmation.dialog.showModal(); cancelButton.focus();
    return new Promise(resolve => { confirmResolve = resolve; });
  }
  confirmButton.addEventListener('click', () => confirmation.dialog.close('confirmed'));
  cancelButton.addEventListener('click', () => confirmation.dialog.close());
  confirmation.dialog.addEventListener('close', () => {
    const resolve = confirmResolve; confirmResolve = null; resolve?.(confirmation.dialog.returnValue === 'confirmed');
  });

  function renderPicker() {
    if (!pickerId || !picker.dialog.open) return;
    const state = store.inspect().state; if (!state) { choices.replaceChildren(node('p', 'Your library is unavailable. Close this dialog and open Library to recover it.')); return; }
    const entry = state.library[pickerId] || {}, snapshot = paperSnapshot(pickerId);
    pickerTitle.textContent = snapshot.title || entry.snapshot?.title || `Paper #${pickerId}`;
    const focusedName = choices.contains(document.activeElement) ? document.activeElement.value : null;
    choices.replaceChildren(node('legend', 'Collections'));
    if (!state.collections.length) choices.append(node('p', 'Create your first collection below.', 'small muted'));
    for (const name of state.collections) {
      const label = node('label', null, 'check-label'), input = node('input');
      input.type = 'checkbox'; input.className = 'collection-choice'; input.value = name; input.dataset.name = name;
      input.checked = entry.collections?.includes(name) || false;
      input.addEventListener('change', () => {
        const checked = input.checked, id = pickerId;
        const result = mutate(current => {
          if (!current.collections.includes(name)) throw new Error('This collection changed. Choose it again.');
          const item = entryFor(current, id), names = new Set(item.collections || []);
          if (checked) { names.add(name); saveEntry(item); } else names.delete(name);
          item.collections = [...names];
        });
        if (!result) renderPicker();
        announce(result, checked ? `Saved in Library and added to “${name}”.` : `Removed from “${name}”. Kept in Library.`);
      });
      label.append(input, document.createTextNode(name)); choices.append(label);
      if (focusedName === name) input.focus();
    }
    removePaper.hidden = !entry.saved;
    pickerNote.textContent = entry.note ? 'Edit note' : 'Add note';
  }
  function openPicker(id, opener) {
    if (!readable()) return;
    pickerId = id; picker.dialog.opener = opener; createInput.value = '';
    picker.dialog.showModal(); renderPicker();
  }
  picker.dialog.addEventListener('close', () => { pickerId = null; });
  function validateName(state, name, old) {
    if (!name || name.length > 80) throw new Error('Use a collection name between 1 and 80 characters.');
    if (name !== old && state.collections.includes(name)) throw new Error('A collection with this name already exists.');
    if (!old && state.collections.length >= 50) throw new Error('You can keep up to 50 collections. Rename or remove one first.');
  }
  createForm.addEventListener('submit', event => {
    event.preventDefault(); const name = createInput.value.trim(), id = pickerId;
    const result = mutate(state => {
      validateName(state, name); const entry = entryFor(state, id);
      state.collections.push(name); entry.collections = [...new Set([...(entry.collections || []), name])]; saveEntry(entry);
    });
    if (result) createInput.value = '';
    announce(result, `Created “${name}” and added this paper. Saved in Library.`);
  });
  removePaper.addEventListener('click', async () => {
    const id = pickerId, state = readable(); if (!state) return;
    const entry = state.library[id]; if (!entry?.saved) return;
    const signature = personalFields.map(field => entry[field]);
    if ((entry.note || entry.collections?.length) && !await confirmAction('Remove from library?',
      `This removes the paper from ${entry.collections?.length || 0} collection(s)${entry.note ? ' and deletes your note' : ''}. Your read mark is kept. You can undo this action.`, 'Remove from library')) return;
    const result = mutate(current => {
      const item = current.library[id];
      if (!item || !equal(personalFields.map(field => item[field]), signature)) throw new Error('This paper changed. Review its current note and collections before removing it.');
      item.saved = false; delete item.saved_at; item.note = ''; item.collections = [];
    });
    if (result) picker.dialog.close();
    announce(result, 'Removed from Library. Any read mark was kept.');
  });

  function openNote(id, opener) {
    const state = readable(); if (!state) return;
    const entry = state.library[id] || {};
    noteDraft = {id, original:entry.note || '', wasSaved:!!entry.saved};
    noteInput.value = noteDraft.original; noteConflict.hidden = true;
    noteTitle.textContent = paperSnapshot(id).title || entry.snapshot?.title || `Paper #${id}`;
    note.dialog.opener = opener; note.dialog.showModal(); noteInput.focus();
  }
  const noteDirty = () => noteDraft && noteInput.value !== noteDraft.original;
  async function closeNote() {
    if (noteDirty() && !await confirmAction('Discard this draft?', 'Your unsaved note will be discarded. The saved note stays unchanged.', 'Discard draft')) return;
    noteDraft = null; note.dialog.close();
  }
  note.close.addEventListener('click', event => { event.stopPropagation(); closeNote(); });
  note.dialog.addEventListener('cancel', event => { event.preventDefault(); closeNote(); });
  window.addEventListener('beforeunload', event => { if (noteDirty()) { event.preventDefault(); event.returnValue = ''; } });
  noteForm.addEventListener('submit', event => {
    event.preventDefault(); if (!noteDraft) return;
    const {id, original, wasSaved} = noteDraft, value = noteInput.value;
    const result = mutate(state => {
      const previous = state.library[id];
      if ((previous?.note || '') !== original || (wasSaved && !previous?.saved)) {
        noteConflict.hidden = false; throw new Error('This note or saved paper changed. Your draft is still here; load the current note before saving.');
      }
      const entry = entryFor(state, id); entry.note = value; if (value) saveEntry(entry);
    });
    if (result) { noteDraft = null; note.dialog.close(); }
    announce(result, value ? 'Note saved in Library.' : 'Note removed.');
  });
  reloadNote.addEventListener('click', async () => {
    if (!noteDraft) return;
    if (noteDirty() && !await confirmAction('Replace this draft?', 'Copy any text you want to keep first. Loading the saved note replaces this unsaved draft.', 'Load current note')) return;
    const state = readable(); if (!state) return;
    const entry = state.library[noteDraft.id] || {};
    noteDraft.original = entry.note || ''; noteDraft.wasSaved = !!entry.saved;
    noteInput.value = noteDraft.original; noteConflict.hidden = true; noteInput.focus();
  });
  pickerNote.addEventListener('click', () => {
    const id = pickerId, opener = picker.dialog.opener; picker.dialog.close(); openNote(id, opener);
  });

  document.addEventListener('click', event => {
    const target = event.target.closest('.save-button,.read-button,.collection-button,.note-button');
    if (!target || !/^[1-9]\d{0,9}$/.test(target.dataset.id)) return;
    const id = target.dataset.id, state = readable(); if (!state) return;
    if (target.matches('.collection-button') || (target.matches('.save-button') && state.library[id]?.saved)) { openPicker(id, target); return; }
    if (target.matches('.note-button')) { openNote(id, target); return; }
    if (target.matches('.save-button')) {
      announce(mutate(current => saveEntry(entryFor(current, id))), 'Saved to Library on this browser.', {href:'/library/'});
    } else {
      const value = !state.library[id]?.read;
      announce(mutate(current => {
        const entry = entryFor(current, id); entry.read = value;
        if (value) entry.read_at = new Date().toISOString(); else delete entry.read_at;
      }), value ? 'Marked read. Saved papers are unchanged.' : 'Marked unread.', value ? {href:'/library/?view=read', linkText:'Open read history'} : {});
    }
  });

  function sync(state) {
    const count = $('#saved-count'); if (count) count.textContent = state ? String(Object.values(state.library).filter(entry => entry.saved).length) : '—';
    document.querySelectorAll('.save-button,.read-button,.collection-button,.note-button').forEach(control => { control.disabled = !state; });
    if (state) {
      document.querySelectorAll('.save-button').forEach(control => {
        const saved = !!state.library[control.dataset.id]?.saved;
        control.setAttribute('aria-pressed', String(saved)); control.textContent = saved ? 'Saved' : control.closest('[data-article]') ? 'Save' : 'Save to library';
        control.title = saved ? 'Organize or remove this saved paper' : 'Save to Library on this browser';
        if (saved) control.setAttribute('aria-haspopup', 'dialog'); else control.removeAttribute('aria-haspopup');
      });
      document.querySelectorAll('.read-button').forEach(control => {
        const read = !!state.library[control.dataset.id]?.read;
        control.setAttribute('aria-pressed', String(read)); control.textContent = read ? 'Mark unread' : 'Mark read';
        control.title = read ? 'Remove your manual read mark' : 'Record that you have read this research record. This does not save it.';
      });
      document.querySelectorAll('[data-article]').forEach(card => card.classList.toggle('is-read', !!state.library[card.dataset.article]?.read));
      document.querySelectorAll('.note-button').forEach(control => { control.textContent = state.library[control.dataset.id]?.note ? 'Edit note' : 'Add note'; });
    }
    document.dispatchEvent(new Event('neuro:cards'));
  }

  function setView(values, push = true) {
    selection = {...selection, ...values};
    if (selection.view === 'read') { selection.collection = ''; selection.filter = 'all'; }
    if ($('#library-grid')) {
      const url = new URL(location.href);
      for (const key of ['view', 'status', 'collection']) url.searchParams.delete(key);
      if (selection.view === 'read') url.searchParams.set('view', 'read');
      if (selection.filter !== 'all') url.searchParams.set('status', selection.filter);
      if (selection.collection) url.searchParams.set('collection', selection.collection);
      if (push) history.pushState(null, '', url);
      refresh();
    }
  }
  function renderNavigation(state) {
    const select = $('#library-collection'); if (!select || !state) return;
    if (selection.collection && !state.collections.includes(selection.collection)) {
      selection.collection = '';
      const url = new URL(location.href); url.searchParams.delete('collection'); history.replaceState(null, '', url);
    }
    const manage = $('#manage-collection'), managed = manage.value;
    select.replaceChildren(new Option('All collections', ''), ...state.collections.map(name => new Option(name, name)));
    select.value = selection.collection;
    manage.replaceChildren(new Option('Choose a collection', ''), ...state.collections.map(name => new Option(name, name)));
    manage.value = state.collections.includes(managed) ? managed : '';
    $('#rename-collection').disabled = $('#delete-collection').disabled = !manage.value;
    $('#library-filter').value = selection.filter;
    $('#library-status-filter').hidden = selection.view === 'read';
    $('#library-all').setAttribute('aria-current', String(selection.view === 'saved' && !selection.collection));
    $('#library-history').setAttribute('aria-current', String(selection.view === 'read'));
    const links = $('#collection-links');
    if (links) {
      const focused = links.contains(document.activeElement) ? document.activeElement.dataset.name : null;
      links.replaceChildren();
      for (const name of state.collections) {
        const count = Object.values(state.library).filter(entry => entry.saved && entry.collections?.includes(name)).length;
        const control = button(`${name} (${count})`, 'text-button'); control.dataset.name = name;
        control.setAttribute('aria-current', String(selection.view === 'saved' && selection.collection === name));
        control.addEventListener('click', () => setView({view:'saved', collection:name, filter:selection.view === 'saved' ? selection.filter : 'all'}));
        links.append(control); if (focused === name) control.focus();
      }
    }
  }
  $('#library-all')?.addEventListener('click', () => setView({view:'saved', collection:'', filter:'all'}));
  $('#library-history')?.addEventListener('click', () => setView({view:'read'}));
  $('#library-collection')?.addEventListener('change', event => setView({view:'saved', collection:event.target.value, filter:selection.view === 'saved' ? selection.filter : 'all'}));
  $('#library-filter')?.addEventListener('change', event => setView({filter:event.target.value}));
  window.addEventListener('popstate', () => {
    const p = new URLSearchParams(location.search);
    setView({view:p.get('view') === 'read' ? 'read' : 'saved', collection:p.get('collection') || '', filter:['read','unread'].includes(p.get('status')) ? p.get('status') : 'all'}, false);
  });

  $('#create-collection')?.addEventListener('submit', event => {
    event.preventDefault(); const input = event.target.elements.name, name = input.value.trim();
    const result = mutate(state => { validateName(state, name); state.collections.push(name); });
    if (result) { input.value = ''; $('#manage-collection').value = name; $('#manage-collection').dispatchEvent(new Event('change')); }
    announce(result, `Created “${name}”. Use Add to collection on a paper to fill it.`);
  });
  $('#manage-collection')?.addEventListener('change', event => {
    $('#rename-collection-name').value = event.target.value;
    $('#rename-collection').disabled = $('#delete-collection').disabled = !event.target.value;
  });
  $('#rename-collection')?.addEventListener('click', () => {
    const old = $('#manage-collection').value, name = $('#rename-collection-name').value.trim();
    if (!old || name === old) return;
    const wasSelected = selection.collection === old;
    const result = mutate(state => {
      if (!state.collections.includes(old)) throw new Error('This collection changed. Select it again.');
      validateName(state, name, old); state.collections = state.collections.map(value => value === old ? name : value);
      for (const entry of Object.values(state.library)) entry.collections = (entry.collections || []).map(value => value === old ? name : value);
    });
    if (result) {
      if (wasSelected) setView({collection:name});
      $('#manage-collection').value = name; $('#manage-collection').dispatchEvent(new Event('change'));
    }
    announce(result, `Renamed collection to “${name}”.`);
  });
  $('#delete-collection')?.addEventListener('click', async () => {
    const name = $('#manage-collection').value, state = readable(); if (!name || !state) return;
    const count = Object.values(state.library).filter(entry => entry.collections?.includes(name)).length;
    if (!await confirmAction('Delete collection?', `Delete “${name}” with ${count} paper(s)? Saved papers, notes and read marks will be kept.`, 'Delete collection')) return;
    announce(mutate(current => {
      if (!current.collections.includes(name)) throw new Error('This collection was already removed.');
      current.collections = current.collections.filter(value => value !== name);
      for (const entry of Object.values(current.library)) entry.collections = (entry.collections || []).filter(value => value !== name);
    }), `Deleted “${name}”. Saved papers and notes were kept.`);
  });

  async function request(url, format = 'json') {
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 10000);
    try {
      const response = await fetch(url, {signal:controller.signal});
      if (!response.ok) return null;
      return await (format === 'text' ? response.text() : response.json());
    } finally { clearTimeout(timer); }
  }
  async function fetchArticle(id) {
    if (cache.has(id)) return cache.get(id);
    if (pendingFetches.has(id)) return pendingFetches.get(id);
    const promise = (async () => {
      try { return await request('/api/articles/' + id); }
      catch { return null; }
    })();
    pendingFetches.set(id, promise);
    const value = await promise; pendingFetches.delete(id); cache.set(id, value); return value;
  }
  function cardFor(id, entry, article, loading = false) {
    const card = node('article', null, 'article-card'); card.dataset.article = id;
    const snapshot = article ? snapshotFrom(article, id) : entry.snapshot || {};
    for (const [key, value] of Object.entries(snapshot)) card.dataset['paper' + key.split('_').map(part => part[0].toUpperCase() + part.slice(1)).join('')] = value;
    const heading = node('h2'); heading.id = 'library-paper-' + id; card.setAttribute('aria-labelledby', heading.id);
    if (article) {
      const meta = node('div', null, 'card-meta'); meta.append(node('span', article.category_name, 'topic-label topic-' + article.category_id), node('span', `${article.source} · ${article.date_label}`)); card.append(meta);
      if (article.source_text_notice) card.append(node('p', 'Source: ' + article.source_text_label, 'small muted'));
      heading.append(link(article.title, article.path)); card.append(heading);
      card.append(node('p', article.summary || 'No summary is available for this record.', 'article-summary'));
      if (!article.in_collection) card.append(node('p', article.collection_notice || 'Outside the current research catalogue; your saved paper is kept.', 'status-note'));
    } else {
      heading.textContent = snapshot.title || `Paper #${id}`; card.append(heading);
      card.append(node('p', loading ? 'Loading article details. Your notes and collections are available now.' : `Paper #${id} is temporarily unavailable, hidden or removed. Your notes and collections are kept.`, 'status-note'));
      if (snapshot.title) card.append(node('p', 'Title and links were recorded when this paper was available.', 'small muted'));
      const retry = button('Retry', 'secondary'); retry.addEventListener('click', () => { cache.delete(id); renderLibrary(); });
      if (!loading) card.append(retry);
      if (snapshot.path) card.append(link('Open saved paper link', snapshot.path, 'text-button'));
      if (snapshot.url) { const source = link('Original source', snapshot.url, 'text-button'); source.target = '_blank'; source.rel = 'noopener noreferrer'; card.append(source); }
    }
    const actions = node('div', null, 'card-actions');
    for (const [text, className] of [['Save','save-button secondary'], ['Add to collection','collection-button text-button'], [entry.note ? 'Edit note' : 'Add note','note-button text-button'], ['Mark read','read-button text-button']]) {
      const control = button(text, className); control.dataset.id = id; actions.append(control);
    }
    if (article?.in_collection) { const compare = button('Compare', 'compare-button text-button'); compare.dataset.id = id; actions.append(compare); }
    card.append(actions);
    if (entry.read) card.append(node('p', 'Marked read' + (entry.read_at ? ' · ' + new Date(entry.read_at).toLocaleDateString() : ''), 'small muted'));
    if (entry.viewed_at) card.append(node('p', 'Last opened: ' + new Date(entry.viewed_at).toLocaleString(), 'small muted'));
    if (entry.collections?.length) {
      const labels = node('div', null, 'organization-preview');
      for (const name of entry.collections) labels.append(node('span', name, 'topic-label'));
      card.append(labels);
    }
    if (entry.note) card.append(node('p', entry.note, 'paper-note-preview'));
    return card;
  }
  function focusToken(grid) {
    const active = document.activeElement, card = active.closest?.('[data-article]');
    if (!card || !grid.contains(active)) return null;
    return {id:card.dataset.article, className:[...active.classList].find(value => value.endsWith('-button')), index:[...grid.children].indexOf(card)};
  }
  function restoreCardFocus(grid, token) {
    if (!token) return;
    const card = [...grid.children].find(item => item.dataset.article === token.id) || grid.children[Math.min(token.index, grid.children.length - 1)];
    const target = token.className && card?.querySelector('.' + token.className);
    (target || card?.querySelector('a,button') || $('#library-view-title'))?.focus({preventScroll:true});
  }
  async function renderLibrary() {
    const grid = $('#library-grid'); if (!grid) return;
    const currentGeneration = ++generation, info = store.inspect();
    const error = $('#library-storage-error'), status = $('#library-status'), exportButton = $('#export-library');
    error.hidden = !!info.state;
    if (!info.state) {
      $('#library-storage-message').textContent = info.error;
      grid.replaceChildren(); grid.removeAttribute('aria-busy'); status.textContent = 'Your saved data could not be opened. It has not been cleared.';
      exportButton.disabled = true; return;
    }
    const state = info.state, ids = store.selectIds(state, selection);
    const title = selection.view === 'read' ? 'Read history' : selection.collection || 'Saved papers';
    $('#library-view-title').textContent = title;
    $('#library-view-description').textContent = selection.view === 'read'
      ? 'Every paper you explicitly marked read, including papers you did not save. Opening a paper does not mark it read.'
      : selection.collection ? 'Papers saved for this collection. Removing a paper from this collection keeps it in Library.' : 'Papers you chose to keep. Use collections and notes to remember why they matter.';
    exportButton.textContent = ids.length > 100 ? `Export RIS · first 100 of ${ids.length}` : `Export RIS · ${ids.length} paper${ids.length === 1 ? '' : 's'}`;
    exportButton.disabled = exporting || !ids.length;
    if (!ids.length) {
      const token = focusToken(grid), empty = node('div', null, 'empty-state');
      empty.append(node('h2', selection.view === 'read' ? 'No read marks yet' : selection.collection ? 'This collection is empty' : selection.filter !== 'all' ? 'No papers match this status' : 'No saved papers yet'));
      empty.append(node('p', selection.view === 'read' ? 'Use Mark read on a paper to record your progress. Saving remains a separate choice.' : selection.collection ? 'Open Saved papers and use Add to collection on a paper.' : selection.filter !== 'all' ? 'Choose All saved papers to reset the filters.' : 'Use Save or Add to collection on a paper to keep it here.'));
      if (selection.collection || selection.filter !== 'all') {
        const reset = button('Show all saved papers'); reset.addEventListener('click', () => setView({view:'saved', collection:'', filter:'all'})); empty.append(reset);
      } else empty.append(link('Browse papers', '/', 'button'));
      grid.replaceChildren(empty); status.textContent = '0 papers in this view.'; grid.removeAttribute('aria-busy'); restoreCardFocus(grid, token); return;
    }
    // Render personal data immediately, even when the article service is offline or slow.
    const firstFocus = focusToken(grid), initial = document.createDocumentFragment();
    ids.forEach(id => initial.append(cardFor(id, state.library[id], cache.get(id), !cache.has(id))));
    grid.replaceChildren(initial); grid.removeAttribute('aria-busy'); sync(state); restoreCardFocus(grid, firstFocus);
    status.textContent = `${ids.length} paper(s) in this view. Loading article details…`;
    const rows = [];
    for (let index = 0; index < ids.length; index += 5) {
      const batch = await Promise.all(ids.slice(index, index + 5).map(fetchArticle)); rows.push(...batch);
      if (currentGeneration !== generation) return;
      batch.forEach((article, offset) => {
        const id = ids[index + offset], old = grid.querySelector(`[data-article="${id}"]`);
        if (!old) return;
        const token = old.contains(document.activeElement) ? focusToken(grid) : null;
        old.replaceWith(cardFor(id, state.library[id], article)); restoreCardFocus(grid, token);
      });
      sync(state);
      status.textContent = `${ids.length} paper(s) in this view. Loaded details for ${rows.length} of ${ids.length}.`;
    }
    // Only optional identity metadata is refreshed; explicit flags and notes are never replaced by network results.
    const updates = rows.map((article, index) => article ? {id:ids[index], snapshot:snapshotFrom(article, ids[index])} : null)
      .filter(item => item && !equal(state.library[item.id]?.snapshot, item.snapshot));
    if (updates.length) {
      metadataCommit = true;
      try { store.update(current => {
        for (const item of updates) if (current.library[item.id]) current.library[item.id].snapshot = item.snapshot;
      }); } finally { metadataCommit = false; }
    }
    const unavailable = rows.filter(article => !article).length;
    status.textContent = `${ids.length} paper${ids.length === 1 ? '' : 's'} in this view${unavailable ? ` · ${unavailable} unavailable` : ''}. Stored only in this browser.`;
    sync(store.inspect().state);
  }
  function refresh() {
    const info = store.inspect(); sync(info.state);
    if (!info.state && !$('#library-grid') && shownStorageError !== info.error) {
      shownStorageError = info.error;
      notice(info.error, {href:'/library/', linkText:'Open library recovery', persistent:true});
    } else if (info.state) shownStorageError = null;
    recoveredCount = Math.max(recoveredCount, info.recoveredCount || 0);
    if ($('#library-recovered') && recoveredCount) {
      $('#library-recovered').hidden = false;
      $('#library-recovered').textContent = `Recovered ${recoveredCount} paper(s) with notes or collections in Saved. Existing read marks were kept.`;
    }
    renderNavigation(info.state); renderPicker();
    if ($('#library-discovery')) document.dispatchEvent(new Event('neuro:library-view'));
    if (noteDraft && info.state) {
      const entry = info.state.library[noteDraft.id];
      noteConflict.hidden = (entry?.note || '') === noteDraft.original && (!noteDraft.wasSaved || !!entry?.saved);
    }
    if (!metadataCommit) renderLibrary();
  }

  function download(data, name, type) {
    const url = URL.createObjectURL(new Blob([data], {type})), control = link('', url);
    control.download = name; document.body.append(control); control.click(); control.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  $('#export-library')?.addEventListener('click', async () => {
    const state = readable(); if (!state || exporting) return;
    const fullIds = store.selectIds(state, selection), ids = fullIds.slice(0, 100); if (!ids.length) return;
    const scope = selection.view === 'read' ? 'Read history' : selection.collection || 'Saved papers';
    exporting = true; $('#export-library').disabled = true;
    const entries = [], skipped = [], output = $('#library-export-result');
    output.textContent = `Exporting ${ids.length} paper(s) from ${scope}${fullIds.length > 100 ? ` (first 100 of ${fullIds.length})` : ''}…`;
    try {
      for (let index = 0; index < ids.length; index += 5) {
        const batch = ids.slice(index, index + 5);
        const rows = await Promise.all(batch.map(async id => {
          try { return await request(`/api/articles/${id}/citation?format=ris`, 'text'); } catch { return null; }
        }));
        rows.forEach((text, i) => text ? entries.push(text.trimEnd() + '\n') : skipped.push(batch[i]));
      }
      if (entries.length) download(entries.join('\n'), 'neuroreadout-selection.ris', 'application/x-research-info-systems');
      output.textContent = `${entries.length ? 'Exported' : 'Could not export'} ${entries.length} of ${ids.length} selected paper(s) from ${scope}.${fullIds.length > 100 ? ` Only the first 100 of ${fullIds.length} were selected.` : ''}${skipped.length ? ' Skipped unavailable citations: ' + skipped.map(id => `#${id}`).join(', ') + '.' : ''}`;
      notice(entries.length ? `Exported ${entries.length} paper(s). See the export result for details.` : 'No citations were available. Your library is unchanged.');
    } finally { exporting = false; renderLibrary(); }
  });
  $('#backup-library')?.addEventListener('click', () => {
    const state = readable(); if (state) download(JSON.stringify({...state, exported_at:new Date().toISOString()}, null, 2), 'neuroreadout-library.json', 'application/json');
  });
  function downloadRaw() {
    try { const raw = store.raw(); download(JSON.stringify(raw, null, 2), 'neuroreadout-library-original-data.json', 'application/json'); }
    catch { notice('Browser storage is unavailable. The original data could not be downloaded.'); }
  }
  $('#download-raw-library')?.addEventListener('click', downloadRaw);
  $('#download-raw-backup')?.addEventListener('click', downloadRaw);
  function previewImport(imported, recovered = 0) {
    const info = store.inspect(), preview = $('#import-preview');
    $('#confirm-import').hidden = true; $('#recover-library').hidden = true; $('#recovery-warning').hidden = true;
    if (info.reason === 'corrupt') {
      pendingImport = {imported, recovered, raw:store.raw(), recovery:true};
      preview.textContent = `This backup contains ${Object.keys(imported.library).length} paper records, ${imported.collections.length} collections and ${imported.searches.length} saved searches. Restoring it replaces the damaged library; a copy of the original data is kept first.${recovered ? ` ${recovered} annotated paper(s) will be restored to Saved.` : ''}`;
      $('#recover-library').hidden = false; $('#recovery-warning').hidden = false; return;
    }
    if (!info.state) { pendingImport = null; preview.textContent = info.error; return; }
    store.merge(info.state, imported);
    const restored = Object.entries(imported.library).filter(([id, entry]) => (entry.saved && !info.state.library[id]?.saved) || (entry.read && !info.state.library[id]?.read)).length;
    const retainedNotes = Object.entries(imported.library).filter(([id, entry]) => entry.note && info.state.library[id]?.note && entry.note !== info.state.library[id].note).length;
    pendingImport = {imported, recovered, raw:store.raw(), recovery:false};
    preview.textContent = `${Object.keys(imported.library).length} paper records, ${imported.collections.length} collections and ${imported.searches.length} saved searches. Adding this backup combines collections and saved/read marks; old marks may return (${restored} paper record(s)). Existing notes are kept (${retainedNotes} differing incoming note(s) will not replace them).${recovered ? ` ${recovered} annotated paper(s) will be restored to Saved.` : ''} Nothing changes until you confirm.`;
    $('#confirm-import').hidden = false;
  }
  $('#import-library')?.addEventListener('change', async event => {
    const version = ++importVersion, file = event.target.files[0]; pendingImport = null;
    $('#confirm-import').hidden = true; $('#recover-library').hidden = true; $('#recovery-warning').hidden = true;
    if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('The file exceeds 5 MB. Nothing was changed.');
      const info = store.inspectImport(JSON.parse(await file.text()));
      if (version !== importVersion) return;
      previewImport(info.state, info.recoveredCount);
    } catch (error) { if (version === importVersion) $('#import-preview').textContent = error instanceof SyntaxError ? 'This is not a valid JSON library file. Nothing was changed.' : error.message; }
    event.target.value = '';
  });
  $('#confirm-import')?.addEventListener('click', () => {
    if (!pendingImport || pendingImport.recovery) return;
    try {
      if (!equal(store.raw(), pendingImport.raw)) { previewImport(pendingImport.imported, pendingImport.recovered); notice('Your library changed. Review the updated preview before adding the backup.'); return; }
      const imported = pendingImport.imported, recovered = pendingImport.recovered;
      if (store.update(current => Object.assign(current, store.merge(current, imported)))) {
        pendingImport = null; $('#confirm-import').hidden = true; $('#import-preview').textContent = 'Backup data added. Existing notes were kept.';
        recoveredCount += recovered; refresh();
      }
    } catch (error) { $('#import-preview').textContent = error.message; }
  });
  $('#recover-library')?.addEventListener('click', async () => {
    if (!pendingImport?.recovery) return;
    const pending = pendingImport;
    if (!await confirmAction('Restore this backup?', 'The damaged library will be replaced by this backup. Its original data will be kept in this browser first. You can also download the original data before continuing.', 'Restore backup')) return;
    if (pending !== pendingImport) return;
    if (store.recover(pending.imported, pending.raw)) {
      pendingImport = null; $('#recover-library').hidden = true; $('#recovery-warning').hidden = true;
      $('#import-preview').textContent = 'Library restored. A copy of the original damaged data was kept in this browser.';
      recoveredCount += pending.recovered; refresh();
    }
  });

  document.addEventListener('neuro:workspace', refresh);
  document.addEventListener('neuro:feed-appended', () => sync(store.inspect().state));
  document.addEventListener('neuro:discovery-cards', () => sync(store.inspect().state));
  window.addEventListener('storage', event => {
    if (event.key === null || event.key === store.key || store.legacyKeys?.includes(event.key)) refresh();
  });
  window.addEventListener('pageshow', refresh);
  const detail = $('[data-detail-id]');
  if (detail && store.inspect().state) {
    const id = detail.dataset.detailId;
    const current = store.read();
    if (store.ensureRoom(current.library, id, {optional:true})) {
      metadataCommit = true;
      try { store.update(state => {
        if (!store.ensureRoom(state.library, id, {optional:true})) return;
        const entry = state.library[id] ||= {}; entry.viewed_at = new Date().toISOString();
        const snapshot = paperSnapshot(id); if (snapshot.title) entry.snapshot = snapshot;
      }); } finally { metadataCommit = false; }
    }
  }
  refresh();
})();
