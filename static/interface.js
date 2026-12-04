/* Presentation enhancements only. Data, authentication and mutations stay in the existing modules. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  document.querySelectorAll('[data-tab]').forEach(button => {
    const name = {articles:'file',topics:'folder',pages:'file',status:'database',updates:'refresh',analytics:'database'}[button.dataset.tab];
    if (!name) return;
    const icon = document.createElement('img'); icon.src = '/static/icons/' + name + '.svg'; icon.alt = ''; icon.className = 'icon'; button.prepend(icon);
  });
  document.addEventListener('click', event => {
    const open = event.target.closest('[data-dialog-open]');
    if (open) {
      const dialog = document.getElementById(open.dataset.dialogOpen);
      if (dialog && !dialog.open) dialog.showModal();
    }
    const close = event.target.closest('[data-dialog-close]');
    if (close) close.closest('dialog').close();
  });
  // Tabs keep the original form, field names, validation and dirty-check fingerprint.
  const form = $('#article-form');
  if (form) {
    const names = ['Content', 'Study facts', 'Topics', 'Metadata', 'SEO'];
    const panes = names.map((name, index) => {
      const pane = document.createElement('section'); pane.className = 'editor-pane'; pane.id = 'editor-pane-' + index;
      pane.setAttribute('role', 'tabpanel'); pane.setAttribute('aria-labelledby', 'editor-tab-' + index); return pane;
    });
    const headings = Array.from(form.querySelectorAll(':scope > h3'));
    for (const [index, heading] of headings.entries()) {
      const target = panes[[0, 2, 3][index]];
      let node = heading.nextElementSibling;
      while (node && node.tagName !== 'H3' && !(node.tagName === 'BUTTON' && node.type === 'submit')) {
        const next = node.nextElementSibling; target.append(node); node = next;
      }
      heading.remove();
    }
    const facts = ['research_question', 'population', 'sample_size', 'comparator', 'key_result', 'primary_outcome', 'follow_up', 'study_design', 'study_type'];
    for (const name of facts) { const control = form.elements.namedItem(name) || panes[0].querySelector(`[name="${name}"]`); if (control) panes[1].append(control.closest('label')); }
    for (const name of ['study_systems', 'methods', 'conditions']) { const control = panes[0].querySelector(`[name="${name}"]`); if (control) panes[1].append(control.closest('fieldset')); }
    for (const name of ['seo_title', 'seo_description']) { const control = panes[0].querySelector(`[name="${name}"]`); if (control) panes[4].append(control.closest('label')); }
    const tabs = document.createElement('div'); tabs.className = 'editor-tabs'; tabs.setAttribute('role', 'tablist'); tabs.setAttribute('aria-label', 'Article editor sections');
    function activate(index, focus = false) {
      panes.forEach((pane, i) => { pane.hidden = i !== index; const tab = tabs.children[i]; tab.setAttribute('aria-selected', String(i === index)); tab.tabIndex = i === index ? 0 : -1; });
      if (focus) tabs.children[index].focus();
    }
    names.forEach((name, index) => {
      const tab = document.createElement('button'); tab.type = 'button'; tab.id = 'editor-tab-' + index; tab.textContent = name;
      tab.setAttribute('role', 'tab'); tab.setAttribute('aria-controls', panes[index].id);
      tab.addEventListener('click', () => activate(index));
      tab.addEventListener('keydown', event => {
        if (!['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) return;
        event.preventDefault(); activate(event.key === 'Home' ? 0 : event.key === 'End' ? names.length-1 : (index + (event.key === 'ArrowRight' ? 1 : -1) + names.length) % names.length, true);
      }); tabs.append(tab);
    });
    const submit = form.querySelector('button[type=submit]');
    form.insertBefore(tabs, submit); for (const pane of panes) form.insertBefore(pane, submit);
    const actions = document.createElement('div'); actions.className = 'editor-submit'; submit.before(actions); actions.append(submit);
    form.addEventListener('invalid', event => { const index = panes.findIndex(pane => pane.contains(event.target)); if (index >= 0) activate(index); }, true);
    document.addEventListener('neuro:editor-open', () => activate(0)); activate(0);
    const status = $('#tab-status'), collection = $('#status-metrics')?.nextElementSibling, automation = $('#automatic-publishing');
    if (status && collection && automation) {
      const columns = document.createElement('div'); columns.className = 'status-columns'; collection.before(columns); columns.append(collection, automation);
      const coverage = document.createElement('details'); coverage.className = 'automation-coverage';
      const summary = document.createElement('summary'); summary.textContent = 'Coverage, queues & today’s budget'; coverage.append(summary);
      const activity = $('#automation-status'); activity.before(coverage); coverage.append(activity);
    }
  }
})();
