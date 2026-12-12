/* Admin UI: safe DOM construction, cookie sessions, explicit errors and optional edits. */
(() => {
  'use strict';
  const $ = s => document.querySelector(s);
  let csrf = '', offset = 0, total = 0, topics = [], current = null, topicId = null, topicRevision = null;
  let articleBaseline = '', topicBaseline = '', editorBusy = false, listVersion = 0, workerRunning = false, statusLoading = false;
  let automationDirty = false;
  const fingerprint = form => JSON.stringify(Array.from(new FormData(form).entries()));
  const articleDirty = () => current && fingerprint($('#article-form')) !== articleBaseline;
  const topicDirty = () => fingerprint($('#topic-form')) !== topicBaseline;
  function error(message, target = '#admin-error') {
    let node = $(target);
    if (node.closest('dialog') && !node.closest('dialog').open) node = $('#admin-error');
    node.textContent = message || ''; node.hidden = !message;
    if (message) {
      const feedback = node.closest('dialog')?.querySelector('.dialog-feedback');
      if (feedback) feedback.hidden = true;
      node.tabIndex = -1; node.scrollIntoView({ block: 'center' }); node.focus({ preventScroll: true });
    }
  }
  function syncActions() {
    if (!current) return;
    document.querySelectorAll('#article-dialog button').forEach(button => { button.disabled = editorBusy; });
    if (!editorBusy) {
      $('[data-action="rollback"]').disabled = !current.previous_content;
      $('[data-action="automatic"]').disabled = !current.manual_edit;
      $('[data-action="automatic_metadata"]').disabled = !current.manual_metadata;
    }
    $('#article-form').inert = editorBusy;
  }
  function element(tag, text, className) { const node = document.createElement(tag); if (text) node.textContent = text; if (className) node.className = className; return node; }
  async function api(path, method = 'GET', body) {
    const response = await fetch('/api/admin/' + path, { method, credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, 'X-Requested-With': 'NeuroReadout' }, body: body === undefined ? undefined : JSON.stringify(body) });
    let data;
    try { data = await response.json(); } catch { throw new Error('The server returned an unreadable response. Please try again.'); }
    if (!response.ok) {
      if (response.status === 401 && path !== 'login') signedOut();
      const detail = Array.isArray(data.detail) ? data.detail.map(e => `${e.loc.slice(1).join('.')}: ${e.msg}`).join('; ') : data.detail;
      const failure = new Error(detail || 'Request failed. Please try again.'); failure.status = response.status; throw failure;
    }
    return data;
  }
  window.neuroAdmin = {
    api,
    get signedIn() { return Boolean(csrf); },
    async upload(path, file) {
      const response = await fetch('/api/admin/' + path, {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': file.type, 'X-CSRF-Token': csrf, 'X-Requested-With': 'NeuroReadout'}, body: file});
      let data; try { data = await response.json(); } catch { throw new Error('Upload failed. Please try again.'); }
      if (!response.ok) {
        if (response.status === 401) signedOut();
        const failure = new Error(data.detail || 'Image upload failed'); failure.status = response.status; throw failure;
      }
      return data;
    }
  };
  async function guarded(button, task, target = '#admin-error') {
    if (button) button.disabled = true; error('', target);
    const editing = target === '#article-error';
    if (editing) { editorBusy = true; syncActions(); }
    try { await task(); } catch (e) { error(e.message, target); }
    finally {
      if (button && button.id !== 'start-update') button.disabled = false;
      if (editing) { editorBusy = false; syncActions(); }
      $('#run-ai').disabled = workerRunning; $('#run-all').disabled = workerRunning;
    }
  }
  function signedOut() { csrf = ''; listVersion++; updateVersion++; $('#login-form').hidden = false; $('#login-intro').hidden = false; $('#admin-app').hidden = true; $('#logout').hidden = true; document.querySelectorAll('dialog[open]').forEach(d => d.close()); window.dispatchEvent(new CustomEvent('neuro:admin-session', {detail:{signedIn:false}})); }
  async function signedIn(data) {
    csrf = data.csrf_token; $('#login-form').hidden = true; $('#login-intro').hidden = true; $('#admin-app').hidden = false; $('#logout').hidden = false;
    window.dispatchEvent(new CustomEvent('neuro:admin-session', {detail:{signedIn:true}}));
    const parameters = new URLSearchParams(location.search);
    for (const [key, value] of parameters) {
      const field = $('#admin-search').elements[key];
      if (key === 'category_id' && /^[1-9]\d{0,9}$/.test(value)) field.add(new Option('Topic #' + value, value));
      if (field) field.value = value;
    }
    if ($('#admin-search').elements.pending_group.value) $('#admin-search').elements.status.value = 'pending';
    syncPendingFilter();
    await Promise.all([loadArticles(), refreshTopics()]);
    const initialTab = location.hash.slice(1);
    if (['topics', 'pages', 'status', 'updates', 'analytics'].includes(initialTab)) await showTab(initialTab);
    const articleId = parameters.get('article');
    if (/^[1-9]\d{0,9}$/.test(articleId || '')) await openArticle(articleId);
  }
  $('#login-form').addEventListener('submit', event => { event.preventDefault(); guarded(event.submitter, async () => {
    const form = new FormData(event.target); const data = await api('login', 'POST', Object.fromEntries(form)); event.target.reset(); await signedIn(data);
  }); });
  $('#logout').addEventListener('click', event => {
    if (window.neuroPages && !window.neuroPages.canLeave()) return;
    guarded(event.target, async () => { await api('logout', 'POST', {}); signedOut(); });
  });
  async function showTab(tab) {
    if (tab !== 'pages' && !$('#tab-pages').hidden && window.neuroPages && !window.neuroPages.canLeave()) { history.replaceState(null, '', location.pathname + location.search + '#pages'); return; }
    for (const name of ['articles', 'topics', 'pages', 'status', 'updates', 'analytics']) { $('#tab-' + name).hidden = name !== tab; $(`[data-tab="${name}"]`).setAttribute('aria-pressed', String(name === tab)); }
    history.replaceState(null, '', location.pathname + location.search + '#' + tab);
    window.dispatchEvent(new CustomEvent('neuro:admin-tab', {detail:{tab}}));
    if (tab === 'topics') await loadTopics();
    if (tab === 'status') await loadStatus();
    if (tab === 'updates') await loadUpdates();
  }
  document.querySelectorAll('[data-tab]').forEach(button => button.addEventListener('click', () => guarded(button, () => showTab(button.dataset.tab))));
  window.addEventListener('hashchange', () => {
    const tab = location.hash.slice(1);
    if (csrf && ['articles','topics','pages','status','updates','analytics'].includes(tab)) guarded(null, () => showTab(tab));
  });
  async function loadArticles() {
    const version = ++listVersion;
    const params = new URLSearchParams(new FormData($('#admin-search'))); params.set('offset', offset);
    for (const [key, value] of [...params]) if (!value) params.delete(key);
    $('#admin-prev').disabled = true; $('#admin-next').disabled = true;
    const data = await api('articles?' + params); if (version !== listVersion) return; total = data.total;
    if (offset >= total && offset > 0) { offset = Math.max(0, Math.floor((total - 1) / 20) * 20); return loadArticles(); }
    $('#admin-results').textContent = `${total} articles · Showing ${total ? offset + 1 : 0}–${Math.min(offset + 20, total)}`;
    $('#admin-prev').disabled = offset === 0; $('#admin-next').disabled = offset + 20 >= total;
    const root = $('#admin-articles'); root.replaceChildren();
    if (!data.results.length) root.append(element('p', 'No articles match these filters.', 'muted'));
    const table = element('table', null, 'admin-table'), header = element('thead'), headings = element('tr'), body = element('tbody');
    for (const title of ['Research article', 'Topic', 'Status', 'Published', 'Actions']) { const cell = element('th', title); cell.scope = 'col'; headings.append(cell); }
    header.append(headings); table.append(header, body); if (data.results.length) root.append(table);
    for (const article of data.results) {
      const row = element('tr', null, 'admin-row'), info = element('td');
      const generationState = article.generation_link ? (article.generation_link.covered ? 'covered' : 'linked') : article.ai_status;
      info.append(element('h3', article.title), element('p', `#${article.id} · ${article.source} · Generation: ${generationState} · ${article.topic_status || 'Not assessed'}${article.topic_override ? ' · Manual topics' : ''}${article.is_hidden ? ' · Hidden' : ''}${article.manual_edit ? ' · Manual content' : ''}${article.last_error ? ' · ' + article.last_error : ''}`));
      if (article.generation_link) {
        const peer = article.generation_link, notice = element('p', null, 'small');
        const link = element('a', `${peer.source} #${peer.id}`); link.href = '/admin?article=' + peer.id;
        notice.append(document.createTextNode(peer.covered ? 'Already processed as ' : 'Waiting for preferred version '), link);
        info.append(notice);
      }
      info.append(element('p', article.in_collection ? 'Public collection' : article.collection_notice, 'small muted'));
      const button = element('button', 'Edit', 'secondary'); button.addEventListener('click', () => guarded(button, () => openArticle(article.id)));
      const topic = element('td'), state = element('td'), published = element('td', article.date_label), actions = element('td');
      topic.append(element('span', article.category_name || 'Unassigned', 'topic-label topic-' + article.category_id));
      state.append(element('span', article.is_hidden ? 'hidden' : generationState, 'state-label state-' + (article.is_hidden ? 'hidden' : generationState)));
      actions.append(button); row.append(info, topic, state, published, actions); body.append(row);
    }
  }
  function syncPendingFilter() {
    const form = $('#admin-search');
    $('#clear-pending-group').hidden = !form.elements.pending_group.value;
  }
  function saveArticleFilters() {
    const params = new URLSearchParams(location.search);
    for (const [key, value] of new FormData($('#admin-search'))) {
      if (value) params.set(key, value); else params.delete(key);
    }
    params.delete('offset');
    const query = params.toString();
    history.replaceState(null, '', location.pathname + (query ? '?' + query : '') + location.hash);
  }
  function applyArticleFilters(button) {
    offset = 0; syncPendingFilter(); saveArticleFilters(); guarded(button, loadArticles);
  }
  $('#admin-search').addEventListener('submit', event => { event.preventDefault(); applyArticleFilters(event.submitter); });
  $('#admin-search').elements.pending_group.addEventListener('change', () => {
    if ($('#admin-search').elements.pending_group.value) $('#admin-search').elements.status.value = 'pending';
    applyArticleFilters(null);
  });
  $('#admin-search').elements.status.addEventListener('change', () => {
    if ($('#admin-search').elements.status.value !== 'pending') $('#admin-search').elements.pending_group.value = '';
    syncPendingFilter();
  });
  $('#clear-pending-group').addEventListener('click', event => {
    $('#admin-search').elements.pending_group.value = ''; applyArticleFilters(event.currentTarget);
  });
  $('#admin-prev').addEventListener('click', () => { offset = Math.max(0, offset - 20); guarded(null, loadArticles); });
  $('#admin-next').addEventListener('click', () => { offset += 20; guarded(null, loadArticles); });
  function fillArticle(article) {
    current = article; const form = $('#article-form');
    for (const key of ['title', 'summary', 'seo_title', 'seo_description', 'study_type', 'limitations', 'research_question', 'population', 'sample_size', 'comparator', 'key_result', 'primary_outcome', 'follow_up']) form.elements[key].value = article.content[key] || '';
    form.elements.study_design.value = article.content.study_design || '';
    for (const key of ['study_systems','methods','conditions']) form.querySelectorAll(`[name=${key}]`).forEach(input => { input.checked = (article.content[key] || []).includes(input.value); });
    form.elements.keywords.value = article.content.keywords.join('\n');
    for (const key of ['original_title', 'authors', 'journal', 'doi', 'publication_date', 'date_precision', 'abstract']) form.elements[key].value = article[key] || '';
    $('#article-source-basis').textContent = 'Input: ' + article.source_text_label + (article.source_text_notice ? '. ' + article.source_text_notice : '');
    $('#article-dates').textContent = 'Card: ' + article.date_label + '. ' + article.date_details.map(d => `${d.label}: ${d.value}${d.note ? ' (' + d.note + ')' : ''}`).join(' · ');
    const select = $('#primary-topic'); select.replaceChildren(); const none = element('option', 'No primary topic'); none.value = ''; select.append(none);
    const group = $('#article-topics'); group.replaceChildren(element('legend', 'Matching topics'));
    for (const topic of topics) {
      const option = element('option', topic.display_name); option.value = topic.name; select.append(option);
      const label = element('label', null, 'check-label'), input = element('input'); input.type='checkbox'; input.name='topic_ids'; input.value=topic.name; input.checked=(article.topic_ids || []).includes(topic.name);
      label.append(input, document.createTextNode(topic.display_name)); group.append(label);
    }
    select.value = article.primary_topic || '';
    form.elements.topic_mode.value = article.topic_override ? 'manual' : 'automatic';
    form.elements.topic_status.value = article.topic_status || '';
    form.elements.topic_reason.value = article.topic_reason || '';
    $('#topic-assessment-info').textContent = `Rules: ${article.topic_policy_version || 'Not assessed'}${article.topic_pending && !article.topic_override ? ' · Awaiting assessment before publication' : ''}`;
    $('#article-discovery').textContent = article.discovery_queries.map(q => `${q.source}: ${q.query}`).join('\n') || 'Discovery queries were not recorded for this older material.';
    const peer = article.generation_link;
    const generationState = peer ? `${peer.covered ? 'Already processed as' : 'Waiting for preferred version'} ${peer.source} #${peer.id}` : article.ai_status;
    $('#article-state').textContent = `${generationState} · ${article.manual_edit ? 'Manual content protected' : 'Automatic content'} · ${article.manual_metadata ? 'Manual metadata protected' : 'Source metadata'}${article.last_error ? ' · ' + article.last_error : ''}`;
    $('#article-preview').href = article.path;
    $('#article-source').hidden = !article.url; $('#article-source').href = article.url || '#';
    $('#article-state').textContent += ' · ' + article.attempts + '/3 content attempts · ' + (article.ai_model || 'Legacy summary');
    if (article.needs_source_refresh) $('#article-state').textContent += ' · Source will refresh before regeneration';
    $('#article-state').textContent += ' · Content v' + article.content_version;
    if (article.prompt_version) $('#article-state').textContent += ' · Prompt ' + article.prompt_version;
    articleBaseline = fingerprint(form);
    syncActions();
    $('[data-action="hide"]').hidden = article.is_hidden;
    $('[data-action="restore"]').hidden = !article.is_hidden;
    $('[data-action="retry"]').hidden = article.manual_edit;
  }
  async function openArticle(id) { if (!topics.length) await refreshTopics(); error('', '#article-error'); fillArticle(await api('articles/' + id)); document.dispatchEvent(new Event('neuro:editor-open')); $('#article-dialog').showModal(); }
  $('#article-form').addEventListener('submit', event => { event.preventDefault(); guarded(event.submitter, async () => {
    const values = Object.fromEntries(new FormData(event.target));
    const baseline = Object.fromEntries(JSON.parse(articleBaseline));
    const content = Object.fromEntries(['title', 'summary', 'seo_title', 'seo_description'].map(key => [key, values[key].trim()]));
    content.keywords = values.keywords.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    for (const key of ['research_question', 'population', 'sample_size', 'comparator', 'key_result', 'primary_outcome', 'follow_up']) content[key] = values[key].trim() || null;
    content.study_type = values.study_type.trim() || null; content.limitations = values.limitations.trim() || null;
    content.study_design = values.study_design || null;
    for (const key of ['study_systems','methods','conditions']) content[key] = new FormData(event.target).getAll(key);
    for (const key of ['topic_status','primary_topic','topic_reason']) content[key] = current.content[key] || null;
    content.topic_ids = current.content.topic_ids || [];
    const equal = (a,b) => JSON.stringify(Array.isArray(a) ? [...a].sort() : a) === JSON.stringify(Array.isArray(b) ? [...b].sort() : b);
    const payload = { revision: current.revision };
    if (Object.keys(content).some(key => !equal(content[key], current.content[key]))) payload.content = content;
    for (const key of ['original_title', 'authors', 'journal', 'doi', 'publication_date', 'date_precision', 'abstract']) {
      const value = values[key].trim(); if (values[key] !== baseline[key]) payload[key] = value || (['publication_date', 'date_precision'].includes(key) ? null : '');
    }
    if ('publication_date' in payload && payload.publication_date) payload.date_precision = values.date_precision || 'day';
    const topicValue = {topic_status:values.topic_status || null, primary_topic:values.primary_topic || null, topic_ids:new FormData(event.target).getAll('topic_ids'), topic_reason:values.topic_reason.trim()};
    const topicChanged = ['topic_status','primary_topic','topic_ids','topic_reason'].some(key => !equal(topicValue[key], current[key] || (key==='topic_ids'?[]:key==='topic_reason'?'':null)));
    if (values.topic_mode==='manual') {
      if (topicChanged || !current.topic_override) payload.topic_override = topicValue;
    } else if (current.topic_override) payload.topic_override = null;
    if (Object.keys(payload).length === 1) { window.neuroNotice('No changes to save.'); return; }
    fillArticle(await api('articles/' + current.id, 'PUT', payload)); await loadArticles(); window.neuroNotice('Changes saved.');
  }, '#article-error'); });
  for (const key of ['topic_status','primary_topic','topic_reason']) $('#article-form').elements[key].addEventListener('change', () => { $('#article-form').elements.topic_mode.value='manual'; });
  $('#article-topics').addEventListener('change', () => { $('#article-form').elements.topic_mode.value='manual'; });
  document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', () => guarded(button, async () => {
    if (articleDirty()) throw new Error('Save your changes or reload the saved version before using this action.');
    const updated = await api(`articles/${current.id}/action`, 'POST', { action: button.dataset.action, revision: current.revision });
    fillArticle(updated); await loadArticles();
    window.neuroNotice(['regenerate', 'retry', 'automatic'].includes(button.dataset.action) ? 'Queued for the next ordinary pipeline run. Current content is preserved until success.' : 'Article updated.');
  }, '#article-error')));
  function closeEditor(id) {
    if (editorBusy || (id === 'update-preview-dialog' && previewBusy)) return;
    const dirty = id === 'article-dialog' ? articleDirty() : id === 'topic-dialog' ? topicDirty() : false;
    if (dirty && !window.confirm('Discard your unsaved changes?')) return;
    $('#' + id).close();
    if (id === 'update-preview-dialog') { previewState = null; previewVersion++; }
  }
  document.querySelectorAll('[data-close]').forEach(button => button.addEventListener('click', () => closeEditor(button.dataset.close)));
  document.querySelectorAll('dialog').forEach(dialog => dialog.addEventListener('cancel', event => { event.preventDefault(); closeEditor(dialog.id); }));
  window.addEventListener('beforeunload', event => {
    if (($('#article-dialog').open && articleDirty()) || ($('#topic-dialog').open && topicDirty())) { event.preventDefault(); event.returnValue = ''; }
  });
  $('#article-reload').addEventListener('click', event => {
    if (articleDirty() && !window.confirm('Discard edits and reload the saved version?')) return;
    guarded(event.target, async () => { fillArticle(await api('articles/' + current.id)); window.neuroNotice('Saved version loaded.'); }, '#article-error');
  });
  async function refreshTopics() {
    topics = await api('categories');
    const select = $('#admin-category'), value = select.value;
    select.replaceChildren();
    for (const [id, name] of [['', 'All topics'], ...topics.map(t => [t.id, t.display_name])]) {
      const option = element('option', name); option.value = id; select.append(option);
    }
    select.value = value;
  }
  async function loadTopics() {
    await refreshTopics(); const root = $('#admin-topics'); root.replaceChildren();
    for (const topic of topics) {
      const row = element('div', null, 'admin-row'), info = element('div');
      info.append(element('h3', topic.display_name), element('p', `${topic.count} papers · Collection ${topic.is_active ? 'active' : 'paused'}`));
      info.append(element('p', topic.scope_definition || 'Research scope has not been specified.', 'topic-scope'));
      const foot = element('div', null, 'topic-foot'); foot.append(element('span', 'PubMed · arXiv'));
      const button = element('button', 'Edit topic', 'secondary'); button.addEventListener('click', () => openTopic(topic)); foot.append(button); row.append(info, foot); root.append(row);
    }
  }
  function openTopic(topic = null) {
    topicId = topic?.id || null; topicRevision = topic?.revision ?? null; const form = $('#topic-form'); form.reset(); error('', '#topic-error');
    for (const key of ['name', 'display_name', 'search_queries', 'color', 'scope_definition', 'pubmed_queries', 'arxiv_queries']) form.elements[key].value = topic?.[key] || (key === 'color' ? '#356451' : '');
    $('#effective-queries').textContent = topic ? 'Effective queries — PubMed: ' + topic.effective_pubmed_queries.join(' | ') + ' · arXiv: ' + topic.effective_arxiv_queries.join(' | ') : '';
    form.elements.is_active.checked = topic ? topic.is_active : true; form.elements.name.readOnly = !!topic;
    $('#topic-reload').hidden = !topicId;
    topicBaseline = fingerprint(form);
    $('#topic-dialog').showModal();
  }
  $('#topic-reload').addEventListener('click', () => guarded(null, async () => {
    if (topicDirty() && !confirm('Discard your unsaved topic changes and reload?')) return;
    await refreshTopics(); const topic = topics.find(t => t.id === topicId);
    if (topic) openTopic(topic);
  }, '#topic-error'));
  $('#new-topic').addEventListener('click', () => openTopic());
  $('#topic-form').addEventListener('submit', event => { event.preventDefault(); guarded(event.submitter, async () => {
    const payload = Object.fromEntries(new FormData(event.target)); payload.is_active = event.target.elements.is_active.checked;
    if (topicId) payload.revision = topicRevision;
    await api(topicId ? 'categories/' + topicId : 'categories', topicId ? 'PUT' : 'POST', payload);
    $('#topic-dialog').close(); await loadTopics(); window.neuroNotice('Topic saved.');
  }, '#topic-error'); });
  async function loadStatus() {
    // Polls must not invalidate a response that takes longer than the interval.
    if (statusLoading) return;
    statusLoading = true;
    try {
    const [stats] = await Promise.all([api('stats'), loadUpdates()]), metrics = $('#status-metrics'); metrics.replaceChildren();
    for (const [label, count, filter] of [['Total articles', stats.total, ''], ['Generation ready', stats.statuses.ready || 0, '?status=ready'], ['Generation failed', stats.statuses.failed || 0, '?status=failed'], ['Public collection', stats.automation.public, '?publication=public']]) {
      const node = element('a', null, 'panel metric'); node.href = '/admin' + filter;
      const icon = element('img', null, 'icon'); icon.src = '/static/icons/' + (label.includes('pending') ? 'clock' : label.includes('failed') ? 'warning' : label.includes('ready') ? 'check' : 'database') + '.svg'; icon.alt = '';
      node.append(icon, element('strong', String(count)), element('span', label)); metrics.append(node);
    }
    const pending = stats.pending_breakdown, pendingMetrics = $('#pending-metrics'); pendingMetrics.replaceChildren();
    $('#pending-total').textContent = `${pending.new + pending.archive + pending.updates} pending · ${pending.linked} linked ${pending.linked === 1 ? 'version' : 'versions'}`;
    for (const [group, label, description] of [
      ['new', 'New arrivals pending', 'First summaries of daily source arrivals.'],
      ['archive', 'Archive pending', 'First summaries of other collected papers.'],
      ['updates', 'Updates pending', 'Refreshes of existing summaries.'],
      ['linked', 'Linked versions', 'Already processed in another source, or waiting for its preferred version.']
    ]) {
      const node = element('a', null, 'panel metric pending-metric');
      node.href = '/admin?status=pending&pending_group=' + group; node.dataset.pendingGroup = group;
      if (group === 'new') node.classList.add('pending-arrivals');
      const icon = element('img', null, 'icon'); icon.src = '/static/icons/clock.svg'; icon.alt = '';
      node.append(icon, element('strong', String(pending[group])), element('span', label, 'pending-label'),
        element('span', description, 'pending-description'));
      if (group === 'new') node.append(element('span', pending.new ? 'Processed before the archive.' : 'No new arrivals waiting.', 'pending-summary'));
      pendingMetrics.append(node);
    }
    $('#pipeline-settings').textContent = `${stats.model} · Up to ${stats.batch_limit} generations per run · ${stats.hidden} hidden papers`;
    $('#pipeline-settings').textContent += ' · ' + stats.aliases + ' preserved aliases · ' + stats.exhausted + ' exhausted content attempts';
    $('#topic-counts').textContent = `Topics: ${stats.topics.matched || 0} in scope · ${stats.topics.out_of_scope || 0} out of scope · ${stats.topics.insufficient_information || 0} insufficient information · ${stats.topics.unassessed || 0} not assessed · Rules ${stats.topic_policy_version}`;
    const automatic = stats.automation, automaticRoot = $('#automation-status'), automaticForm = $('#automation-form');
    const openSources = new Set(Array.from(automaticRoot.querySelectorAll('details[open]')).map(node => node.dataset.source));
    const focusedSource = document.activeElement?.closest('#automation-status details')?.dataset.source;
    automaticRoot.replaceChildren();
    if (automatic) {
      if (automatic.sitemap) {
        const map = automatic.sitemap;
        const state = map.ready ? 'Current' : map.pending ? 'Update pending' : 'Not published';
        const built = map.last_success_at ? new Date(map.last_success_at.replace(' ', 'T') + 'Z').toLocaleString() : 'never';
        automaticRoot.append(element('p', `Sitemap: ${state} · Revision ${map.published_revision}/${map.requested_revision} · Last published ${built}`, 'small'));
      }
      const budget = automatic.budget;
      automaticRoot.append(element('p', `${automatic.public} public papers · ${automatic.new_queue} first summaries queued · ${automatic.update_queue} summary updates queued · ${automatic.linked} linked versions waiting or covered`));
      if (automatic.ambiguous_doi_groups) automaticRoot.append(element('p', `${automatic.ambiguous_doi_groups} ambiguous DOI groups retained as separate records.`, 'small'));
      automaticRoot.append(element('p', `UTC ${budget.day}: ${budget.used}/${budget.limit} total requests reserved; ${budget.updates_used}/${budget.updates_limit} existing-paper requests. Resets at 00:00 UTC.`));
      automaticRoot.append(element('p', automatic.options.enabled ? 'Routine AI processing enabled.' : 'Routine AI processing paused. Collection continues.'));
      const laneNames = {new:'Daily arrivals', bootstrap:'Initial catch-up', updates:'Source updates'};
      for (const source of automatic.sources) {
        const key = source.source + '-' + source.mode, details = element('details'); details.dataset.source = key; details.open = openSources.has(key);
        details.append(element('summary', `${source.source} · ${laneNames[source.mode]} · ${source.complete ? 'complete' : `${source.backlog} unfinished / ${source.missing} unstarted queries`}`));
        details.append(element('p', `Coverage before ${source.through ? source.through.slice(0,10) + ' UTC (exclusive)' : 'not started'}. ` + (source.source === 'PubMed' ? `Remaining records in saved PMID lists: ${source.pinned_remaining || 0}. Queries without a saved list are not included in this count.` : 'arXiv uses bounded date windows; remaining records are not pinned.'), 'small'));
        for (const window of (source.windows || [])) {
          const progress = window.total === null ? (window.since ? `Window in progress · source offset ${window.imported ?? 0} · remaining unknown` : window.completed_at ? `Last window: ${window.last_total ?? 'unknown'} source matches, ${window.last_new ?? 'unknown'} ${source.source === 'PubMed' ? 'new to database' : 'new on final page'}` : 'Not started') : `${window.imported}/${window.total} source matches processed · ${window.remaining} remaining · ${window.new} new to database`;
          details.append(element('p', `${window.topic}: ${window.query}\n${window.since ? `${window.since}–${window.until} UTC · ` : ''}${progress}`, 'small'));
        }
        automaticRoot.append(details);
        if (focusedSource === key) details.querySelector('summary').focus({preventScroll:true});
      }
      for (const warning of automatic.warnings) automaticRoot.append(element('p', warning, 'status-note'));
      if (!automationDirty) for (const [key, value] of Object.entries(automatic.options)) {
        const input = automaticForm.elements.namedItem(key);
        if (input.type === 'checkbox') input.checked = value; else input.value = value;
      }
    }
    workerRunning = stats.worker_running;
    $('#run-ai').disabled = workerRunning; $('#run-all').disabled = workerRunning;
    $('#run-message').textContent = workerRunning ? 'Processing is running. Status updates automatically.' : (stats.runs.length ? 'Last run: ' + (stats.runs[0].status === 'running' ? 'interrupted' : stats.runs[0].status) : 'No runs yet.');
    const root = $('#run-list'); root.replaceChildren();
    if (!stats.runs.length) root.append(element('p', 'No ordinary runs yet. Use the buttons above or the scheduled pipeline.', 'muted'));
    for (const run of stats.runs) {
      const node = element('div', null, 'admin-row'), info = element('div');
      const status = run.status === 'running' && !workerRunning ? 'interrupted' : run.status;
      info.append(element('h3', `${status} · ${new Date(run.started_at + 'Z').toLocaleString()}`));
      const ai = run.detail.ai;
      if (ai) info.append(element('p', `${ai.generated} generated · ${ai.failed} failed · ${ai.input_tokens} input / ${ai.output_tokens} output tokens`));
      for (const source of ['PubMed', 'arXiv', 'PubMed bootstrap', 'arXiv bootstrap', 'PubMed updates', 'arXiv updates']) if (run.detail[source]) {
        const detail = run.detail[source];
        info.append(element('p', `${source} (${detail.mode || 'legacy'}): ${detail.new} new to database, ${detail.known ?? Math.max(0,detail.processed-detail.new-(detail.unsupported || 0))} already known · ${detail.processed} source matches processed · ${detail.backlog_queries || 0} unfinished queries${detail.unsupported ? ` · ${detail.unsupported} book records skipped (not supported)` : ''}`));
      }
      for (const source of ['PubMed', 'arXiv', 'PubMed bootstrap', 'arXiv bootstrap', 'PubMed updates', 'arXiv updates']) for (const issue of (run.detail[source]?.errors || [])) info.append(element('p', source + ' / ' + issue.topic + ' / ' + issue.query + ': ' + issue.error));
      if (ai?.daily_limit_reached) info.append(element('p', 'Processing paused by configured limits; queued content is preserved.'));
      if (ai?.error) info.append(element('p', 'Provider: ' + ai.error));
      if (run.detail.errors?.length) info.append(element('p', run.detail.errors.join('; '), 'run-detail'));
      node.append(info); root.append(node);
    }
    } finally { statusLoading = false; }
  }
  $('#refresh-status').addEventListener('click', event => guarded(event.target, loadStatus));
  $('#automation-form').addEventListener('input', () => { automationDirty = true; });
  $('#automation-form').addEventListener('submit', event => {
    event.preventDefault();
    guarded(event.submitter, async () => {
      const form = event.target, values = {enabled: form.elements.namedItem('enabled').checked};
      for (const name of ['daily_limit', 'update_daily_limit', 'batch_limit', 'concurrency']) values[name] = Number(form.elements.namedItem(name).value);
      await api('automation', 'PUT', values); automationDirty = false;
      $('#automation-message').textContent = 'Saved. Budget and pause changes apply before the next request; in-flight requests finish. Batch size and concurrency apply on the next tick.';
      await loadStatus();
    });
  });
  setInterval(() => {
    if (csrf && !$('#tab-status').hidden && !$('#admin-app').hidden && !document.hidden) guarded(null, loadStatus);
    if (csrf && !$('#tab-updates').hidden && !$('#admin-app').hidden && !document.hidden && !updateLoading) {
      updateLoading = true; guarded(null, async () => { try { await loadUpdates(); } finally { updateLoading = false; } });
    }
  }, 5000);
  for (const id of ['run-ai', 'run-all']) $( '#' + id).addEventListener('click', event => guarded(event.target, async () => {
    await api('run', 'POST', { fetch: id === 'run-all' }); $('#run-message').textContent = 'Run requested. Refresh status to follow progress.'; await loadStatus();
  }));

  let updateLoading = false, updateVersion = 0, updateActionPending = false, jobsSnapshot = '';
  $('#refresh-updates').addEventListener('click', event => guarded(event.currentTarget, loadUpdates, '#update-error'));
  async function loadUpdates() {
    const version = ++updateVersion;
    const select = $('#update-category');
    const options = [['', 'All topics'], ...topics.map(topic => [String(topic.id), topic.display_name])];
    if (JSON.stringify(options) !== JSON.stringify(Array.from(select.options, option => [option.value, option.textContent]))) {
      const selected = select.value;
      select.replaceChildren(...options.map(([value, label]) => { const option = element('option', label); option.value = value; return option; }));
      select.value = options.some(([value]) => value === selected) ? selected : '';
    }
    const params = new URLSearchParams();
    if (select.value) params.set('category_id',select.value);
    if ($('#update-form [name=source]').value) params.set('source',$('#update-form [name=source]').value);
    if ($('#update-form [name=before_id]').value) params.set('before_id',$('#update-form [name=before_id]').value);
    const data = await api('updates?' + params);
    if (version !== updateVersion || !csrf) return;
    const c=data.corpus;
    $('#update-corpus').textContent = `Contract v${c.target_version} · ${c.updated} current · ${c.remaining} not current · ${c.protected} protected · ${c.hidden} hidden · ${c.linked || 0} linked versions · ${c.unavailable} without usable input`;
    $('#update-worker').textContent = data.worker_online ? 'Update worker is online.' : 'Update worker is offline. Queued jobs will wait until it starts.';
    $('#update-eligible').textContent = `${data.eligible} papers eligible for these filters.`;
    const active = data.jobs.some(j => ['queued','running','waiting','paused'].includes(j.status));
    $('#start-update').disabled = active || !data.eligible || updateLoading;
    $('#update-form').hidden = active;
    $('#update-form [name=count]').max = Math.max(1,data.eligible);
    const snapshot = JSON.stringify(data.jobs);
    if (updateActionPending || snapshot === jobsSnapshot) return;
    jobsSnapshot = snapshot;
    const root=$('#update-jobs');
    const expanded = new Set(Array.from(root.querySelectorAll('details[open]'), node => node.closest('[data-job]').dataset.job));
    const focused = document.activeElement;
    const focusedJob = root.contains(focused) ? focused.closest('[data-job]')?.dataset.job : null;
    const focusedAction = focusedJob ? focused.dataset.updateAction : null;
    root.replaceChildren();
    for (const job of data.jobs) {
      const box=element('article',null,'update-job'); box.dataset.job = String(job.id);
      const heading=element('h3',`Update #${job.id} · ${job.status}`); heading.tabIndex = -1; box.append(heading);
      const topicName = job.filters.category_id ? (topics.find(t => t.id === job.filters.category_id)?.display_name || `Topic #${job.filters.category_id}`) : 'All topics';
      box.append(element('p',`${topicName} · ${job.filters.source || 'All sources'} · Contract v${job.target_version} · ${job.model}`,'small muted'));
      if (job.filters.retries_job_id) box.append(element('p', `Retries failed papers from update #${job.filters.retries_job_id}. Original history is preserved.`, 'small muted'));
      if (job.filters.continues_job_id) box.append(element('p',`Continues update #${job.filters.continues_job_id}. Previously completed papers are preserved.`,'small muted'));
      if (job.filters.before_id) box.append(element('p',`Only article IDs below ${job.filters.before_id}`,'small muted'));
      const progress=element('progress'); progress.max=job.total; progress.value=job.processed; progress.setAttribute('aria-label','Papers processed');
      const count=job.counts;
      box.append(progress,element('p',`${job.processed} / ${job.total} processed · ${count.succeeded||0} updated · ${count.failed||0} failed · ${count.skipped||0} skipped · ${count.cancelled||0} cancelled`));
      if (job.active_article_ids?.length > 1) box.append(element('p',`${job.active_article_ids.length} papers in progress: ${job.active_article_ids.join(', ')}${['paused','cancelled','waiting'].includes(job.status)?' — draining active work':''}`));
      else if (job.current_article_id) box.append(element('p',`Paper ${job.current_article_id}: ${job.stage}${['paused','cancelled'].includes(job.status)?' — finishing the current request':''}`));
      if (job.last_error) box.append(element('p',job.last_error,'error'));
      if (job.next_attempt_at && job.status==='waiting') box.append(element('p','Next attempt: '+new Date(job.next_attempt_at+'Z').toLocaleString()));
      box.append(element('p',`${job.input_tokens} input / ${job.output_tokens} output tokens recorded. Failed requests may incur additional usage.`,'small muted'));
      if (job.sitemap_error) box.append(element('p','Sitemap refresh: '+job.sitemap_error));
      const actions=element('div',null,'detail-actions');
      const available = ['queued','running','waiting'].includes(job.status)?['pause','cancel']:job.status==='paused'?['resume','cancel']:[];
      if (job.status==='waiting') available.unshift('resume');
      for (const action of available) {
        const button=element('button',action==='cancel'?'Cancel remaining':action[0].toUpperCase()+action.slice(1),'secondary');button.type='button';button.dataset.updateAction=action;
        button.addEventListener('click',() => {
          if (updateActionPending) return;
          updateActionPending = true;
          guarded(button,async()=>{
            try { await api('updates/'+job.id,'POST',{action}); }
            finally { updateActionPending = false; await loadUpdates(); }
          },'#update-error');
        });
        actions.append(button);
      }
      const inspect = element('button', 'View all items', 'secondary');
      inspect.type = 'button'; inspect.addEventListener('click', () => guarded(inspect, () => inspectJob(job.id)));
      actions.append(inspect); box.append(actions);
      if (job.errors.length) { const details=element('details');details.open=expanded.has(String(job.id));details.append(element('summary','Item diagnostics (up to 10)'));for (const e of job.errors) { const line = element('p'); line.append(articleLink(e.article_id), document.createTextNode(`: ${e.status} · ${e.error}`)); details.append(line); }box.append(details); }
      root.append(box);
    }
    if (focusedJob) {
      const box = root.querySelector(`[data-job="${focusedJob}"]`);
      const target = focusedAction ? box?.querySelector(`[data-update-action="${focusedAction}"]`) : box?.querySelector('details summary');
      (target || box?.querySelector('h3'))?.focus({preventScroll:true});
    }
  }
  function articleLink(id) {
    const link = element('a', 'Paper ' + id); link.href = '/admin?article=' + id;
    link.addEventListener('click', event => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault(); guarded(null, () => openArticle(id));
    });
    return link;
  }
  let inspectedJob = null, itemOffset = 0, itemVersion = 0, historyOffset = 0, historyVersion = 0;
  const retrySelection = new Set();
  let retryPageIds = [];
  function syncRetry() { $('#preview-retry').disabled = !retrySelection.size; $('#preview-retry').textContent = `Preview retry (${retrySelection.size})`; }
  async function inspectJob(id) {
    retrySelection.clear(); syncRetry();
    inspectedJob = id; itemOffset = 0; $('#job-item-status').value = '';
    $('#job-diagnostics').hidden = false; await loadJobItems();
    $('#job-diagnostics').scrollIntoView({block:'start'}); $('#job-diagnostics-title').focus({preventScroll:true});
  }
  async function loadJobItems() {
    if (inspectedJob === null) return;
    const version = ++itemVersion;
    $('#job-items-prev').disabled = true; $('#job-items-next').disabled = true;
    const params = new URLSearchParams({status:$('#job-item-status').value, offset:itemOffset});
    const data = await api(`updates/${inspectedJob}/items?${params}`); if (version !== itemVersion) return;
    $('#job-diagnostics-title').textContent = `Update #${data.job.id} · ${data.job.status}`;
    $('#job-item-count').textContent = `${data.total} matching items · Showing ${data.total ? itemOffset+1 : 0}–${Math.min(itemOffset+50,data.total)}`;
    const root = $('#job-items'); root.replaceChildren(); retryPageIds = [];
    for (const item of data.results) if (!item.retry_eligible) retrySelection.delete(item.article_id);
    for (const item of data.results) {
      const row = element('div', null, 'admin-row'), info = element('div');
      info.append(articleLink(item.article_id), element('p', `${item.status} · ${item.attempts} attempts · ${item.input_tokens} input / ${item.output_tokens} output tokens`));
      if (item.error) info.append(element('p', item.error, 'error'));
      if (item.retry_eligible) {
        retryPageIds.push(item.article_id);
        const label = element('label', null, 'check-label'), input = element('input');
        input.type = 'checkbox'; input.className = 'retry-item'; input.value = item.article_id; input.checked = retrySelection.has(item.article_id);
        input.addEventListener('change', () => {
          if (input.checked && retrySelection.size >= 500) { input.checked = false; window.neuroNotice('Select up to 500 failed papers.'); return; }
          if (input.checked) retrySelection.add(item.article_id); else retrySelection.delete(item.article_id); syncRetry();
        });
        label.append(input, document.createTextNode('Retry paper ' + item.article_id)); info.append(label);
      } else if (item.status === 'failed') info.append(element('p', 'Not eligible for retry; finish the job or review this article’s current state.', 'small muted'));
      row.append(info); root.append(row);
    }
    syncRetry(); $('#select-retry-page').disabled = !retryPageIds.length;
    $('#job-items-prev').disabled = itemOffset === 0;
    $('#job-items-next').disabled = itemOffset + 50 >= data.total;
  }
  $('#job-item-status').addEventListener('change', () => { itemOffset = 0; guarded(null, loadJobItems); });
  $('#job-items-prev').addEventListener('click', () => { itemOffset = Math.max(0,itemOffset-50); guarded(null,loadJobItems); });
  $('#job-items-next').addEventListener('click', () => { itemOffset += 50; guarded(null,loadJobItems); });
  $('#job-items-refresh').addEventListener('click', event => guarded(event.target,loadJobItems));
  async function loadHistory() {
    const version = ++historyVersion;
    $('#history-prev').disabled = true; $('#history-next').disabled = true;
    const data = await api('updates/history?offset=' + historyOffset); if (version !== historyVersion) return;
    const root = $('#job-history'); root.replaceChildren();
    for (const job of data.results) {
      const row = element('div', null, 'admin-row');
      row.append(element('p', `Update #${job.id} · ${job.status} · ${job.created_at} UTC · ${job.processed}/${job.total}`));
      const button = element('button', 'View items', 'secondary'); button.type = 'button';
      button.addEventListener('click', () => guarded(button, () => inspectJob(job.id))); row.append(button); root.append(row);
    }
    $('#history-count').textContent = `${data.total} jobs · Showing ${data.total ? historyOffset+1 : 0}–${Math.min(historyOffset+20,data.total)}`;
    $('#history-prev').disabled = historyOffset === 0; $('#history-next').disabled = historyOffset+20 >= data.total;
  }
  $('#load-history').addEventListener('click', event => { historyOffset = 0; guarded(event.target, loadHistory); });
  $('#history-prev').addEventListener('click', () => { historyOffset = Math.max(0,historyOffset-20); guarded(null,loadHistory); });
  $('#history-next').addEventListener('click', () => { historyOffset += 20; guarded(null,loadHistory); });
  $('#update-form [name=category_id]').addEventListener('change',()=>guarded(null,loadUpdates,'#update-error'));
  $('#update-form [name=source]').addEventListener('change',()=>guarded(null,loadUpdates,'#update-error'));
  $('#update-form [name=before_id]').addEventListener('change',()=>guarded(null,loadUpdates,'#update-error'));
  let previewState = null, previewVersion = 0, previewBusy = false;
  async function openPreview(state) {
    previewState = {...state, token:null, offset:0, requestKey:crypto.randomUUID()};
    $('#preview-items').replaceChildren(); $('#preview-summary').textContent = 'Loading selected papers…';
    $('#preview-excluded').textContent = '';
    $('#update-preview-dialog').showModal(); error('', '#preview-error'); await loadPreview();
  }
  async function loadPreview() {
    const state = previewState, version = ++previewVersion; if (!state) return;
    $('#confirm-update').disabled = true; $('#preview-prev').disabled = true; $('#preview-next').disabled = true;
    let data;
    if (state.kind === 'retry') data = await api(`updates/${state.jobId}/retry-preview?offset=${state.offset}`, 'POST', {article_ids:state.ids});
    else {
      const params = new URLSearchParams();
      for (const [key,value] of Object.entries(state.args)) if (value !== null && value !== '') params.set(key,value);
      params.set('offset',state.offset); data = await api('updates/preview?' + params);
    }
    if (version !== previewVersion || previewState !== state) return;
    if (state.token && state.token !== data.selection_token) {
      state.token = null; throw new Error('Selection changed. Close this preview and review it again.');
    }
    state.token = data.selection_token;
    $('#preview-summary').textContent = `${data.total} selected papers · Showing ${state.offset+1}–${Math.min(state.offset+50,data.total)} · ${data.model} · Contract ${data.target_version}, prompt ${data.prompt_version}`;
    $('#preview-excluded').textContent = data.excluded ? `Among outdated records matching these filters, ${data.excluded.hidden} hidden and ${data.excluded.protected} manually protected records are excluded.` : `Retry of selected failures from update #${state.jobId}. Original items and usage records will be retained.`;
    const root = $('#preview-items'); root.replaceChildren();
    for (const paper of data.results) {
      const row = element('div', null, 'admin-row'), info = element('div'), link = element('a', `#${paper.id} · ${paper.title || 'Untitled paper'}`);
      link.href = '/admin?article=' + paper.id; link.target = '_blank'; link.rel = 'noopener';
      info.append(link, element('p', `${paper.source || 'Unknown source'} · Current content v${paper.content_version}`, 'small muted')); row.append(info); root.append(row);
    }
    $('#preview-pagination').hidden = data.total <= 50;
    $('#preview-prev').disabled = state.offset === 0; $('#preview-next').disabled = state.offset+50 >= data.total;
    $('#confirm-update').disabled = false;
  }
  $('#preview-prev').addEventListener('click', () => { if (previewState) { previewState.offset = Math.max(0,previewState.offset-50); guarded(null,loadPreview,'#preview-error'); } });
  $('#preview-next').addEventListener('click', () => { if (previewState) { previewState.offset += 50; guarded(null,loadPreview,'#preview-error'); } });
  $('#update-form').addEventListener('submit', event => {
    event.preventDefault(); if (updateLoading) return;
    const data = Object.fromEntries(new FormData(event.target));
    guarded(null, () => openPreview({kind:'bulk', args:{count:Number(data.count), category_id:data.category_id?Number(data.category_id):null, source:data.source, before_id:data.before_id?Number(data.before_id):null}}), '#preview-error');
  });
  $('#select-retry-page').addEventListener('click', () => {
    for (const id of retryPageIds) { if (retrySelection.size >= 500) break; retrySelection.add(id); }
    document.querySelectorAll('.retry-item').forEach(input => { input.checked = retrySelection.has(Number(input.value)); }); syncRetry();
  });
  $('#clear-retry').addEventListener('click', () => { retrySelection.clear(); document.querySelectorAll('.retry-item').forEach(input => { input.checked = false; }); syncRetry(); });
  $('#preview-retry').addEventListener('click', event => guarded(event.target, () => openPreview({kind:'retry', jobId:inspectedJob, ids:[...retrySelection]}), '#preview-error'));
  $('#confirm-update').addEventListener('click', () => {
    const state = previewState; if (!state?.token || previewBusy) return;
    previewBusy = true; updateLoading = true;
    $('#confirm-update').disabled = true; $('#preview-prev').disabled = true; $('#preview-next').disabled = true;
    guarded(null, async () => {
      try {
        const body = {request_key:state.requestKey, selection_token:state.token};
        if (state.kind === 'retry') await api(`updates/${state.jobId}/retry`, 'POST', {...body, article_ids:state.ids});
        else await api('updates','POST',{...state.args, ...body});
        $('#update-preview-dialog').close(); previewState = null; previewVersion++;
        retrySelection.clear(); syncRetry(); window.neuroNotice('Update queued. The original history is preserved.');
      } finally {
        previewBusy = false; updateLoading = false;
        if (previewState === state) $('#confirm-update').disabled = false;
        await loadUpdates();
      }
    }, '#preview-error');
  });
  api('session').then(signedIn).catch(e => { signedOut(); if (!e.message.includes('sign in')) error(e.message); });
})();
