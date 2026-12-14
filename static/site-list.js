/* Shared by the two site-management pages (rankings, removed sites). */
const STATUS_LABELS = {
  ok_content: ["Proven", "ok"], ok: ["Working", "ok"], untried: ["Untried", "idle"],
  empty: ["No matches", "warn"], broken: ["Unreachable", "bad"],
  login_required: ["Login required", "warn"],
};

function siteLogo(site) {
  const logo = document.createElement("span");
  logo.className = "site-item-logo";
  logo.textContent = (site.name || site.id || "?").trim().charAt(0).toUpperCase();
  logo.style.background = site.color || "#4a4460";
  if (site.domain) {
    const img = document.createElement("img");
    img.src = `/api/site-icon?domain=${encodeURIComponent(site.domain)}`;
    img.alt = "";
    img.loading = "lazy";
    img.className = "source-tile-logo-img";
    img.onerror = () => img.remove();
    logo.appendChild(img);
  }
  return logo;
}

function statusBadge(status) {
  const [label, tone] = STATUS_LABELS[status] || STATUS_LABELS.untried;
  const b = document.createElement("span");
  b.className = `status-badge status-badge--${tone}`;
  b.textContent = label;
  return b;
}

async function postJSON(url, body) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await res.json(); } catch (e) { /* empty body */ }
  return { ok: res.ok, status: res.status, data };
}

function matchesQuery(site, q) {
  return !q || `${site.name} ${site.domain || ""} ${site.id}`.toLowerCase().includes(q);
}

let _toastTimer = null;
function showToast(text, actionLabel, onAction) {
  const el = document.getElementById("toast");
  if (!el) return;
  el.innerHTML = "";
  const span = document.createElement("span");
  span.textContent = text;
  el.appendChild(span);
  if (actionLabel) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "toast-action";
    b.textContent = actionLabel;
    b.addEventListener("click", () => { el.hidden = true; onAction(); });
    el.appendChild(b);
  }
  el.hidden = false;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => { el.hidden = true; }, actionLabel ? 8000 : 4500);
}
