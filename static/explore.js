/*
 * The /explore page. Two jobs:
 *   1. A search box that hands off to the existing cross-site search page
 *      (now at /search, since Explore itself became the homepage) --
 *      Explore doesn't duplicate that search logic, it just prefills it
 *      via a query param.
 *   2. A grid of source tiles from /api/sites -- tapping one goes to
 *      /source?site=<id>, which shows that source's own home feed plus a
 *      search box scoped to just that site (see source.js).
 *
 * Source logos: each tile asks this app's own /api/site-icon route for the
 * site's favicon. The server fetches it once from Google's public favicon
 * service, caches it on disk, and serves it same-origin (so the browser
 * never talks to Google directly -- no third-party cookies/requests). If
 * that image is missing or fails to
 * load for any reason (offline, service down, domain typo), the tile falls
 * back to a colored initial -- same "always have a fallback, never a
 * broken image" approach the existing card-cover-title fallback already
 * uses on search-result cards.
 */

const form = document.getElementById("explore-search-form");
const input = document.getElementById("explore-search-input");
const grid = document.getElementById("source-grid");
const countEl = document.getElementById("sources-count");
const tileTemplate = document.getElementById("source-tile-template").firstElementChild;

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const q = input.value.trim();
  if (!q) return;
  location.href = `/search?q=${encodeURIComponent(q)}`;
});

const editBtn = document.getElementById("edit-sources-btn");
const editTools = document.getElementById("edit-tools");
const editFilter = document.getElementById("edit-filter");
const editBar = document.getElementById("edit-bar");
const editBarCount = document.getElementById("edit-bar-count");
const editSelectAll = document.getElementById("edit-select-all");
const editRemove = document.getElementById("edit-remove");
const editDone = document.getElementById("edit-done");
const toastEl = document.getElementById("toast");

let allSites = [];
let editing = false;
const selected = new Set();
let toastTimer = null;

loadSources();

async function loadSources() {
  let sites;
  try {
    const res = await fetch("/api/sites");
    sites = await res.json();
  } catch (err) {
    grid.innerHTML = '<p class="hint">Couldn\'t load sources -- is the server reachable?</p>';
    return;
  }

  allSites = sites;
  renderGrid();
}

function renderGrid() {
  countEl.textContent = `${allSites.length} site${allSites.length === 1 ? "" : "s"}`;
  const q = editing ? editFilter.value.trim().toLowerCase() : "";
  grid.innerHTML = "";
  let shown = 0;
  for (const site of allSites) {
    if (q && !`${site.name} ${site.domain || ""}`.toLowerCase().includes(q)) continue;
    grid.appendChild(buildSourceTile(site));
    shown++;
  }
  if (shown === 0) {
    grid.innerHTML = `<p class="hint">${allSites.length === 0
      ? "No sources enabled. Restore some in Settings \u203A Removed sites."
      : "No sources match that filter."}</p>`;
  }
  updateEditBar();
}

// ---------------------------------------------------------------- edit mode
function setEditing(on) {
  editing = on;
  selected.clear();
  editBtn.classList.toggle("edit-pill--active", on);
  editBtn.setAttribute("aria-pressed", String(on));
  editBtn.querySelector("span").textContent = on ? "Cancel" : "Edit";
  editTools.hidden = !on;
  document.getElementById("reorder-hint").hidden = on;
  editBar.hidden = !on;
  document.body.classList.toggle("is-editing", on);
  editFilter.value = "";
  renderGrid();
}

function visibleSites() {
  const q = editFilter.value.trim().toLowerCase();
  return allSites.filter((s) => !q || `${s.name} ${s.domain || ""}`.toLowerCase().includes(q));
}

function updateEditBar() {
  const n = selected.size;
  editBarCount.textContent = `${n} selected`;
  editRemove.disabled = n === 0;
  editRemove.textContent = n ? `Remove ${n}` : "Remove";
  const vis = visibleSites();
  const allSel = vis.length > 0 && vis.every((s) => selected.has(s.id));
  editSelectAll.textContent = allSel ? "Clear" : "Select all";
}

editBtn.addEventListener("click", () => setEditing(!editing));
editDone.addEventListener("click", () => setEditing(false));
editFilter.addEventListener("input", renderGrid);
editSelectAll.addEventListener("click", () => {
  const vis = visibleSites();
  const allSel = vis.length > 0 && vis.every((s) => selected.has(s.id));
  vis.forEach((s) => (allSel ? selected.delete(s.id) : selected.add(s.id)));
  renderGrid();
});

editRemove.addEventListener("click", async () => {
  const ids = [...selected];
  if (!ids.length) return;
  editRemove.disabled = true;
  try {
    const res = await fetch("/api/site-prefs/hide", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ids }),
    });
    if (!res.ok) throw new Error((await res.json()).error || `server returned ${res.status}`);
    allSites = allSites.filter((s) => !selected.has(s.id));
    setEditing(false);
    showToast(`Removed ${ids.length} source${ids.length === 1 ? "" : "s"}`, "Undo", async () => {
      await fetch("/api/site-prefs/restore", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      loadSources(); // refetch: restored sites return to their proper ranked spot
    });
  } catch (err) {
    showToast(`Couldn't remove: ${err.message || err}`);
    editRemove.disabled = false;
  }
});

function showToast(text, actionLabel, onAction) {
  clearTimeout(toastTimer);
  toastEl.innerHTML = "";
  const span = document.createElement("span");
  span.textContent = text;
  toastEl.appendChild(span);
  if (actionLabel) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "toast-action";
    b.textContent = actionLabel;
    b.addEventListener("click", () => { toastEl.hidden = true; onAction(); });
    toastEl.appendChild(b);
  }
  toastEl.hidden = false;
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 7000);
}

function buildSourceTile(site) {
  const tile = tileTemplate.cloneNode(true);
  tile.hidden = false;
  tile.href = `/source?site=${encodeURIComponent(site.id)}`;
  if (editing) {
    // In edit mode a tap selects instead of navigating.
    tile.classList.add("source-tile--selectable");
    tile.classList.toggle("source-tile--selected", selected.has(site.id));
    tile.removeAttribute("href");
    tile.setAttribute("role", "checkbox");
    tile.setAttribute("aria-checked", String(selected.has(site.id)));
    tile.tabIndex = 0;
    const toggle = () => {
      if (selected.has(site.id)) selected.delete(site.id); else selected.add(site.id);
      tile.classList.toggle("source-tile--selected", selected.has(site.id));
      tile.setAttribute("aria-checked", String(selected.has(site.id)));
      updateEditBar();
    };
    tile.addEventListener("click", toggle);
    tile.addEventListener("keydown", (e) => {
      if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(); }
    });
    const badge = document.createElement("span");
    badge.className = "source-tile-check";
    badge.textContent = "\u2713";
    tile.appendChild(badge);
  }

  const logo = tile.querySelector(".source-tile-logo");
  const initial = (site.name || site.id || "?").trim().charAt(0).toUpperCase();
  logo.textContent = initial;
  logo.style.background = site.color || "#4a4460";

  if (site.domain) {
    const img = document.createElement("img");
    img.src = `/api/site-icon?domain=${encodeURIComponent(site.domain)}`;
    img.alt = "";
    img.loading = "lazy";
    img.className = "source-tile-logo-img";
    img.onerror = () => img.remove(); // leaves the colored-initial fallback showing underneath
    logo.appendChild(img);
  }

  tile.querySelector(".source-tile-name").textContent = site.name || site.id;
  tile.dataset.siteId = site.id;
  tile.draggable = false;

  // A pinned source shows a pin; tapping it unpins (the source stays where it is until the next launch).
  if (site.pinned && !editing) {
    const pin = document.createElement("span");
    pin.className = "source-tile-pin";
    pin.setAttribute("role", "button");
    pin.setAttribute("data-no-drag", "");
    pin.tabIndex = 0;
    pin.title = "Pinned here. Tap to unpin";
    pin.setAttribute("aria-label", `Unpin ${site.name || site.id}`);
    pin.innerHTML = '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M16 3l5 5-2 1-3 3 .5 4-1.5 1.5L11 12l-6 6-1-1 6-6-4.5-4.5L7 5l4 .5 3-3z"/></svg>';
    const unpin = (ev) => { ev.preventDefault(); ev.stopPropagation(); unpinSite(site.id, site.name || site.id); };
    pin.addEventListener("click", unpin);
    pin.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") unpin(ev); });
    tile.appendChild(pin);
  }
  return tile;
}

// ------------------------------------------------------- hold + drag to reorder
// Dropping a source on a new spot pins it there (POST /api/site-prefs/move); whatever sat in that spot moves down one.
// Unpinning keeps it in place for the rest of this launch, then health ranking takes over again.
enableReorder({
  container: grid,
  itemSelector: ".source-tile",
  enabled: () => !editing,
  onDrop: async ({ item, to }) => {
    const id = item.dataset.siteId;
    const site = allSites.find((s) => s.id === id);
    const name = (site && site.name) || id;
    try {
      const res = await fetch("/api/site-prefs/move", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id, rank: to + 1 }),
      });
      if (!res.ok) throw new Error((await res.json()).error || `server returned ${res.status}`);
    } catch (err) {
      showToast(`Couldn't move ${name}: ${err.message || err}`);
      loadSources();
      return;
    }
    await loadSources();   // refetch so the grid shows the server's real order, with the pin
    showToast(`${name} pinned at ${to + 1}`, "Unpin", () => unpinSite(id, name, true));
  },
});

async function unpinSite(id, name, quiet) {
  try {
    const res = await fetch("/api/site-prefs/unpin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id }),
    });
    if (!res.ok) throw new Error(`server returned ${res.status}`);
  } catch (err) {
    showToast(`Couldn't unpin ${name}: ${err.message || err}`);
    return;
  }
  await loadSources();
  if (!quiet) showToast(`${name} unpinned. It stays here until the app restarts.`);
}
