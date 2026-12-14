/* The home page (History): titles you opened, grouped by day, newest first (see /api/history in server.py).
   Long-press (or right-click) a cover to select; then Select all / Favorite / Remove. "Clear" asks how far back. */

const listEl = document.getElementById("history-list");
const statusEl = document.getElementById("history-status");
const clearBtn = document.getElementById("history-clear-btn");
const menuWrap = document.getElementById("history-menu-wrap");
const menuBtn = document.getElementById("history-menu-btn");
const menuEl = document.getElementById("history-menu");
const filterEl = document.getElementById("history-filter");
const searchBar = document.querySelector(".history-search");

/* three-dot menu in the search pill (replaces the old "Clear all" text button) */
function closeMenu() { menuEl.hidden = true; menuBtn.setAttribute("aria-expanded", "false"); }
menuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  menuEl.hidden = !menuEl.hidden;
  menuBtn.setAttribute("aria-expanded", String(!menuEl.hidden));
});
document.addEventListener("click", (e) => { if (!menuWrap.contains(e.target)) closeMenu(); });
window.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });
let allEntries = [];
let visibleEntries = [];
const selected = new Set();          // keys "site|manga_url"
const keyOf = (e) => `${e.site}|${e.manga_url}`;

const ICON = {
  close: '<path d="M6 6l12 12M18 6L6 18"/>',
  all: '<path d="M4 12l4 4 8-9M10 16l1 1 9-10"/>',
  heart: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8Z"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
};
const svg = (d, s = 24) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

/* ---- selection toolbar (replaces the search pill while something is selected) ---- */
const selBar = document.createElement("div");
selBar.className = "history-selbar";
selBar.hidden = true;
selBar.innerHTML =
  `<button type="button" class="hsel-btn" data-act="cancel" aria-label="Cancel selection" title="Cancel">${svg(ICON.close)}</button>` +
  `<span class="hsel-count"></span>` +
  `<button type="button" class="hsel-btn" data-act="all" aria-label="Select all" title="Select all">${svg(ICON.all)}</button>` +
  `<button type="button" class="hsel-btn" data-act="fav" aria-label="Add to favorites" title="Add to favorites">${svg(ICON.heart)}</button>` +
  `<button type="button" class="hsel-btn" data-act="remove" aria-label="Remove from Home" title="Remove from Home">${svg(ICON.trash)}</button>`;
searchBar.after(selBar);
selBar.addEventListener("click", (ev) => {
  const act = ev.target.closest("[data-act]")?.dataset.act;
  if (act === "cancel") clearSelection();
  else if (act === "all") selectAll();
  else if (act === "fav") favoriteSelected();
  else if (act === "remove") removeSelected();
});

function toast(msg) {
  let t = document.getElementById("toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.className = "toast"; document.body.appendChild(t); }
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, 2600);
}

function updateSelectionUi() {
  const on = selected.size > 0;
  searchBar.hidden = on;
  selBar.hidden = !on;
  selBar.querySelector(".hsel-count").textContent = `${selected.size} selected`;
  document.body.classList.toggle("history-selecting", on);
  listEl.querySelectorAll(".history-card").forEach((c) => c.classList.toggle("is-selected", selected.has(c.dataset.key)));
}
function clearSelection() { selected.clear(); updateSelectionUi(); }
function selectAll() {
  const allOn = visibleEntries.every((e) => selected.has(keyOf(e)));
  if (allOn) selected.clear(); else visibleEntries.forEach((e) => selected.add(keyOf(e)));
  updateSelectionUi();
}
const selectedEntries = () => allEntries.filter((e) => selected.has(keyOf(e)));

async function removeSelected() {
  const items = selectedEntries().map((e) => ({ site: e.site, manga_url: e.manga_url }));
  if (!items.length) return;
  await post({ remove_many: items });
  selected.clear();
  toast(`Removed ${items.length} from Home`);
  await loadHistory();
}

async function favoriteSelected() {
  const items = selectedEntries();
  try {
    const have = new Set(((await (await fetch("/api/favorites")).json()).entries || []).map((f) => `${f.site}|${f.manga_url}`));
    let added = 0;
    for (const e of items) {
      if (have.has(keyOf(e))) continue;
      await fetch("/api/favorites/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site: e.site, manga_url: e.manga_url, title: e.title, thumbnail: e.thumbnail || "" }),
      });
      added++;
    }
    toast(added ? `Added ${added} to favorites` : "Already in favorites");
  } catch (err) {
    toast("Couldn't update favorites");
  }
  clearSelection();
}

/* ---- loading + rendering ---- */
loadHistory();
// Coming back with the Back button can restore a stale copy of this page.
window.addEventListener("pageshow", (e) => { if (e.persisted) loadHistory(); });
filterEl.addEventListener("input", render);
window.addEventListener("keydown", (e) => { if (e.key === "Escape") clearSelection(); });
// Phone back button: with titles selected, back clears the selection first (sidebar.js fires "appback").
window.addEventListener("appback", (e) => { if (selected.size > 0) { clearSelection(); e.preventDefault(); } });

async function post(body) {
  const res = await fetch("/api/history", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`server returned ${res.status}`);
}

let refetchTimer = null;

/* ---- hold + drag: pin titles to the top of Home and order them ----
   Hold a title (it gets selected, like before), then drag. Dropping it in the Pinned section pins it at that spot;
   dragging a pinned title out of that section unpins it. */
async function savePins(keys) {
  try {
    const res = await fetch("/api/history/pins", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keys }),
    });
    if (!res.ok) throw new Error(`server returned ${res.status}`);
  } catch (err) {
    toast(`Couldn't save pins: ${err.message || err}`);
  }
  await loadHistory();
}

if (window.enableReorder) {
  enableReorder({
    container: listEl,
    itemSelector: ".history-card, .history-pin-slot",
    holdMs: 450,                                   // same hold as selecting, so one press does both
    enabled: () => !filterEl.value.trim(),         // no reordering while a search filter hides titles
    onDrop: ({ item }) => {
      const key = item.dataset.key;
      if (key) selected.delete(key);
      updateSelectionUi();
      const pinGrid = listEl.querySelector(".history-pinned-grid");
      const keys = pinGrid ? Array.from(pinGrid.querySelectorAll(".history-card")).map((c) => c.dataset.key) : [];
      const wasPinned = allEntries.some((e) => keyOf(e) === key && e.pin !== null && e.pin !== undefined);
      const nowPinned = keys.includes(key);
      if (!wasPinned && !nowPinned) { render(); return; }   // moved between date groups: nothing to remember
      savePins(keys).then(() => { if (nowPinned && !wasPinned) toast("Pinned to Home"); });
    },
  });
}
async function loadHistory(isRetry) {
  try {
    const data = await (await fetch("/api/history")).json();
    allEntries = data.entries || [];
  } catch (err) {
    statusEl.textContent = `Couldn't reach the server: ${err}`;
    return;
  }
  render();
  // Covers are cached in the background the first time; pick them up a moment later.
  clearTimeout(refetchTimer);
  if (!isRetry && allEntries.slice(0, 40).some((e) => !e.cover)) refetchTimer = setTimeout(() => loadHistory(true), 4000);
}

function dayLabel(ts) {
  if (!ts) return "Earlier";
  const d = new Date(ts * 1000);
  const startOf = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(new Date()) - startOf(d)) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return `${days} days ago`;
  return d.toLocaleDateString(undefined, { month: "long", day: "numeric", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
}

function render() {
  const q = filterEl.value.trim().toLowerCase();
  visibleEntries = allEntries.filter((e) => !q || (e.title || "").toLowerCase().includes(q) || (e.site_name || "").toLowerCase().includes(q));
  const valid = new Set(allEntries.map(keyOf));
  for (const k of [...selected]) if (!valid.has(k)) selected.delete(k);
  listEl.innerHTML = "";
  menuWrap.hidden = allEntries.length === 0;
  statusEl.className = "hint";
  statusEl.textContent = "";
  if (allEntries.length === 0) {
    showEmptyState(statusEl, "history", "Nothing on Home yet", "Titles you open will show up here.");
    updateSelectionUi();
    return;
  }
  if (visibleEntries.length === 0) {
    statusEl.textContent = "Nothing matches your search.";
    updateSelectionUi();
    return;
  }
  // Pinned titles (dragged there by hand) sit in their own section at the top, in the order you set.
  const pinnedEntries = visibleEntries.filter((e) => e.pin !== null && e.pin !== undefined).sort((a, b) => a.pin - b.pin);
  const pinWrap = document.createElement("section");
  pinWrap.className = "history-pinned";
  const pinHead = document.createElement("h2");
  pinHead.className = "history-day";
  pinHead.textContent = "Pinned";
  const pinGrid = document.createElement("div");
  pinGrid.className = "tile-grid history-grid history-pinned-grid";
  pinnedEntries.forEach((entry) => pinGrid.appendChild(buildCard(entry)));
  const slot = document.createElement("div");           // only visible while dragging, so a first pin has somewhere to land
  slot.className = "history-pin-slot";
  slot.setAttribute("data-no-drag", "");
  slot.textContent = "Drop here to pin";
  pinGrid.appendChild(slot);
  pinWrap.append(pinHead, pinGrid);
  listEl.appendChild(pinWrap);

  let group = null, grid = null;
  for (const entry of visibleEntries) {
    if (entry.pin !== null && entry.pin !== undefined) continue;
    const label = dayLabel(entry.ts);
    if (label !== group) {
      group = label;
      const h = document.createElement("h2");
      h.className = "history-day";
      h.textContent = label;
      grid = document.createElement("div");
      grid.className = "tile-grid history-grid";
      listEl.append(h, grid);
    }
    grid.appendChild(buildCard(entry));
  }
  updateSelectionUi();
}

function buildCard(entry) {
  const key = keyOf(entry);
  const card = document.createElement("a");
  card.className = "card history-card";
  card.dataset.key = key;
  card.href =
    `/manga?site=${encodeURIComponent(entry.site)}&url=${encodeURIComponent(entry.manga_url)}` +
    `&title=${encodeURIComponent(entry.title)}&thumbnail=${encodeURIComponent(entry.thumbnail || "")}`;
  const cover = document.createElement("div");
  cover.className = "card-cover";
  const sources = [entry.cover, entry.thumbnail].filter(Boolean);
  const placeholder = () => {
    cover.textContent = "";
    const t = document.createElement("span");
    t.className = "card-cover-title";
    t.textContent = entry.title;
    cover.appendChild(t);
  };
  const tryNext = (i) => {
    if (i >= sources.length) { placeholder(); return; }
    const img = document.createElement("img");
    img.alt = "";
    img.loading = "lazy";
    img.referrerPolicy = "no-referrer";
    img.onerror = () => { img.remove(); tryNext(i + 1); };
    img.src = sources[i];
    cover.appendChild(img);
  };
  tryNext(0);
  const check = document.createElement("span");
  check.className = "history-check";
  check.innerHTML = svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>', 18);
  cover.appendChild(check);
  const pct = Math.max(0, Math.min(100, Math.round(entry.progress || 0)));
  const ring = document.createElement("span");
  ring.className = "history-pct";
  ring.style.setProperty("--p", pct);
  ring.dataset.len = String(String(pct).length);
  ring.innerHTML = `<span>${pct}%</span>`;
  cover.appendChild(ring);
  const title = document.createElement("div");
  title.className = "card-title";
  title.textContent = entry.title;
  card.append(cover, title);

  // Pinned titles show a pin; tapping it unpins (the title returns to its place by date).
  if (entry.pin !== null && entry.pin !== undefined) {
    const pin = document.createElement("span");
    pin.className = "source-tile-pin";
    pin.setAttribute("role", "button");
    pin.setAttribute("data-no-drag", "");
    pin.tabIndex = 0;
    pin.title = "Pinned. Tap to unpin";
    pin.setAttribute("aria-label", `Unpin ${entry.title}`);
    pin.innerHTML = '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M16 3l5 5-2 1-3 3 .5 4-1.5 1.5L11 12l-6 6-1-1 6-6-4.5-4.5L7 5l4 .5 3-3z"/></svg>';
    const unpin = (ev) => {
      ev.preventDefault(); ev.stopPropagation();
      savePins(allEntries.filter((x) => x.pin !== null && x.pin !== undefined && keyOf(x) !== key).sort((a, b) => a.pin - b.pin).map(keyOf))
        .then(() => toast("Unpinned"));
    };
    pin.addEventListener("click", unpin);
    pin.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") unpin(ev); });
    cover.appendChild(pin);
  }
  // Long-press (touch / mouse) or right-click starts selecting; once selecting, a tap toggles.
  let timer = null, longPressed = false, sx = 0, sy = 0;
  const toggle = () => {
    if (selected.has(key)) selected.delete(key); else selected.add(key);
    updateSelectionUi();
  };
  card.addEventListener("pointerdown", (e) => {
    if (e.button > 0) return;
    longPressed = false; sx = e.clientX; sy = e.clientY;
    clearTimeout(timer);
    timer = setTimeout(() => { longPressed = true; toggle(); if (navigator.vibrate) navigator.vibrate(15); }, 450);
  });
  const cancel = () => clearTimeout(timer);
  card.addEventListener("pointerup", cancel);
  card.addEventListener("pointerleave", cancel);
  card.addEventListener("pointercancel", cancel);
  card.addEventListener("pointermove", (e) => { if (Math.abs(e.clientX - sx) > 10 || Math.abs(e.clientY - sy) > 10) cancel(); });
  card.addEventListener("contextmenu", (e) => { e.preventDefault(); if (!longPressed) toggle(); });
  card.addEventListener("click", (e) => {
    if (longPressed) { e.preventDefault(); longPressed = false; return; }
    if (selected.size > 0) { e.preventDefault(); toggle(); }
  });
  card.addEventListener("dragstart", (e) => e.preventDefault());
  return card;
}

/* ---- Clear dialog: how far back, and whether favorites survive ---- */
clearBtn.addEventListener("click", () => {
  closeMenu();
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.innerHTML =
    `<div class="modal-panel" role="dialog" aria-modal="true">` +
    `<h2 class="modal-title">Clear Home</h2>` +
    `<label class="modal-radio-row"><input type="radio" name="hclear" value="2h" /><span class="modal-radio-text"><span class="modal-radio-main">Last 2 hours</span></span></label>` +
    `<label class="modal-radio-row"><input type="radio" name="hclear" value="today" /><span class="modal-radio-text"><span class="modal-radio-main">Today</span></span></label>` +
    `<label class="modal-radio-row"><input type="radio" name="hclear" value="all" checked /><span class="modal-radio-text"><span class="modal-radio-main">Everything</span></span></label>` +
    `<div class="modal-toggle-row"><span>Keep favorites</span><label class="switch"><input type="checkbox" id="hclear-keep" checked /><span class="switch-track"></span></label></div>` +
    `<div class="modal-actions"><button type="button" class="btn btn--ghost" data-x="cancel">Cancel</button><button type="button" class="btn btn--primary" data-x="ok">Clear</button></div>` +
    `</div>`;
  document.body.appendChild(overlay);
  const close = () => overlay.remove();
  overlay.addEventListener("click", async (e) => {
    if (e.target === overlay || e.target.dataset.x === "cancel") return close();
    if (e.target.dataset.x !== "ok") return;
    const range = overlay.querySelector('input[name="hclear"]:checked').value;
    const keepFav = overlay.querySelector("#hclear-keep").checked;
    close();
    const now = Date.now() / 1000;
    const midnight = new Date(); midnight.setHours(0, 0, 0, 0);
    const since = range === "2h" ? now - 7200 : range === "today" ? midnight.getTime() / 1000 : 0;
    let favKeys = new Set();
    if (keepFav) {
      try { favKeys = new Set(((await (await fetch("/api/favorites")).json()).entries || []).map((f) => `${f.site}|${f.manga_url}`)); } catch (err) { /* keep none */ }
    }
    const doomed = allEntries.filter((en) => (!since || (en.ts || 0) >= since) && !favKeys.has(keyOf(en)));
    if (!doomed.length) { toast("Nothing to clear"); return; }
    await post({ remove_many: doomed.map((en) => ({ site: en.site, manga_url: en.manga_url })) });
    toast(`Cleared ${doomed.length} from Home`);
    loadHistory();
  });
});

