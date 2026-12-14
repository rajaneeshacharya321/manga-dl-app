/*
 * Settings > Site rankings. Shows every ACTIVE site in its real current order
 * (the same order search uses, from /api/site-prefs) and lets you pin a site
 * to a fixed rank. Pinned sites hold their slot; every other site keeps
 * filling the remaining slots in automatic (health-based) order. All the
 * ordering logic lives on the server (site_prefs.build_plan) -- this page
 * only asks for pins and re-renders what the server says the order is.
 */
const listEl = document.getElementById("rank-list");
const searchEl = document.getElementById("rank-search");
const summaryEl = document.getElementById("rank-summary");
const clearBtn = document.getElementById("clear-pins-btn");
const chips = document.querySelectorAll(".chip");

let ranking = [];
let filter = "all";
let query = "";

load();

async function load(focusId) {
  try {
    const res = await fetch("/api/site-prefs");
    ranking = (await res.json()).ranking || [];
  } catch (err) {
    listEl.innerHTML = '<li class="hint">Couldn\'t load sites -- is the server reachable?</li>';
    return;
  }
  render(focusId);
}

function render(focusId) {
  const pinnedCount = ranking.filter((s) => s.pinned).length;
  const autoCount = ranking.filter((s) => s.auto).length;
  const deadCount = ranking.filter(isDead).length;
  summaryEl.textContent =
    `${ranking.length} sites · ${pinnedCount} pinned · ${autoCount} searched automatically` +
    (deadCount ? ` · ${deadCount} not working` : "");
  clearBtn.hidden = pinnedCount === 0;

  const q = query.trim().toLowerCase();
  const rows = ranking.filter((s) =>
    matchesQuery(s, q) &&
    (filter === "all" || (filter === "pinned" && s.pinned) || (filter === "auto" && s.auto) ||
     (filter === "dead" && isDead(s))));

  listEl.innerHTML = "";
  if (rows.length === 0) {
    listEl.innerHTML = `<li class="hint">${ranking.length === 0
      ? "No active sites. Restore some in Removed sites."
      : "Nothing matches."}</li>`;
    return;
  }

  // The cut-off marker only makes sense when the list is the full, in-order one.
  let lastAuto = -1;
  ranking.forEach((s, i) => { if (s.auto) lastAuto = i; });
  const showDivider = filter === "all" && !q && lastAuto >= 0 && lastAuto < ranking.length - 1;

  // Not-working sites sit at the very bottom (the server's automatic order
  // already puts unreachable sites last); the first unpinned one starts a
  // labelled section with a one-tap "remove them all".
  const firstDead = ranking.find((s) => isDead(s) && !s.pinned);
  const showDeadHeader = (filter === "all" || filter === "dead") && !q && firstDead;

  for (const site of rows) {
    if (showDeadHeader && site.id === firstDead.id) listEl.appendChild(buildDeadHeader());
    listEl.appendChild(buildRow(site));
    if (showDivider && site.rank === lastAuto + 1) {
      const d = document.createElement("li");
      d.className = "auto-divider";
      d.textContent = "Below this line: only searched with \u201CSearch more sites\u201D";
      listEl.appendChild(d);
    }
  }

  if (focusId) {
    const el = listEl.querySelector(`[data-id="${CSS.escape(focusId)}"]`);
    if (el) {
      el.scrollIntoView({ block: "center", behavior: "smooth" });
      el.classList.add("site-item--flash");
    }
  }
}

// "Not working" = couldn't be reached (the "Unreachable" badge). "No matches"
// sites are NOT included -- they work, that query just wasn't in their catalog.
function isDead(site) {
  return site.status === "broken";
}

function buildDeadHeader() {
  const dead = ranking.filter((s) => isDead(s) && !s.pinned);
  const li = document.createElement("li");
  li.className = "auto-divider auto-divider--dead";
  const label = document.createElement("span");
  label.textContent = `Not working \u00B7 ${dead.length} unreachable`;
  li.appendChild(label);
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn btn--danger btn--sm";
  btn.textContent = `Remove all ${dead.length}`;
  btn.addEventListener("click", () => {
    if (confirm(`Remove ${dead.length} unreachable site${dead.length === 1 ? "" : "s"}?\n\nThey're only hidden -- restore them any time in Removed sites.`)) {
      removeSites(dead.map((s) => s.id), `${dead.length} unreachable site${dead.length === 1 ? "" : "s"}`);
    }
  });
  li.appendChild(btn);
  return li;
}

async function removeSites(ids, label) {
  const r = await postJSON("/api/site-prefs/hide", { ids });
  if (!r.ok) {
    showToast(r.data.error || "Couldn't remove that.");
    return;
  }
  await load();
  showToast(`Removed ${label}`, "Undo", async () => {
    await postJSON("/api/site-prefs/restore", { ids });
    load();
  });
}

function buildRow(site) {
  const li = document.createElement("li");
  li.className = "site-item" + (site.pinned ? " site-item--pinned" : "") + (isDead(site) ? " site-item--dead" : "");
  li.dataset.id = site.id;

  const num = document.createElement("span");
  num.className = "rank-num";
  num.textContent = site.rank;
  li.appendChild(num);
  li.appendChild(siteLogo(site));

  const main = document.createElement("div");
  main.className = "site-item-main";
  const name = document.createElement("strong");
  name.className = "site-item-name";
  name.textContent = site.name;
  const meta = document.createElement("div");
  meta.className = "site-item-meta";
  const dom = document.createElement("span");
  dom.textContent = site.domain || site.id;
  meta.appendChild(dom);
  meta.appendChild(statusBadge(site.login_required ? "login_required" : site.status));
  if (site.pinned) {
    const p = document.createElement("span");
    p.className = "pin-pill";
    p.textContent = "\uD83D\uDCCC Pinned";
    meta.appendChild(p);
  } else if (!site.auto) {
    const m = document.createElement("span");
    m.className = "status-badge status-badge--idle";
    m.textContent = "Search-more only";
    meta.appendChild(m);
  }
  main.appendChild(name);
  main.appendChild(meta);
  li.appendChild(main);

  const edit = document.createElement("div");
  edit.className = "rank-edit";
  const input = document.createElement("input");
  input.type = "number";
  input.min = "1";
  input.max = String(ranking.length);
  input.inputMode = "numeric";
  input.className = "rank-input";
  input.placeholder = "Rank";
  input.setAttribute("aria-label", `Pin ${site.name} to rank`);
  const pinBtn = document.createElement("button");
  pinBtn.type = "button";
  pinBtn.className = "btn btn--ghost btn--sm";
  pinBtn.textContent = site.pinned ? "Move" : "Pin";
  const submit = () => pin(site, input.value);
  pinBtn.addEventListener("click", submit);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  edit.appendChild(input);
  edit.appendChild(pinBtn);
  if (site.pinned) {
    const un = document.createElement("button");
    un.type = "button";
    un.className = "btn btn--ghost btn--sm";
    un.title = "Back to automatic ranking";
    un.textContent = "Unpin";
    un.addEventListener("click", async () => {
      await postJSON("/api/site-prefs/unpin", { id: site.id });
      showToast(`${site.name} is back on automatic ranking`);
      load(site.id);
    });
    edit.appendChild(un);
  }
  const rm = document.createElement("button");
  rm.type = "button";
  rm.className = "btn btn--danger btn--sm";
  rm.title = "Hide this site (restore it any time in Removed sites)";
  rm.textContent = "Remove";
  rm.addEventListener("click", () => removeSites([site.id], site.name));
  edit.appendChild(rm);
  li.appendChild(edit);
  return li;
}

async function pin(site, raw, replace = false) {
  const n = parseInt(raw, 10);
  if (!n || n < 1) {
    showToast("Type a rank of 1 or higher first.");
    return;
  }
  const r = await postJSON("/api/site-prefs/pin", { id: site.id, rank: n, replace });
  if (r.status === 409) {
    const other = r.data.conflict_name || "another site";
    if (confirm(`Rank ${n} is already pinned to ${other}.\n\nReplace it? ${other} goes back to automatic ranking.`)) {
      return pin(site, n, true);
    }
    return;
  }
  if (!r.ok) {
    showToast(r.data.error || "Couldn't pin that site.");
    return;
  }
  showToast(`${site.name} pinned to rank ${r.data.rank}` + (r.data.rank !== n ? " (the last spot)" : ""));
  load(site.id);
}

searchEl.addEventListener("input", () => { query = searchEl.value; render(); });
chips.forEach((c) => c.addEventListener("click", () => {
  filter = c.dataset.filter;
  chips.forEach((x) => x.classList.toggle("chip--active", x === c));
  render();
}));
clearBtn.addEventListener("click", async () => {
  if (!confirm("Remove every pin? All sites go back to automatic ranking.")) return;
  await postJSON("/api/site-prefs/unpin", { all: true });
  showToast("All pins cleared");
  load();
});
