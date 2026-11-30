/* Browser-local searches and comparisons; no accounts or on-demand model calls. */
(() => {
  'use strict';
  const $ = s => document.querySelector(s), notice = window.neuroNotice;
  const searchKey = 'neuro-searches-v1', compareKey = 'neuro-comparison-v1';
  const fields = ['q', 'keyword', 'category_id', 'source', 'study_design', 'study_system', 'method', 'condition'];
  function read(key) { try { const data = JSON.parse(localStorage.getItem(key) || '[]'); return Array.isArray(data) ? data : []; } catch { return []; } }
  function write(key, data) { try { localStorage.setItem(key, JSON.stringify(data)); return true; } catch { notice('Browser storage is unavailable. Changes could not be saved.'); return false; } }
  function query(value) {
    const input = new URLSearchParams(typeof value === 'string' ? value.slice(0, 2000) : ''), output = new URLSearchParams();
    for (const key of fields) {
      const value = input.get(key);
      if (!value || (key === 'category_id' && !/^[1-9]\d{0,9}$/.test(value)) || (key === 'source' && !['PubMed', 'arXiv'].includes(value))) continue;
      output.set(key, value.slice(0, key === 'keyword' ? 100 : 200));
    }
    output.sort(); return output.toString();
  }
  function searches() { return read(searchKey).filter(s => s && typeof s.name === 'string' && typeof s.query === 'string').slice(0, 50).map(s => ({name:s.name.slice(0,100), query:query(s.query)})); }
  function node(tag, text, className) { const e = document.createElement(tag); if (text) e.textContent = text; if (className) e.className = className; return e; }
  function link(text, href) { const e = node('a', text); e.href = href; return e; }
  function renderSearches() {
    const root = $('#saved-searches'); if (!root) return;
    root.replaceChildren(); const rows = searches();
    if (!rows.length) root.append(node('p', 'No saved searches yet. Use “Save this search” on the research feed.'));
    rows.forEach((saved, index) => {
      const card = node('section', null, 'panel saved-search'), suffix = saved.query ? '?' + saved.query : '';
      card.append(node('h2', saved.name));
      const actions = node('div', null, 'detail-actions');
      actions.append(link('Open results', '/' + suffix), link('RSS feed', '/rss.xml' + suffix));
      const copy = node('button', 'Copy RSS link', 'secondary'); copy.type = 'button';
      copy.addEventListener('click', async () => {
        try { await navigator.clipboard.writeText(location.origin + '/rss.xml' + suffix); notice('RSS link copied.'); }
        catch { notice('Copy the RSS feed link using your browser.'); }
      });
      const remove = node('button', 'Remove', 'text-button'); remove.type = 'button';
      remove.addEventListener('click', () => { const current = searches(); current.splice(index, 1); if (write(searchKey, current)) { renderSearches(); notice('Search removed.'); } });
      actions.append(copy, remove); card.append(actions); root.append(card);
    });
  }
  $('#save-search-form')?.addEventListener('submit', event => {
    event.preventDefault(); const name = event.target.elements.name.value.trim();
    if (!name) { notice('Enter a search name.'); return; }
    const rows = searches(), value = query(event.target.dataset.query), index = rows.findIndex(s => s.query === value);
    if (index < 0 && rows.length >= 50) { notice('You have 50 saved searches. Remove one before adding another.'); return; }
    const saved = { name: name.slice(0,100), query: value };
    if (index >= 0) rows[index] = saved; else rows.push(saved);
    if (write(searchKey, rows)) notice(index >= 0 ? 'Saved search updated.' : 'Search saved. Open Saved searches to find it.');
  });
  const validIds = values => [...new Set(values.filter(id => typeof id === 'string' && /^[1-9]\d{0,9}$/.test(id)))].slice(0,4);
  const selection = () => validIds(read(compareKey));
  function syncComparison() {
    const selected = selection();
    $('#compare-count').textContent = selected.length;
    $('#compare-link').href = '/compare/' + (selected.length ? '?ids=' + selected.join(',') : '');
    document.querySelectorAll('.compare-button').forEach(button => {
      const active = selected.includes(button.dataset.id); button.setAttribute('aria-pressed', String(active));
      button.textContent = active ? 'Remove from comparison' : 'Compare';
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
  const topics = $('.topic-navigation');
  if (topics) {
    const mobile = matchMedia('(max-width: 960px)');
    const adapt = () => { topics.open = !mobile.matches; };
    adapt(); mobile.addEventListener('change', adapt);
  }
  document.addEventListener('neuro:cards', syncComparison);
  window.addEventListener('pageshow', syncComparison);
  window.addEventListener('storage', event => { if (event.key === searchKey) renderSearches(); if (event.key === compareKey) syncComparison(); });
  renderSearches(); syncComparison();
})();
