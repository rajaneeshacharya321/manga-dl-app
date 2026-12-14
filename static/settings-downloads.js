/*
 * Settings > Downloads (Kotatsu-style). The "Downloads folder" row opens a
 * radio dialog of every saved location plus "Pick custom directory". The
 * chosen one becomes the preferred location: only NEW manga go there,
 * everything already downloaded stays put and still shows in the library.
 */
(() => {
  const $ = (id) => document.getElementById(id);
  const dialog = $("folder-dialog");
  const options = $("folder-options");
  let locations = [];

  const labelOf = (p) => p.split(/[\\/]/).filter(Boolean).pop() || p;

  async function load() {
    try {
      const data = await KT.getSettings();
      locations = data.locations || [];
      const pref = locations.find((l) => l.preferred);
      $("folder-summary").textContent = pref ? pref.path : (data.storage_root || "");
      const n = locations.length;
      $("dirs-count").textContent = `${n} item${n === 1 ? "" : "s"}`;
    } catch (err) {
      $("folder-summary").textContent = "Couldn't reach the server";
    }
  }

  function row(title, sub, on, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "kt-radio" + (on ? " kt-radio--on" : "");
    b.innerHTML = '<span class="kt-radio-dot"></span><span class="kt-radio-text">' +
      '<span class="kt-radio-title"></span><span class="kt-radio-sub"></span></span>';
    b.querySelector(".kt-radio-title").textContent = title;
    const s = b.querySelector(".kt-radio-sub");
    if (sub) s.textContent = sub; else s.remove();
    b.addEventListener("click", onClick);
    return b;
  }

  async function choose(action, path) {
    dialog.hidden = true;
    try {
      await KT.act(action, path, action === "add" ? { prefer: true } : {});
      KT.toast("New manga will be saved there. Existing downloads weren't moved.");
    } catch (err) {
      KT.toast(err.message || String(err));
    }
    load();
  }

  $("folder-row").addEventListener("click", async () => {
    await load();
    options.textContent = "";
    locations.forEach((l) => {
      if (!l.exists && !l.preferred) return; // unavailable drives can't receive downloads
      options.appendChild(row(labelOf(l.path), l.path, l.preferred, () => choose("prefer", l.path)));
    });
    options.appendChild(row("Pick custom directory", "", false, async () => {
      dialog.hidden = true;
      const p = await KT.pickFolder("Pick custom directory");
      if (p) choose("add", p);
    }));
    dialog.hidden = false;
  });

  $("folder-cancel").addEventListener("click", () => { dialog.hidden = true; });
  dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.hidden = true; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") dialog.hidden = true; });

  $("open-row").addEventListener("click", async () => {
    try {
      const data = await (await fetch("/api/open-folder")).json();
      if (data.error) KT.toast(`Couldn't open it: ${data.error}`);
    } catch (err) {
      KT.toast(`Couldn't reach the server: ${err}`);
    }
  });

  load();
})();
