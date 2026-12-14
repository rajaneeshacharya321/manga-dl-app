/*
 * Settings > Removed sites. Lists sites hidden from the Explore page. Restore
 * puts them back in their normal ranked spot. "Remove permanently" is only
 * offered here (never on the Explore page) so it always takes a deliberate
 * second step after hiding.
 */
const listEl = document.getElementById("removed-list");
const searchEl = document.getElementById("removed-search");
const summaryEl = document.getElementById("removed-summary");
const deletedNote = document.getElementById("deleted-note");
const selectAllBtn = document.getElementById("removed-select-all");
const bar = document.getElementById("removed-bar");
const barCount = document.getElementById("removed-bar-count");
const restoreBtn = document.getElementById("restore-btn");
const deleteBtn = document.getElementById("delete-btn");

let hidden = [];
let deletedCount = 0;
const selected = new Set();

load();

async function load() {
  try {
    const d = await (await fetch("/api/site-prefs")).json();
    hidden = d.hidden || [];
    deletedCount = d.deleted_count || 0;
  } catch (err) {
    listEl.innerHTML = '<li class="hint">Couldn\'t load sites -- is the server reachable?</li>';
    return;
  }
  for (const id of [...selected]) if (!hidden.some((s) => s.id === id)) selected.delete(id);
  render();
}

function filtered() {
  const q = searchEl.value.trim().toLowerCase();
  return hidden.filter((s) => matchesQuery(s, q));
}

function render() {
  const rows = filtered();
  summaryEl.textContent = hidden.length
    ? `${hidden.length} removed site${hidden.length === 1 ? "" : "s"}`
    : "";
  deletedNote.hidden = deletedCount === 0;
  deletedNote.textContent = `${deletedCount} site${deletedCount === 1 ? "" : "s"} permanently removed (not shown here).`;

  listEl.innerHTML = "";
  if (rows.length === 0) {
    listEl.innerHTML = `<li class="hint">${hidden.length === 0
      ? "Nothing removed. Use Edit on the Explore page to hide sites you don't use."
      : "Nothing matches that search."}</li>`;
  }
  for (const site of rows) listEl.appendChild(buildRow(site));
  updateBar();
}

function buildRow(site) {
  const li = document.createElement("li");
  li.className = "site-item site-item--selectable" + (selected.has(site.id) ? " site-item--selected" : "");

  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.className = "site-check";
  cb.checked = selected.has(site.id);
  cb.setAttribute("aria-label", `Select ${site.name}`);
  cb.addEventListener("change", () => {
    if (cb.checked) selected.add(site.id); else selected.delete(site.id);
    li.classList.toggle("site-item--selected", cb.checked);
    updateBar();
  });
  li.appendChild(cb);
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
  main.appendChild(name);
  main.appendChild(meta);
  li.appendChild(main);

  const one = document.createElement("button");
  one.type = "button";
  one.className = "btn btn--ghost btn--sm";
  one.textContent = "Restore";
  one.addEventListener("click", () => act("restore", [site.id]));
  li.appendChild(one);

  // Tapping the row body toggles the checkbox (bigger target on a phone).
  main.addEventListener("click", () => cb.click());
  return li;
}

function updateBar() {
  const n = selected.size;
  bar.hidden = n === 0;
  document.body.classList.toggle("is-editing", n > 0);
  barCount.textContent = `${n} selected`;
  restoreBtn.textContent = n ? `Restore ${n}` : "Restore";
  deleteBtn.textContent = "Remove permanently";
  const rows = filtered();
  selectAllBtn.textContent = rows.length && rows.every((s) => selected.has(s.id)) ? "Clear" : "Select all";
  selectAllBtn.disabled = rows.length === 0;
}

async function act(kind, ids) {
  if (!ids.length) return;
  const r = await postJSON(`/api/site-prefs/${kind}`, { ids });
  if (!r.ok) {
    showToast(r.data.error || "That didn't work.");
    return;
  }
  ids.forEach((id) => selected.delete(id));
  const n = r.data.changed ?? ids.length;
  showToast(kind === "restore"
    ? `Restored ${n} site${n === 1 ? "" : "s"}`
    : `Permanently removed ${n} site${n === 1 ? "" : "s"}`);
  load();
}

searchEl.addEventListener("input", render);
selectAllBtn.addEventListener("click", () => {
  const rows = filtered();
  const all = rows.every((s) => selected.has(s.id));
  rows.forEach((s) => (all ? selected.delete(s.id) : selected.add(s.id)));
  render();
});
restoreBtn.addEventListener("click", () => act("restore", [...selected]));
deleteBtn.addEventListener("click", () => {
  const n = selected.size;
  if (!n) return;
  if (confirm(`Permanently remove ${n} site${n === 1 ? "" : "s"}?\n\nThey won't be searched and can't be restored from the app. Your downloads and favourites from them stay untouched.`)) {
    act("delete", [...selected]);
  }
});
