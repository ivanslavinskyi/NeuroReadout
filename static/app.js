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
  const key = 'neuro-library-v2';
  function load() {
    try { const value = JSON.parse(localStorage.getItem(key) || '{}'); return value && typeof value === 'object' && !Array.isArray(value) ? value : {}; }
    catch { return {}; }
  }
  function makeRoom(state, id) {
    if (state[id] || Object.keys(state).length < 1000) return true;
    const disposable = Object.keys(state).find(key => !state[key]?.saved);
    if (disposable) { delete state[disposable]; return true; }
    notice('Your reading list contains 1,000 saved papers. Remove one to save another.'); return false;
  }
  function persist(value) {
    try { localStorage.setItem(key, JSON.stringify(value)); return true; }
    catch { notice('Browser storage is unavailable. Your changes could not be saved.'); return false; }
  }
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
    if (!state[id].saved && !state[id].read) delete state[id];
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
  window.addEventListener('storage', event => { if (event.key === key) { sync(); if ($('#library-grid')) renderLibrary(); } });
  const detail = $('[data-detail-id]');
  if (detail) {
    const state = load(), id = detail.dataset.detailId;
    if (makeRoom(state, id)) { state[id] = { ...state[id], read: true }; persist(state); }
  }
  function element(tag, text, className) {
    const node = document.createElement(tag); if (text) node.textContent = text; if (className) node.className = className; return node;
  }
  let libraryGeneration = 0;
  async function renderLibrary() {
    const grid = $('#library-grid'), status = $('#library-status'), generation = ++libraryGeneration;
    const state = load(), filter = $('#library-filter').value;
    const ids = Object.keys(state).filter(id => /^\d+$/.test(id) && state[id]?.saved && (filter === 'all' || !!state[id].read === (filter === 'read'))).reverse();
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
        if (article) { const compare = element('button', 'Compare', 'compare-button text-button'); compare.dataset.id = String(article.id); compare.type = 'button'; actions.append(compare); }
        card.append(actions); grid.append(card);
      });
      sync();
    }
    if (ids.length) status.textContent = `${ids.length} saved paper${ids.length === 1 ? '' : 's'}${unavailable ? ` · ${unavailable} unavailable` : ''}. Stored only on this browser.`;
  }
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
  sync(); if ($('#library-grid')) renderLibrary();
})();
