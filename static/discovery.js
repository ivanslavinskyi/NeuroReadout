/* Optional semantic matches are independent of feed totals, RSS and exports. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  const store = window.neuroStore;

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }
  function button(label, className) {
    const control = element('button', className, label);
    control.type = 'button';
    return control;
  }
  function card(paper, prefix) {
    const row = element('article', 'discovery-card');
    row.dataset.article = paper.id;
    // Let Library store the same paper identity as a normal feed card.
    for (const field of ['title', 'path', 'url', 'source', 'source_id', 'doi']) {
      if (paper[field]) row.setAttribute('data-paper-' + field.replace('_', '-'), paper[field]);
    }
    const meta = element('div', 'card-meta');
    meta.append(element('span', 'topic-label topic-' + paper.category_id, paper.category_name),
      element('span', '', paper.source === 'arXiv' ? 'arXiv · Preprint' : paper.source),
      element('span', '', paper.date_label));
    const heading = element('h3'), link = element('a', '', paper.title);
    heading.id = prefix + '-paper-' + paper.id;
    row.setAttribute('aria-labelledby', heading.id);
    link.href = new RegExp('^/articles/' + paper.id + '(?:-[^\\s/?#\\\\]+)?/?$').test(paper.path)
      ? paper.path : '/articles/' + paper.id;
    link.referrerPolicy = 'no-referrer';
    heading.append(link);
    row.append(meta, heading);
    if (paper.source_status && paper.source_status !== 'preprint') {
      row.append(element('p', 'source-alert', 'Source status · ' + paper.source_status));
    }
    if (paper.source_text_notice) row.append(element('p', 'small muted', 'Source · ' + paper.source_text_label));
    if (paper.reason && prefix !== 'search') row.append(element('p', 'discovery-reason', paper.reason));
    const actions = element('div', 'discovery-actions');
    if (paper.summary) {
      const description = element('details');
      description.append(element('summary', '', 'Summary'));
      if (paper.summary_source_notice) description.append(element('p', 'small muted', paper.summary_source_notice));
      description.append(element('p', '', paper.summary));
      actions.append(description);
    }
    for (const [label, cls] of [['Save', 'save-button'], ['Compare', 'compare-button']]) {
      const control = button(label, 'text-button ' + cls);
      control.dataset.id = paper.id;
      control.setAttribute('aria-pressed', 'false');
      actions.append(control);
    }
    row.append(actions);
    return row;
  }

  function show(list, papers, mode) {
    list.replaceChildren(...papers.map(paper => card(paper, mode)));
    list.hidden = !papers.length;
    document.dispatchEvent(new Event('neuro:discovery-cards'));
  }

  // Each panel owns one request. A later edit or navigation invalidates its result.
  function client(list, status, submit) {
    let pending = null;
    function cancel() {
      pending?.abort();
      pending = null;
      list.removeAttribute('aria-busy');
      if (submit) submit.disabled = false;
    }
    function clear() {
      cancel();
      list.replaceChildren(); list.hidden = true;
      if (status) status.textContent = '';
    }
    window.addEventListener('pagehide', () => { if (pending) clear(); });
    async function request(payload, render) {
      clear();
      const controller = new AbortController();
      pending = controller;
      list.setAttribute('aria-busy', 'true');
      if (status) status.textContent = 'Finding papers…';
      if (submit) submit.disabled = true;
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const response = await fetch('/api/discovery', {
          method:'POST', mode:'same-origin', credentials:'omit', referrerPolicy:'no-referrer',
          headers:{'Content-Type':'application/json', Accept:'application/json'},
          body:JSON.stringify(payload), signal:controller.signal, redirect:'error', cache:'no-store'
        });
        const data = await response.json();
        if (pending !== controller) return;
        if (!response.ok && data.message && status) { status.textContent = data.message; return; }
        if (!response.ok || data.mode !== payload.mode || !Array.isArray(data.papers)) throw new Error();
        if (payload.mode === 'search' && data.exact_url?.startsWith('/?')) {
          location.assign(data.exact_url); return;
        }
        render(data.papers.filter(paper => paper.in_collection && Number.isSafeInteger(paper.id) && paper.id > 0));
      } catch {
        if (pending === controller && status) status.textContent = 'Could not load matches. Please try again shortly.';
      } finally {
        clearTimeout(timeout);
        if (pending === controller) cancel();
      }
    }
    return {request, clear};
  }

  function search(panel) {
    const form = $('#semantic-form'), input = $('#semantic-query'), submit = $('#semantic-submit');
    const list = $('#semantic-results'), status = panel.querySelector('.discovery-status');
    const filters = $('#research-filter-form'), adjust = $('#semantic-filters');
    const api = client(list, status, submit);
    function applied() {
      const result = {};
      for (const field of ['source', 'category_id', 'keyword', 'study_design', 'study_system', 'method', 'condition']) {
        const value = filters.elements[field].value;
        if (value) result[field] = field === 'category_id' ? Number(value) : value;
      }
      return result;
    }
    let lastFilters = '';
    function updateFilters() {
      const values = applied(), signature = JSON.stringify(values);
      if (signature !== lastFilters) api.clear();
      lastFilters = signature;
      const count = Object.keys(values).length;
      adjust.textContent = count ? 'Filters (' + count + ')' : 'Filters';
    }
    adjust.addEventListener('click', () => {
      $('#research-explorer').open = true;
      $('#semantic-apply').hidden = false;
      filters.querySelector('.facet-filters').open = true;
      filters.elements.source.focus();
    });
    $('#semantic-apply').addEventListener('click', () => {
      $('#research-explorer').open = false;
      $('#semantic-apply').hidden = true;
      run(input.value);
    });
    filters.addEventListener('input', updateFilters);
    filters.addEventListener('change', updateFilters);
    window.addEventListener('pageshow', updateFilters);
    input.addEventListener('input', api.clear);
    form.addEventListener('submit', event => {
      event.preventDefault();
      const q = input.value.trim();
      if (!q) { input.focus(); status.textContent = 'Enter a research question or topic.'; return; }
      api.request({mode:'search', q, filters:applied()}, papers => {
        const close = button('Clear results', 'text-button');
        close.addEventListener('click', () => { api.clear(); input.focus(); });
        status.replaceChildren(document.createTextNode(papers.length
          ? papers.length + ' suggested paper' + (papers.length === 1 ? '' : 's') + ' · Ranked by relevance'
          : 'No close matches. Try another wording or check your filters.'), close);
        show(list, papers, 'search');
      });
    });
    function run(value) {
      input.value = value;
      input.focus({preventScroll:true});
      panel.scrollIntoView({block:'start'});
      if (value.trim()) form.requestSubmit();
    }
    $('#semantic-example').addEventListener('click', event => run(event.currentTarget.dataset.query));
    const retry = $('#try-semantic');
    if (retry) {
      retry.hidden = false;
      retry.addEventListener('click', () => run(input.defaultValue));
    }
    panel.hidden = false;
    updateFilters();
  }

  function related(panel) {
    const id = Number(panel.dataset.paper);
    const api = client($('#related-results'));
    api.request({mode:'related', ids:[id]}, papers => {
      if (!papers.length) return;
      show($('#related-results'), papers, 'related');
      const compare = $('#compare-related');
      const ids = [id, ...papers.map(paper => paper.id)].join(',');
      compare.href = '/compare/?ids=' + ids;
      compare.textContent = 'Compare all ' + (papers.length + 1) + ' papers';
      panel.hidden = false;
      compare.hidden = false;
    });
  }

  function library(panel) {
    const list = $('#library-discovery-results'), status = panel.querySelector('.discovery-status');
    const choices = $('#discovery-list'), filter = $('#discovery-filter'), submit = $('#library-discover-submit');
    const api = client(list, status, submit);
    const selected = new Set();
    let signature = '';
    function selection() {
      for (const control of choices.querySelectorAll('input')) {
        control.disabled = !control.checked && selected.size === 3;
      }
      $('#discovery-selected').textContent = selected.size + ' of 3 selected';
      submit.disabled = !selected.size || list.hasAttribute('aria-busy');
    }
    function filterChoices() {
      const value = filter.value.trim().toLowerCase();
      let matched = false;
      for (const label of choices.children) {
        const visible = label.textContent.toLowerCase().includes(value);
        matched ||= visible;
        label.hidden = !visible && !label.firstElementChild.checked;
      }
      $('#discovery-no-match').hidden = matched;
    }
    function refresh() {
      const state = store.inspect().state;
      const history = $('#library-history').getAttribute('aria-current') === 'true';
      const ids = state && !history ? store.selectIds(state, {
        collection:$('#library-collection').value, filter:$('#library-filter').value
      }) : [];
      panel.hidden = !ids.length;
      if (panel.hidden) {
        api.clear(); selected.clear(); choices.replaceChildren(); signature = ''; panel.open = false;
        return;
      }
      if (!panel.open) return;
      // Saving a suggestion should immediately remove it from recommendations.
      for (const row of [...list.children]) {
        const entry = state.library[row.dataset.article];
        if (!entry?.saved && !entry?.read) continue;
        if (row.contains(document.activeElement)) submit.focus({preventScroll:true});
        row.remove();
        if (!list.children.length) { list.hidden = true; status.textContent = 'No more suggestions for this selection.'; }
      }
      const next = JSON.stringify(ids.map(id => [id, state.library[id].snapshot?.title]));
      if (next === signature) return;
      signature = next;
      for (const id of selected) if (!ids.includes(id)) { api.clear(); selected.delete(id); }
      const fragment = document.createDocumentFragment();
      for (const id of ids) {
        const label = element('label'), check = element('input');
        check.type = 'checkbox'; check.value = id; check.checked = selected.has(id);
        label.append(check, document.createTextNode(state.library[id].snapshot?.title || 'Paper #' + id));
        fragment.append(label);
      }
      choices.replaceChildren(fragment);
      $('#discovery-filter-wrap').hidden = ids.length <= 6;
      if (ids.length <= 6) filter.value = '';
      filterChoices(); selection();
    }
    choices.addEventListener('change', event => {
      api.clear();
      const check = event.target;
      if (check.checked) selected.add(check.value); else selected.delete(check.value);
      filterChoices(); selection();
    });
    filter.addEventListener('input', filterChoices);
    submit.addEventListener('click', () => {
      api.request({mode:'library', ids:[...selected].map(Number)}, papers => {
        const state = store.inspect().state;
        if (!state) { refresh(); return; }
        const fresh = papers.filter(({id}) => !state.library[id]?.saved && !state.library[id]?.read).slice(0, 6);
        status.textContent = fresh.length
          ? 'Suggested for you · Excludes saved and read papers'
          : 'No new matches. Try another saved paper.';
        show(list, fresh, 'library');
      });
    });
    panel.addEventListener('toggle', () => {
      if (!panel.open) { selected.clear(); signature = ''; filter.value = ''; api.clear(); }
      else refresh();
    });
    document.addEventListener('neuro:library-view', refresh);
    window.addEventListener('pageshow', refresh);
    refresh();
  }

  if ($('#semantic-search')) search($('#semantic-search'));
  if ($('#related-research')) related($('#related-research'));
  if ($('#library-discovery')) library($('#library-discovery'));
})();
