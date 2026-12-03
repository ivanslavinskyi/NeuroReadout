/* Apply the saved theme before first paint, without an inline CSP exception. */
try {
  const theme = localStorage.getItem('neuro-theme');
  document.documentElement.dataset.theme = theme === 'dark' || theme === 'light'
    ? theme : matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
} catch { /* The light palette remains available if storage is disabled. */ }
