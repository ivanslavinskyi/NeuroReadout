/* Revision-aware GA4 settings. This module never loads visitor analytics. */
(() => {
  'use strict';
  const form = document.querySelector('#analytics-form');
  if (!form || !window.neuroAdmin) return;
  const measurement = form.elements.measurement_id;
  const enabled = form.elements.enabled;
  const saveButton = document.querySelector('#analytics-save');
  const reloadButton = document.querySelector('#analytics-reload');
  const error = document.querySelector('#analytics-error');
  const message = document.querySelector('#analytics-message');
  let signedIn = window.neuroAdmin.signedIn;
  let loaded = false, loading = false, saving = false, conflict = false;
  let revision = null, baseline = '', requestVersion = 0, editVersion = 0;
  const fingerprint = () => JSON.stringify([measurement.value, enabled.checked]);
  const dirty = () => loaded && fingerprint() !== baseline;

  function showError(text) {
    error.textContent = text || '';
    error.hidden = !text;
  }

  function sync() {
    form.setAttribute('aria-busy', String(loading || saving));
    measurement.disabled = enabled.disabled = !signedIn || !loaded || saving;
    saveButton.disabled = !signedIn || !loaded || loading || saving || conflict || !dirty();
    reloadButton.disabled = !signedIn || loading || saving;
  }

  function apply(data) {
    if (!data || typeof data.measurement_id !== 'string' || typeof data.enabled !== 'boolean'
        || !Number.isSafeInteger(data.revision) || data.revision < 0) {
      throw new Error('The server returned invalid analytics settings. Reload saved settings to try again.');
    }
    measurement.value = data.measurement_id;
    enabled.checked = data.enabled;
    revision = data.revision;
    loaded = true;
    conflict = false;
    baseline = fingerprint();
  }

  async function load(replaceEdits = false) {
    if (!signedIn || loading || saving || ((dirty() || conflict) && !replaceEdits)) return;
    const version = ++requestVersion, edits = editVersion;
    loading = true;
    showError('');
    message.textContent = 'Loading analytics settings…';
    sync();
    try {
      const data = await window.neuroAdmin.api('analytics');
      if (version !== requestVersion || !signedIn) return;
      if (edits !== editVersion) {
        message.textContent = 'Unsaved changes kept. Reload saved settings to replace them.';
        return;
      }
      apply(data);
      message.textContent = data.enabled ? 'Visitor analytics runs automatically on public pages.' : 'Visitor analytics is off.';
    } catch (failure) {
      if (version !== requestVersion || !signedIn) return;
      showError(failure.message || 'Could not load analytics settings. Try Reload saved settings.');
      message.textContent = '';
    } finally {
      if (version === requestVersion) {
        loading = false;
        sync();
      }
    }
  }

  function edited() {
    editVersion++;
    if (!conflict) showError('');
    message.textContent = dirty() ? 'Unsaved changes.' : '';
    sync();
  }
  form.addEventListener('input', edited);
  form.addEventListener('change', edited);
  reloadButton.addEventListener('click', () => load(true));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!signedIn || !loaded || loading || saving || conflict || !dirty()) return;
    const id = measurement.value.trim().toUpperCase();
    if (id && !/^G-[A-Z0-9]{4,20}$/.test(id)) {
      showError('Enter a GA4 Measurement ID beginning with G- followed by 4–20 letters or numbers.');
      measurement.focus();
      return;
    }
    if (enabled.checked && !id) {
      showError('Enter a Measurement ID before enabling visitor analytics.');
      measurement.focus();
      return;
    }
    const version = ++requestVersion, edits = editVersion;
    const payload = {measurement_id:id, enabled:enabled.checked, revision};
    saving = true;
    showError('');
    message.textContent = 'Saving analytics settings…';
    sync();
    try {
      const data = await window.neuroAdmin.api('analytics', 'PUT', payload);
      if (version !== requestVersion || !signedIn) return;
      // Inputs are disabled during save; the guard also protects external updates.
      if (edits !== editVersion) {
        conflict = true;
        showError('Settings were saved, but your fields changed during the request. Reload saved settings before saving again.');
        message.textContent = 'Your unsaved fields have been preserved.';
        return;
      }
      apply(data);
      message.textContent = data.enabled ? 'Settings saved. Visitor analytics runs automatically on public pages.' : 'Settings saved. Visitor analytics is off.';
    } catch (failure) {
      if (version !== requestVersion || !signedIn) return;
      if (failure.status === 409) {
        conflict = true;
        showError('Analytics settings changed in another tab. Your edits are still here. Use Reload saved settings to review the saved version before editing again.');
      } else {
        showError(failure.message || 'Could not save analytics settings. Your edits have been kept.');
      }
      message.textContent = '';
    } finally {
      if (version === requestVersion) {
        saving = false;
        sync();
      }
    }
  });

  window.addEventListener('neuro:admin-session', event => {
    signedIn = Boolean(event.detail?.signedIn);
    requestVersion++;
    loading = saving = false;
    if (!signedIn) {
      loaded = conflict = false;
      revision = null;
      measurement.value = '';
      enabled.checked = false;
      baseline = '';
      showError('');
      message.textContent = '';
    }
    sync();
    if (signedIn) load();
  });
  window.addEventListener('neuro:admin-tab', event => {
    if (event.detail?.tab === 'analytics') load();
  });
  window.addEventListener('beforeunload', event => {
    if (signedIn && dirty()) { event.preventDefault(); event.returnValue = ''; }
  });
  sync();
  if (signedIn) load();
})();
