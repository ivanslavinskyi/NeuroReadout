/* Native disclosures retain navigation and filtering without JavaScript. */
(() => {
  'use strict';
  const menu = document.querySelector('#site-menu');
  const headerMenus = [menu, ...document.querySelectorAll('.header-dropdown')].filter(Boolean);
  const header = document.querySelector('.site-header');
  const top = document.querySelector('#back-to-top');
  const disclosures = [...headerMenus, document.querySelector('#research-explorer'), document.querySelector('.reading-tools')].filter(Boolean);
  disclosures.forEach(details => {
    const trigger = details.querySelector(':scope > summary');
    const sync = () => trigger.setAttribute('aria-expanded', String(details.open));
    details.addEventListener('toggle', sync); sync();
    details.addEventListener('keydown', event => {
      if (event.key === 'Escape' && details.open && !event.defaultPrevented) {
        details.open = false; trigger.focus({preventScroll:true}); event.preventDefault(); event.stopPropagation();
      }
    });
  });
  const closeMenu = details => {
    if (!details.open) return;
    const containedFocus = details.contains(document.activeElement);
    details.open = false;
    if (containedFocus) details.querySelector('summary').focus({preventScroll:true});
  };
  document.addEventListener('click', event => {
    headerMenus.forEach(details => {
      if (!details.contains(event.target)) closeMenu(details);
      else if (event.target.closest('a')) details.open = false;
    });
    const tools = document.querySelector('.reading-tools');
    if (tools?.open && !tools.contains(event.target) && !event.target.closest('dialog')) tools.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.defaultPrevented && !document.querySelector('dialog[open]')) headerMenus.forEach(closeMenu);
  });
  headerMenus.forEach(details => details.addEventListener('focusout', () => {
    requestAnimationFrame(() => { if (!details.contains(document.activeElement)) details.open = false; });
  }));
  matchMedia('(min-width:1040px)').addEventListener('change', () => headerMenus.forEach(details => { details.open = false; }));
  const updateHeader = () => {
    if (header) document.documentElement.style.setProperty('--header-height', `${Math.ceil(header.getBoundingClientRect().height)}px`);
  };
  if (header && window.ResizeObserver) new ResizeObserver(updateHeader).observe(header);
  updateHeader();
  let queued = false;
  const updateTop = () => {
    queued = false;
    if (!top) return;
    const covered = document.querySelector('dialog[open], .analytics-consent:not([hidden]), #notice:not([hidden])');
    const hidden = scrollY < Math.max(600, innerHeight) || Boolean(covered) || headerMenus.some(details => details.open);
    if (top.hidden !== hidden) top.hidden = hidden;
  };
  const scheduleTop = () => { if (!queued) { queued = true; requestAnimationFrame(updateTop); } };
  window.addEventListener('scroll', scheduleTop, {passive:true});
  window.addEventListener('resize', scheduleTop);
  window.addEventListener('pageshow', () => { updateHeader(); updateTop(); });
  new MutationObserver(scheduleTop).observe(document.body, {subtree:true, attributes:true, attributeFilter:['hidden','open'], childList:true});
  top?.addEventListener('click', () => {
    document.querySelector('.brand')?.focus({preventScroll:true});
    window.scrollTo({top:0, behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
  });
  updateTop();
})();
