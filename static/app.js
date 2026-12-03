/* Shared progressive enhancements. Public content and filtering work without JS. */
(() => {
  'use strict';
  const $ = selector => document.querySelector(selector);
  let noticeTimer;
  function notice(text, options = {}) {
    const dialogs = document.querySelectorAll('dialog[open]'), dialog = dialogs[dialogs.length - 1];
    let node = dialog?.querySelector('.dialog-feedback');
    if (dialog && !node) {
      node = document.createElement('div'); node.className = 'dialog-feedback';
      node.setAttribute('role', 'status'); node.setAttribute('aria-live', 'polite'); dialog.append(node);
    }
    node = node || $('#notice'); if (!node) return;
    document.querySelectorAll('.dialog-feedback, #notice').forEach(other => { if (other !== node) other.hidden = true; });
    node.replaceChildren(document.createTextNode(text)); node.hidden = false;
    if (options.href || options.undo) {
      const actions = document.createElement('span'); actions.className = 'notice-actions';
      if (options.href) {
        const link = document.createElement('a'); link.href = options.href; link.textContent = options.linkText || 'Open library'; actions.append(link);
      }
      if (options.undo) {
        const button = document.createElement('button'); button.type = 'button'; button.dataset.undo = '';
        button.className = 'text-button'; button.textContent = 'Undo';
        button.addEventListener('click', () => { node.hidden = true; options.undo(); }); actions.append(button);
      }
      node.append(actions);
    }
    clearTimeout(noticeTimer);
    const hide = () => {
      const hovered = window.matchMedia('(hover: hover)').matches && node.matches(':hover');
      if (node.contains(document.activeElement) || hovered) { noticeTimer = setTimeout(hide, 1000); return; }
      node.hidden = true;
    };
    if (!options.persistent) noticeTimer = setTimeout(hide, options.undo ? 5000 : 3000);
  }
  window.neuroNotice = notice;
  try { const theme = localStorage.getItem('neuro-theme'); if (theme === 'dark' || theme === 'light') document.documentElement.dataset.theme = theme; }
  catch { /* Theme is optional. */ }
  $('#theme-toggle')?.addEventListener('click', () => {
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
    document.querySelectorAll('.search-form :disabled').forEach(input => { input.disabled = false; });
  });
})();
