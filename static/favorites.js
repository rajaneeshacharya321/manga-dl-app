/*
 * The /favorites page -- a Kotatsu-style "starred" library, independent
 * of the Downloads page (which only shows manga you've actually
 * downloaded chapters of). Backed by /api/favorites, a flat JSON list
 * kept in the app's config dir (see FAVORITES_PATH in server.py), keyed
 * by (site, manga_url) -- so a title can be favorited before you've ever
 * downloaded a single chapter of it.
 */

const listEl = document.getElementById("favorites-list");
const statusEl = document.getElementById("favorites-status");
const entryTemplate = document.getElementById("favorite-entry-template").firstElementChild;

const PIN_SCOPE = "favorites";
const favKey = (entry) => `${entry.site}|${entry.manga_url}`;
let pinsAttached = false;

loadFavorites();

async function loadFavorites() {
  let data;
  try {
    const res = await fetch("/api/favorites");
    data = await res.json();
  } catch (err) {
    statusEl.textContent = `Couldn't reach the server: ${err}`;
    return;
  }

  // Hold + drag: pinned favourites sit first, in the order you set (pins.js, reorder.js).
  if (window.PinList) await PinList.load(PIN_SCOPE);
  let entries = data.entries || [];
  if (window.PinList) entries = PinList.sort(PIN_SCOPE, entries, favKey);
  if (window.PinList && !pinsAttached) {
    pinsAttached = true;
    PinList.attach({ scope: PIN_SCOPE, container: listEl, itemSelector: ".pin-item", keyOf: (el) => el.dataset.key, onChange: loadFavorites });
  }
  listEl.innerHTML = "";
  if (entries.length === 0) {
    showEmptyState(statusEl, "favorites", "No favorites yet", "Open a title and tap \u201cFavorite this\u201d to keep it here.");
    return;
  }

  statusEl.className = "hint";
  statusEl.textContent = `${entries.length} title${entries.length === 1 ? "" : "s"}`;
  for (const entry of entries) {
    listEl.appendChild(buildEntryRow(entry));
  }
}

function buildEntryRow(entry) {
  const row = entryTemplate.cloneNode(true);
  row.hidden = false;
  row.classList.add("pin-item");
  row.dataset.key = favKey(entry);
  const pinBadge = window.PinList ? PinList.badge(PIN_SCOPE, favKey(entry), loadFavorites) : null;
  if (pinBadge) row.appendChild(pinBadge);

  const link = row.querySelector(".download-entry-link");
  const titleEl = row.querySelector(".download-entry-title");
  const metaEl = row.querySelector(".download-entry-meta");
  const coverTitleEl = row.querySelector(".card-cover-title");
  const coverEl = row.querySelector(".download-entry-cover");
  const removeBtn = row.querySelector(".favorite-entry-remove-btn");
  removeBtn.setAttribute("data-no-drag", "");

  titleEl.textContent = entry.title;
  coverTitleEl.textContent = entry.title;
  metaEl.textContent = entry.site ? siteNameFor(entry.site) : "";

  if (entry.thumbnail) {
    const img = document.createElement("img");
    img.alt = "";
    img.loading = "lazy";
    img.src = entry.thumbnail;
    img.onerror = () => img.remove();
    coverEl.textContent = "";
    coverEl.appendChild(img);
  }

  link.href =
    `/manga?site=${encodeURIComponent(entry.site)}` +
    `&url=${encodeURIComponent(entry.manga_url)}` +
    `&title=${encodeURIComponent(entry.title)}` +
    `&thumbnail=${encodeURIComponent(entry.thumbnail || "")}`;

  removeBtn.addEventListener("click", async () => {
    removeBtn.disabled = true;
    try {
      const res = await fetch("/api/favorites/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site: entry.site, manga_url: entry.manga_url }),
      });
      if (!res.ok) throw new Error(`server returned ${res.status}`);
      row.remove();
      if (!listEl.children.length) {
        showEmptyState(statusEl, "favorites", "No favorites yet", "Open a title and tap \u201cFavorite this\u201d to keep it here.");
      }
    } catch (err) {
      removeBtn.disabled = false;
      removeBtn.title = `Couldn't remove: ${err.message || err}`;
    }
  });

  return row;
}

function siteNameFor(id) {
  const names = {
    manhwatop: "ManhwaTop",
    mangatop: "MangaTop",
    asurascans: "AsuraScans",
    hentai20: "hentai20",
  };
  return names[id] || id;
}
