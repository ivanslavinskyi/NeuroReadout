/* Browser-local searches and comparisons; no accounts or on-demand model calls. */
(() => {
  'use strict';
  const $ = s => document.querySelector(s), notice = window.neuroNotice;
  const searchKey = 'neuro-searches-v1', compareKey = 'neuro-comparison-v1';
  const store = window.neuroStore;
  const fields = ['q', 'qv', 'keyword', 'category_id', 'source', 'study_design', 'study_system', 'method', 'condition', 'order', 'sort_by'];
  function read(key) { try { const data = JSON.parse(localStorage.getItem(key) || '[]'); return Array.isArray(data) ? data : []; } catch { return []; } }
  function write(key, data) { if (key === searchKey) return store.update(state => { state.searches = data; }); try { localStorage.setItem(key, JSON.stringify(data)); return true; } catch { notice('Browser storage is unavailable. Changes could not be saved.'); return false; } }
  function query(value) {
    const input = new URLSearchParams(typeof value === 'string' ? value.slice(0, 2000) : ''), output = new URLSearchParams();
    for (const key of fields) {
      const value = input.get(key);
      if (key === 'qv' && !['1','2'].includes(value)) continue;
      if (key === 'order' && !['asc','desc'].includes(value)) continue;
      if (key === 'sort_by' && !['id','date','relevance'].includes(value)) continue;
      if (!value || (key === 'category_id' && !/^[1-9]\d{0,9}$/.test(value)) || (key === 'source' && !['PubMed', 'arXiv'].includes(value))) continue;
      output.set(key, value.slice(0, key === 'keyword' ? 100 : 200));
    }
    output.sort(); return output.toString();
  }
  function searches() { try { return store.read().searches.map(s => ({name:s.name, query:query(s.query)})); } catch { return []; } }
  function node(tag, text, className) { const e = document.createElement(tag); if (text) e.textContent = text; if (className) e.className = className; return e; }
  function link(text, href) { const e = node('a', text); e.href = href; return e; }
  function renderSearches() {
    const root = $('#saved-searches'); if (!root) return;
    root.replaceChildren(); const rows = searches();
    if (!rows.length) {
      const empty = node('div', null, 'empty-state'); empty.append(node('h2', 'No saved searches'), node('p', 'Run a search, then select “Save search”.'));
      const explore = link('Search papers', '/'); explore.className = 'button'; empty.append(explore); root.append(empty);
    }
    rows.forEach((saved, index) => {
      const card = node('section', null, 'panel saved-search'), suffix = saved.query ? '?' + saved.query : '';
      card.append(node('h2', saved.name));
      const params = new URLSearchParams(saved.query), rssParams = new URLSearchParams(params);
      rssParams.delete('sort_by'); rssParams.delete('order');
      const rssSuffix = rssParams.size ? '?' + rssParams : '';
      const editor = $('#search-editor').content.firstElementChild.cloneNode(true), form = editor.querySelector('form');
      form.elements.name.value = saved.name;
      for (const field of fields) if (form.elements[field]) form.elements[field].value = params.get(field) || (field === 'order' ? 'desc' : field === 'sort_by' ? 'date' : field === 'qv' ? '1' : '');
      const description = [];
      for (const [field, value] of params) {
        const input = form.elements[field];
        description.push(`${input?.closest('label')?.firstChild.textContent.trim() || field}: ${input?.selectedOptions?.[0]?.textContent || value}`);
      }
      card.append(node('p', description.join(' · ') || 'All research · Publication date, newest first', 'small muted'));
      form.addEventListener('submit', event => {
        event.preventDefault(); const rows = searches();
        // Do not overwrite another tab's edit or a shifted list position.
        if (!rows[index] || rows[index].name !== saved.name || rows[index].query !== saved.query) { notice('This search changed. Reload it before saving.'); return; }
        const values = new FormData(form), name = values.get('name').trim();
        if (!name) return;
        rows[index] = {name, query:query(new URLSearchParams(values).toString())};
        if (write(searchKey, rows)) { renderSearches(); notice('Saved search updated.'); }
      });
      const actions = node('div', null, 'detail-actions');
      actions.append(link('Open results', '/' + suffix), link('RSS feed', '/rss.xml' + rssSuffix));
      const copy = node('button', 'Copy RSS link', 'secondary'); copy.type = 'button';
      copy.addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(location.origin + '/rss.xml' + rssSuffix); notice('RSS link copied.'); }
        catch { notice('Copy the RSS feed link using your browser.'); }
      });
      const remove = node('button', 'Remove', 'text-button'); remove.type = 'button';
      remove.addEventListener('click', () => {
        const current = searches();
        if (!current[index] || current[index].name !== saved.name || current[index].query !== saved.query) { renderSearches(); notice('This search changed. Review it before removing.'); return; }
        current.splice(index, 1); if (write(searchKey, current)) { renderSearches(); notice('Search removed.'); }
      });
      const duplicate = node('button', 'Duplicate', 'secondary'); duplicate.type = 'button';
      duplicate.addEventListener('click', () => {
        const rows = searches(); if (rows.length >= 50) { notice('You can keep up to 50 searches.'); return; }
        rows.push({name:saved.name.slice(0,93) + ' (copy)', query:saved.query});
        if (write(searchKey, rows)) renderSearches();
      });
      actions.append(copy, duplicate, remove); card.append(actions, editor); root.append(card);
    });
  }
  $('#save-search-form')?.addEventListener('submit', event => {
    event.preventDefault(); const name = event.target.elements.name.value.trim();
    if (!name) { notice('Enter a search name.'); return; }
    const rows = searches(), value = query(event.target.dataset.query), index = rows.findIndex(s => s.query === value);
    if (index < 0 && rows.length >= 50) { notice('You have 50 saved searches. Remove one before adding another.'); return; }
    const saved = { name: name.slice(0,100), query: value };
    if (index >= 0) rows[index] = saved; else rows.push(saved);
    if (write(searchKey, rows)) { event.target.closest('dialog')?.close(); notice(index >= 0 ? 'Saved search updated.' : 'Search saved. Open Saved searches to find it.'); }
  });
  const validIds = values => [...new Set(values.filter(id => typeof id === 'string' && /^[1-9]\d{0,9}$/.test(id)))].slice(0,4);
  const selection = () => validIds(read(compareKey));
  function syncComparison() {
    const selected = selection();
    $('#compare-count').textContent = selected.length;
    $('#compare-link').href = '/compare/' + (selected.length ? '?ids=' + selected.join(',') : '');
    document.querySelectorAll('.compare-button').forEach(button => {
      const active = selected.includes(button.dataset.id); button.setAttribute('aria-pressed', String(active));
      button.textContent = button.dataset.unavailable ? `Remove unavailable paper #${button.dataset.id}` : active ? 'Remove from comparison' : 'Compare';
    });
  }
  document.addEventListener('click', event => {
    const button = event.target.closest('.compare-button'); if (!button) return;
    const id = button.dataset.id, ids = selection(), index = ids.indexOf(id);
    if (index >= 0) ids.splice(index, 1);
    else { if (ids.length === 4) { notice('Compare up to four papers. Remove one to choose another.'); return; } ids.push(id); }
    if (!write(compareKey, ids)) return;
    if ($('#clear-comparison')) location.assign('/compare/' + (ids.length ? '?ids=' + ids.join(',') : ''));
    else { syncComparison(); notice(index >= 0 ? 'Paper removed from comparison.' : `${ids.length} paper(s) selected. Open Compare to view them.`); }
  });
  $('#clear-comparison')?.addEventListener('click', () => { if (write(compareKey, [])) location.assign('/compare/'); });
  if ($('#clear-comparison')) {
    const ids = new URLSearchParams(location.search).get('ids');
    if (ids !== null) write(compareKey, validIds(ids.split(',')));
    else if (selection().length) location.replace('/compare/?ids=' + selection().join(','));
  }
  const feed = $('#research-feed'), viewKey = 'neuro-feed-view-v1', expandedSummaries = new Set();
  function savedView() { try { return localStorage.getItem(viewKey) === 'compact' ? 'compact' : 'cards'; } catch { return 'cards'; } }
  function applyView(view) {
    if (!feed) return;
    feed.dataset.view = view;
    feed.querySelector('.view-switch').hidden = false;
    feed.querySelectorAll('[data-feed-view]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.feedView === view)));
    feed.querySelectorAll('.summary-toggle').forEach(button => {
      const id = button.getAttribute('aria-controls'), expanded = expandedSummaries.has(id);
      const summary = document.getElementById(id);
      summary.hidden = view === 'compact' && !expanded;
      button.hidden = view !== 'compact';
      button.setAttribute('aria-expanded', String(expanded)); button.textContent = expanded ? 'Hide summary' : 'Show summary';
    });
  }
  feed?.addEventListener('click', event => {
    const viewButton = event.target.closest('[data-feed-view]');
    if (viewButton) {
      const view = viewButton.dataset.feedView; applyView(view);
      try { localStorage.setItem(viewKey, view); } catch { notice('The display preference could not be saved in this browser.'); }
    }
    const summaryButton = event.target.closest('.summary-toggle');
    if (summaryButton) {
      const id = summaryButton.getAttribute('aria-controls');
      if (expandedSummaries.has(id)) expandedSummaries.delete(id); else expandedSummaries.add(id);
      applyView(feed.dataset.view);
    }
  });
  window.addEventListener('pageshow', () => applyView(savedView()));
  document.addEventListener('neuro:feed-appended', () => applyView(feed?.dataset.view || savedView()));
  window.addEventListener('storage', event => { if (event.key === viewKey || event.key === null) applyView(savedView()); });
  applyView(savedView());
  const topics = $('.topic-navigation');
  if (topics) {
    const mobile = matchMedia('(max-width: 960px)');
    const adapt = () => { topics.open = true; };
    adapt(); mobile.addEventListener('change', adapt);
  }
  document.addEventListener('neuro:cards', syncComparison);
  window.addEventListener('pageshow', syncComparison);
  window.addEventListener('storage', event => { if (event.key === store.key || event.key === null) renderSearches(); if (event.key === compareKey) syncComparison(); });
  renderSearches(); syncComparison();
})();
