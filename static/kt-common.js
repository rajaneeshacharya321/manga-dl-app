/*
 * Shared helpers for the Kotatsu-style Settings pages: snackbar, location
 * API calls, byte formatting and the folder picker (Android native picker,
 * the Windows folder dialog via /api/browse-folder, or a typed-path dialog
 * as the fallback). Exposes window.KT.
 */
(() => {
  let snackEl = null, snackTimer = null;

  function toast(msg) {
    if (!snackEl) {
      snackEl = document.createElement("div");
      snackEl.className = "kt-snack";
      document.body.appendChild(snackEl);
    }
    snackEl.textContent = msg;
    snackEl.hidden = false;
    clearTimeout(snackTimer);
    snackTimer = setTimeout(() => { snackEl.hidden = true; }, 4000);
  }

  function fmtSize(n) {
    if (n == null) return "";
    const u = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(i >= 3 ? 1 : 0)} ${u[i]}`;
  }

  async function getSettings() {
    const res = await fetch("/api/settings");
    return res.json();
  }

  // action: "add" | "prefer" | "remove"; extra.prefer=true makes an added folder preferred.
  async function act(action, path, extra) {
    const res = await fetch("/api/settings/locations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, path, ...(extra || {}) }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);
    return data;
  }

  // Typed-path dialog (fallback when no native picker exists).
  function promptPath(title) {
    return new Promise((resolve) => {
      const scrim = document.createElement("div");
      scrim.className = "kt-scrim";
      scrim.innerHTML =
        '<div class="kt-dialog" role="dialog" aria-modal="true">' +
        '<h2 class="kt-dialog-title"></h2>' +
        '<input class="kt-dialog-input" type="text" spellcheck="false" placeholder="/path/to/folder" />' +
        '<p class="kt-dialog-hint">Full path of a folder on this device. It is created if it does not exist.</p>' +
        '<div class="kt-dialog-actions"><button class="kt-text-btn" data-r="cancel" type="button">Cancel</button>' +
        '<button class="kt-text-btn" data-r="ok" type="button">OK</button></div></div>';
      scrim.querySelector(".kt-dialog-title").textContent = title;
      const input = scrim.querySelector("input");
      const done = (v) => { scrim.remove(); resolve(v); };
      scrim.addEventListener("click", (e) => { if (e.target === scrim) done(""); });
      scrim.querySelector('[data-r="cancel"]').addEventListener("click", () => done(""));
      scrim.querySelector('[data-r="ok"]').addEventListener("click", () => done(input.value.trim()));
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") done(input.value.trim());
        if (e.key === "Escape") done("");
      });
      document.body.appendChild(scrim);
      input.focus();
    });
  }

  // Resolves to a folder path, or "" if cancelled / nothing chosen.
  function pickFolder(title) {
    return new Promise(async (resolve) => {
      if (window.MangaDLNative && window.MangaDLNative.pickFolder) {
        window.onFolderPicked = (r) => {
          if (r && r.path) resolve(r.path);
          else { if (r && r.error) toast(r.error); resolve(""); }
        };
        window.MangaDLNative.pickFolder();
        return;
      }
      try {
        const res = await fetch("/api/browse-folder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
        });
        if (res.status === 501) { resolve(await promptPath(title)); return; }
        const data = await res.json();
        if (data.error) { toast(data.error); resolve(""); return; }
        resolve(data.path || "");
      } catch (err) {
        resolve(await promptPath(title));
      }
    });
  }

  window.KT = { toast, fmtSize, getSettings, act, promptPath, pickFolder };
})();
