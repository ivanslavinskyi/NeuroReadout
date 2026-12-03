/* Progressive pagination. Ordinary links and GET forms remain usable without JavaScript. */
(() => {
  'use strict';
  const feed = document.querySelector('#research-feed');
  if (!feed) return;
  const form = document.querySelector('#research-filter-form');
  const grid = document.querySelector('#feed-grid');
  const navigation = document.querySelector('#feed-navigation');
  const loadMore = document.querySelector('#load-more');
  if (!form || !grid || !navigation || !loadMore) return;
  const filterStatus = document.querySelector('#filter-change-status');
  const loadStatus = document.querySelector('#load-more-status');
  const range = document.querySelector('#feed-page-range');
  const nextLink = navigation.querySelector('[data-page-next]');
  const pageSizeForm = document.querySelector('#page-size-form');
  const firstOffset = Number(feed.dataset.offset), batchSize = Number(feed.dataset.limit);
  const initialFilters = JSON.stringify([...new FormData(form).entries()]);
  let busy = false, requestVersion = 0, controller = null, duplicatesSkipped = false, interrupted = false;

  function showFilterState() {
    const dirty = JSON.stringify([...new FormData(form).entries()]) !== initialFilters;
    const message = dirty ? 'Changes are not applied yet. Select Search or Apply filters to update the results.' : 'Select Apply filters to update the results after changing filters or sorting.';
    form.dataset.filtersChanged = String(dirty);
    if (filterStatus && filterStatus.textContent !== message) filterStatus.textContent = message;
  }
  form.addEventListener('input', showFilterState);
  form.addEventListener('change', showFilterState);
  window.addEventListener('pageshow', showFilterState);
  showFilterState();

  pageSizeForm?.addEventListener('submit', () => {
    const value = Number(pageSizeForm.elements.limit.value);
    if (!Number.isInteger(value) || value < 1 || value > 250) return;
    // This is only a display preference. Explicit URL sizes always take precedence.
    try { document.cookie = `neuro-page-size=${value}; Path=/; Max-Age=31536000; SameSite=Lax${location.protocol === 'https:' ? '; Secure' : ''}`; }
    catch { /* The submitted URL still carries the chosen size when cookies are unavailable. */ }
  });

  function pageURL(value) {
    if (!value) return null;
    try {
      const url = new URL(value, location.href);
      if (url.origin !== location.origin || url.pathname !== location.pathname) return null;
      const offset = Number(url.searchParams.get('offset') || 0), limit = Number(url.searchParams.get('limit') || 20);
      if (!Number.isInteger(offset) || offset < 0 || !Number.isInteger(limit) || limit !== batchSize) return null;
      url.hash = ''; return url;
    } catch { return null; }
  }
  function updateControls(next) {
    const url = pageURL(next);
    loadMore.dataset.nextUrl = url ? url.pathname + url.search : '';
    loadMore.hidden = !url; loadMore.disabled = busy;
    loadMore.setAttribute('aria-controls', 'feed-grid');
    if (nextLink) {
      nextLink.hidden = !url;
      if (url) nextLink.href = url.pathname + url.search;
    }
  }
  function resultsChanged() {
    updateControls('');
    const url = new URL(location.href); url.searchParams.delete('offset'); url.searchParams.set('limit', String(batchSize));
    const refresh = document.createElement('a'); refresh.href = url.pathname + url.search; refresh.textContent = 'Refresh results';
    loadStatus.replaceChildren(document.createTextNode('The results changed while you were browsing. Your displayed papers have been kept. '), refresh);
    if (document.activeElement === loadMore || document.activeElement === document.body) refresh.focus({preventScroll:true});
  }
  updateControls(loadMore.dataset.nextUrl);
  loadMore.addEventListener('click', async () => {
    if (busy) return;
    const url = pageURL(loadMore.dataset.nextUrl); if (!url) return;
    const expectedOffset = Number(url.searchParams.get('offset') || 0), version = ++requestVersion;
    const wasFocused = document.activeElement === loadMore;
    let retryFocus = false;
    busy = true; loadMore.disabled = true; loadMore.textContent = 'Loading…';
    loadStatus.textContent = `Loading up to ${batchSize} more papers with the applied filters…`;
    const requestController = new AbortController(); controller = requestController;
    const timer = setTimeout(() => requestController.abort(), 20000);
    try {
      const response = await fetch(url.pathname + url.search, {signal:requestController.signal, headers:{Accept:'text/html'}});
      if (!response.ok) throw new Error('The next page could not be loaded.');
      const html = await response.text();
      if (version !== requestVersion) return;
      const parsed = new DOMParser().parseFromString(html, 'text/html');
      const returnedFeed = parsed.querySelector('#research-feed'), returnedGrid = parsed.querySelector('#feed-grid');
      if (!returnedFeed || !returnedGrid) throw new Error('The server did not return a research page.');
      const offset = Number(returnedFeed.dataset.offset), limit = Number(returnedFeed.dataset.limit), total = Number(returnedFeed.dataset.total);
      if (offset !== expectedOffset || limit !== batchSize || !Number.isInteger(total) || total < 0) { resultsChanged(); return; }
      const incoming = [...returnedGrid.querySelectorAll(':scope > article.article-card')];
      if (!incoming.length || incoming.length > batchSize || incoming.some(card => !/^[1-9]\d{0,9}$/.test(card.dataset.article || ''))) { resultsChanged(); return; }
      const end = offset + incoming.length;
      const returnedNext = parsed.querySelector('#load-more')?.dataset.nextUrl || parsed.querySelector('[data-page-next]')?.getAttribute('href');
      const next = pageURL(returnedNext), nextOffset = next ? Number(next.searchParams.get('offset')) : null;
      if (end > total || (returnedNext && !next) || (next && nextOffset !== offset + batchSize) || (!next && end < total)) { resultsChanged(); return; }
      const known = new Set([...grid.querySelectorAll(':scope > [data-article]')].map(card => card.dataset.article));
      const fragment = document.createDocumentFragment(); let added = 0, firstAdded = null;
      for (const card of incoming) {
        if (known.has(card.dataset.article)) { duplicatesSkipped = true; continue; }
        known.add(card.dataset.article);
        const imported = document.importNode(card, true); fragment.append(imported); firstAdded ||= imported; added++;
      }
      if (!added) { resultsChanged(); return; }
      const scrollPosition = {top:window.scrollY, left:window.scrollX};
      const restoreFocus = wasFocused && (document.activeElement === loadMore || document.activeElement === document.body);
      grid.append(fragment);
      feed.dataset.total = String(total);
      const resultCount = feed.querySelector('.results-toolbar p strong');
      if (resultCount) resultCount.textContent = total.toLocaleString();
      range.textContent = duplicatesSkipped ? `${known.size} papers shown · ${total.toLocaleString()} matching` : `${firstOffset + 1}–${end} of ${total.toLocaleString()}`;
      updateControls(next?.href || '');
      document.dispatchEvent(new CustomEvent('neuro:feed-appended', {detail:{count:added}}));
      loadStatus.textContent = `${added} more paper${added === 1 ? '' : 's'} loaded. ${known.size} shown.${duplicatesSkipped ? ' Duplicate papers were skipped because the catalogue changed.' : ''}${next ? '' : ' End of these results.'}`;
      if (restoreFocus) {
        const target = firstAdded?.querySelector('h2 a') || (!loadMore.hidden ? loadMore : range);
        if (target === range) range.tabIndex = -1;
        target?.focus({preventScroll:true});
      }
      window.scrollTo({...scrollPosition, behavior:'instant'});
    } catch (error) {
      if (version !== requestVersion) return;
      loadStatus.textContent = 'Could not load more papers. The articles already shown are unchanged. Try again or use Next.';
      loadMore.textContent = 'Retry loading more';
      retryFocus = wasFocused && (document.activeElement === loadMore || document.activeElement === document.body);
    } finally {
      clearTimeout(timer);
      if (version === requestVersion) {
        busy = false; controller = null; loadMore.disabled = false;
        if (loadMore.textContent === 'Loading…') loadMore.textContent = 'Load more';
        if (retryFocus) loadMore.focus({preventScroll:true});
      }
    }
  });
  window.addEventListener('pagehide', () => {
    interrupted = busy;
    requestVersion++; controller?.abort(); controller = null; busy = false;
  });
  window.addEventListener('pageshow', () => {
    loadMore.disabled = false;
    if (loadMore.textContent === 'Loading…') loadMore.textContent = 'Load more';
    if (interrupted) {
      loadStatus.textContent = 'Loading was interrupted. Select Load more to continue.';
      interrupted = false;
    }
    updateControls(loadMore.dataset.nextUrl);
  });
})();
