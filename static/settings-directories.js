/*
 * Settings > Downloads > Local manga directories (Kotatsu-style cards).
 * One card per saved location: name, path, free space with a bar, and for the
 * preferred one the "Default directory for downloading manga" note. Remove
 * only forgets the folder -- files on disk are never touched.
 */
(() => {
  const cards = document.getElementById("cards");
  const labelOf = (p) => p.split(/[\\/]/).filter(Boolean).pop() || p;

  function el(tag, cls, text) {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  function renderCard(l) {
    const card = el("section", "kt-card" + (l.preferred ? " kt-card--selected" : "") + (l.exists ? "" : " kt-card--missing"));
    card.appendChild(el("h2", "kt-card-title", labelOf(l.path)));
    card.appendChild(el("p", "kt-card-path", l.path));

    const space = el("div", "kt-card-space");
    if (l.exists && l.free_bytes != null) {
      space.appendChild(el("span", "kt-card-space-text", `${KT.fmtSize(l.free_bytes)} available`));
      const bar = el("div", "kt-bar");
      const fill = el("div", "kt-bar-fill");
      const pct = l.total_bytes ? Math.max(4, Math.min(100, (l.free_bytes / l.total_bytes) * 100)) : 100;
      fill.style.width = pct + "%";
      bar.appendChild(fill);
      space.appendChild(bar);
    } else {
      space.appendChild(el("span", "kt-card-space-text", l.exists ? "Space unknown" : "Not available right now (drive missing?)"));
    }
    card.appendChild(space);

    if (l.preferred) card.appendChild(el("p", "kt-card-note kt-card-note--bold", "Default directory for downloading manga"));

    const actions = el("div", "kt-card-actions");
    const rm = el("button", "kt-text-btn", "Remove");
    rm.type = "button";
    rm.disabled = l.preferred;
    rm.addEventListener("click", () => run("remove", l.path));
    actions.appendChild(rm);
    card.appendChild(actions);
    return card;
  }

  async function load() {
    try {
      const data = await KT.getSettings();
      cards.textContent = "";
      (data.locations || []).forEach((l) => cards.appendChild(renderCard(l)));
    } catch (err) {
      cards.textContent = "";
      cards.appendChild(el("p", "kt-card-note", "Couldn't reach the server."));
    }
  }

  async function run(action, path) {
    try {
      await KT.act(action, path);
    } catch (err) {
      KT.toast(err.message || String(err));
    }
    load();
  }

  document.getElementById("add-btn").addEventListener("click", async () => {
    const p = await KT.pickFolder("Add directory");
    if (p) run("add", p);
  });

  load();
})();
