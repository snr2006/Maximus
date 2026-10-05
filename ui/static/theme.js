/* Run synchronously before stylesheets: a saved theme is present at first paint.
   Keeping this in a local file preserves the page's script-src 'self' policy. */
(() => {
  'use strict';
  const key = 'maximus.theme';
  const normalize = value => value === 'light' ? 'light' : 'dark';
  function apply(value) {
    const theme = normalize(value);
    document.documentElement.dataset.theme = theme;
    const toggle = document.getElementById('theme-toggle');
    const name = document.getElementById('theme-name');
    if (toggle) toggle.checked = theme === 'light';
    if (name) name.textContent = theme === 'light' ? 'Light' : 'Dark';
  }
  let saved = 'dark';
  try { saved = localStorage.getItem(key); } catch (_) { /* Storage may be unavailable. */ }
  apply(saved);
  document.addEventListener('DOMContentLoaded', () => {
    apply(document.documentElement.dataset.theme);
    document.getElementById('theme-toggle').addEventListener('change', event => {
      const theme = event.target.checked ? 'light' : 'dark';
      apply(theme);
      try { localStorage.setItem(key, theme); } catch (_) { /* The toggle still works. */ }
    });
  });
  window.addEventListener('storage', event => { if (event.key === key) apply(event.newValue); });
})();
