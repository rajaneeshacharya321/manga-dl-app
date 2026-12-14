/*
 * Main /settings list -- fills the live summaries ("N of M on", hidden
 * count). Purely cosmetic; failures leave the default text. The storage
 * location logic now lives in settings-downloads.js / settings-directories.js.
 */
(async () => {
  try {
    const d = await (await fetch("/api/site-prefs")).json();
    const on = (d.ranking || []).length;
    const hidden = (d.hidden || []).length;
    const s = document.getElementById("sources-summary");
    const h = document.getElementById("removed-summary");
    if (s) s.textContent = `${on} of ${on + hidden} on`;
    if (h && hidden) h.textContent = `${hidden} hidden, restore or permanently remove`;
  } catch (err) { /* leave the default text */ }
})();
