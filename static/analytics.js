/* Optional GA4 measurement. No Google resource is loaded before an affirmative choice. */
(() => {
  'use strict';
  const config = document.getElementById('analytics-config');
  const measurementId = config?.dataset.measurementId || '';
  let pathname;
  try { pathname = decodeURIComponent(window.location.pathname); } catch { return; }
  if (!/^G-[A-Z0-9]{4,20}$/.test(measurementId)
      || !['https:', 'http:'].includes(window.location.protocol)
      || /^\/(?:admin|api|library|searches|compare|static|page-media|health)(?:\/|$)/i.test(pathname)
      || /^\/(?:sitemap[^/]*|robots\.txt|favicon\.ico)\/?$/i.test(pathname)) return;

  const KEY = 'neuro-analytics-consent-v1';
  const MAX_AGE = 180 * 24 * 60 * 60 * 1000;
  const disableKey = 'ga-disable-' + measurementId;
  const preferences = document.getElementById('analytics-preferences');
  let memory = null, started = false, expiryTimer = null, opener = null;
  window[disableKey] = true;

  function decode(raw) {
    try {
      const value = JSON.parse(raw), now = Date.now();
      if (value?.version !== 1 || value.measurement_id !== measurementId
          || !['accepted', 'declined'].includes(value.choice)
          || !Number.isSafeInteger(value.saved_at) || !Number.isSafeInteger(value.expires_at)
          || value.saved_at < 0 || value.saved_at > now || value.expires_at <= now
          || value.expires_at <= value.saved_at || value.expires_at - value.saved_at > MAX_AGE) return null;
      return value;
    } catch { return null; }
  }

  function readChoice() {
    const choices = [decode(JSON.stringify(memory))];
    for (const name of ['localStorage', 'sessionStorage']) {
      try { choices.push(decode(window[name].getItem(KEY))); } catch { /* Storage can be disabled. */ }
    }
    return choices.filter(Boolean).sort((a, b) => b.saved_at - a.saved_at
      || Number(b.choice === 'declined') - Number(a.choice === 'declined'))[0] || null;
  }

  function saveChoice(choice) {
    const now = Date.now();
    memory = {version:1, measurement_id:measurementId, choice, saved_at:now, expires_at:now + MAX_AGE};
    let saved = false, readableWithoutGrant = true;
    for (const name of ['localStorage', 'sessionStorage']) {
      try { window[name].setItem(KEY, JSON.stringify(memory)); saved = true; }
      catch {
        // Quota failures can leave an old grant behind. Remove it before a reload.
        if (choice === 'declined') {
          try {
            window[name].removeItem(KEY);
            if (decode(window[name].getItem(KEY))?.choice === 'accepted') readableWithoutGrant = false;
          } catch { readableWithoutGrant = false; }
        }
      }
    }
    return {saved, reloadSafe:saved || readableWithoutGrant};
  }

  function element(tag, id, text) {
    const node = document.createElement(tag);
    if (id) node.id = id;
    if (text) node.textContent = text;
    return node;
  }
  const panel = element('section', 'analytics-consent');
  panel.className = 'analytics-consent'; panel.hidden = true; panel.tabIndex = -1;
  panel.setAttribute('role', 'region'); panel.setAttribute('aria-labelledby', 'analytics-consent-title');
  const heading = element('h2', 'analytics-consent-title', 'We use cookies and analytics.');
  const close = element('button', 'analytics-close', '\u00d7');
  close.type = 'button'; close.className = 'text-button'; close.setAttribute('aria-label', 'Close cookie settings');
  const header = element('div'); header.className = 'analytics-consent-heading'; header.append(heading, close);
  const policy = element('a', null, 'Privacy'); policy.href = '/privacy/#analytics';
  const status = element('p', 'analytics-status'); status.className = 'analytics-consent-status';
  status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
  const actions = element('div'); actions.className = 'analytics-consent-actions';
  const accept = element('button', 'analytics-accept', 'Got it');
  const decline = element('button', 'analytics-decline', 'Disable analytics');
  accept.type = 'button'; decline.type = 'button'; decline.className = 'secondary'; decline.hidden = true;
  actions.append(accept, decline); panel.append(header, policy, status, actions); document.body.append(panel);

  function showPanel(focus = false) {
    panel.hidden = false;
    preferences?.setAttribute('aria-expanded', 'true');
    const choice = readChoice();
    decline.hidden = !focus && !choice;
    status.textContent = choice?.choice === 'accepted' ? 'Analytics cookies are allowed.'
      : choice?.choice === 'declined' ? 'Analytics cookies are off.' : '';
    status.hidden = !status.textContent;
    if (focus) { opener = document.activeElement; panel.focus({preventScroll:true}); }
  }
  function hidePanel() {
    panel.hidden = true; preferences?.setAttribute('aria-expanded', 'false');
    if (opener) { opener.focus({preventScroll:true}); opener = null; }
  }
  if (preferences) {
    preferences.hidden = false;
    preferences.setAttribute('aria-controls', panel.id); preferences.setAttribute('aria-expanded', 'false');
    preferences.addEventListener('click', () => showPanel(true));
  }
  close.addEventListener('click', hidePanel);
  panel.addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.preventDefault(); hidePanel(); }
  });

  function command() { window.dataLayer.push(arguments); }
  function denied() { return {analytics_storage:'denied', ad_storage:'denied', ad_user_data:'denied', ad_personalization:'denied'}; }
  function clearCookies() {
    const names = ['_ga', '_ga_' + measurementId.slice(2)];
    const hostname = window.location.hostname;
    const domains = new Set(['', hostname, '.' + hostname]);
    const parts = hostname.split('.');
    for (let i = 1; i < parts.length - 1; i++) {
      domains.add(parts.slice(i).join('.')); domains.add('.' + parts.slice(i).join('.'));
    }
    const paths = new Set(['/']);
    if (!/[;\r\n]/.test(window.location.pathname)) {
      const segments = window.location.pathname.split('/').filter(Boolean);
      for (let i = 1; i <= segments.length; i++) {
        const path = '/' + segments.slice(0, i).join('/'); paths.add(path); paths.add(path + '/');
      }
    }
    for (const name of names) for (const domain of domains) for (const path of paths) {
      try {
        document.cookie = name + '=; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Path=' + path
          + (domain ? '; Domain=' + domain : '') + '; SameSite=Lax'
          + (window.location.protocol === 'https:' ? '; Secure' : '');
      } catch { /* Cookies may also be disabled. */ }
    }
  }
  function stopAnalytics(reload) {
    window[disableKey] = true;
    if (expiryTimer !== null) { clearTimeout(expiryTimer); expiryTimer = null; }
    if (started) command('consent', 'update', denied());
    clearCookies();
    // A loaded third-party library cannot be unloaded merely by removing its script.
    if (started && reload) window.location.reload();
  }
  function watchExpiry(choice) {
    if (expiryTimer !== null) clearTimeout(expiryTimer);
    expiryTimer = setTimeout(() => {
      const current = readChoice();
      if (current?.choice === 'accepted') watchExpiry(current);
      else { stopAnalytics(true); showPanel(); }
    }, Math.min(Math.max(1, choice.expires_at - Date.now()), 2147483647));
  }
  function startAnalytics(choice) {
    watchExpiry(choice);
    if (started) {
      if (window[disableKey]) {
        window[disableKey] = false;
        command('consent', 'update', {...denied(), analytics_storage:'granted'});
      }
      return;
    }
    started = true; window[disableKey] = false;
    window.dataLayer = window.dataLayer || [];
    window.gtag = window.gtag || command;
    let referrer = '';
    try {
      const url = new URL(document.referrer);
      if (['http:', 'https:'].includes(url.protocol)) referrer = url.origin;
    } catch { /* Direct visits have no referrer. */ }
    const page = {page_location:window.location.origin + window.location.pathname, page_referrer:referrer, page_title:'NeuroReadout'};
    command('consent', 'default', denied());
    command('consent', 'update', {...denied(), analytics_storage:'granted'});
    command('set', {allow_google_signals:false, allow_ad_personalization_signals:false, ads_data_redaction:true, url_passthrough:false, ...page});
    command('js', new Date());
    command('config', measurementId, {send_page_view:false, allow_google_signals:false,
      allow_ad_personalization_signals:false, cookie_path:'/', cookie_expires:MAX_AGE / 1000,
      cookie_update:false, ...page});
    command('event', 'page_view', {send_to:measurementId, ...page});
    const script = element('script', 'neuroreadout-google-analytics'); script.async = true;
    script.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(measurementId);
    script.referrerPolicy = 'origin'; document.head.append(script);
  }
  accept.addEventListener('click', () => {
    saveChoice('accepted'); hidePanel(); startAnalytics(memory);
  });
  decline.addEventListener('click', () => {
    const persisted = saveChoice('declined'); hidePanel(); stopAnalytics(persisted.reloadSafe);
    if (!persisted.reloadSafe) {
      showPanel();
      status.textContent = 'Analytics is off. This choice could not be saved.'; status.hidden = false;
    }
  });
  window.addEventListener('storage', event => {
    if (event.key !== KEY && event.key !== null) return;
    let raw = event.newValue;
    try { raw = window.localStorage.getItem(KEY); } catch { /* Use the committed storage event. */ }
    memory = decode(raw);
    let sessionSafe = false;
    try {
      if (memory) window.sessionStorage.setItem(KEY, JSON.stringify(memory));
      else window.sessionStorage.removeItem(KEY);
      sessionSafe = true;
    } catch { /* Keep the current page disabled if withdrawal cannot survive reload. */ }
    if (memory?.choice === 'accepted') { hidePanel(); startAnalytics(memory); }
    else {
      stopAnalytics(Boolean(memory) || sessionSafe);
      if (memory) hidePanel(); else showPanel();
    }
  });
  const choice = readChoice();
  if (choice?.choice === 'accepted') startAnalytics(choice);
  else if (choice?.choice === 'declined') clearCookies();
  else showPanel();
})();
