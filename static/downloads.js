/*
 * The /downloads page -- a library view built purely by scanning the
 * on-disk .cbz cache (this app has never kept a database). /api/downloads
 * returns that scan instantly (title/cover/chapter-count/size/last-known-
 * total, all disk reads) -- so this page works fully offline. Each row
 * then fires its own /api/chapters call to try to refresh the total with
 * a LIVE count; if that fails (no connection, site down) the row just
 * keeps showing the last-known total from the disk scan, marked as an
 * estimate, instead of erroring or showing nothing.
 */

const listEl = document.getElementById("downloads-list");
const statusEl = document.getElementById("downloads-status");
const entryTemplate = document.getElementById("download-entry-template").firstElementChild;
const openStorageBtn = document.getElementById("open-storage-btn");

openStorageBtn.addEventListener("click", async () => {
  const original = openStorageBtn.textContent;
  openStorageBtn.textContent = "Opening...";
  try {
    const res = await fetch("/api/open-folder");
    const data = await res.json();
    openStorageBtn.textContent = data.error ? "Couldn't open it" : original;
  } catch (err) {
    openStorageBtn.textContent = "Couldn't open it";
  }
  setTimeout(() => { openStorageBtn.textContent = original; }, 2000);
});

const PIN_SCOPE = "downloads";
const dlKey = (entry) => entry.slug;
const liveTotals = new Map();   // manga_url -> live chapter count, so re-renders (pin changes, polling) don't refetch every row
let pinsAttached = false;

loadDownloads();
startDownloadsPolling();

let downloadsPollTimer = null;

function startDownloadsPolling() {
  if (downloadsPollTimer) clearInterval(downloadsPollTimer);
  // Disk-only scan, no external network call -- cheap enough to run
  // often, so this page reflects files added/removed from outside the
  // app (by hand, from another device, etc) without needing a reload.
  downloadsPollTimer = setInterval(() => {
    if (document.visibilityState === "visible" && !document.body.classList.contains("is-reordering")) loadDownloads();
  }, 15000);
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !document.body.classList.contains("is-reordering")) loadDownloads();
});

async function loadDownloads() {
  let data;
  try {
    const res = await fetch("/api/downloads");
    data = await res.json();
  } catch (err) {
    statusEl.textContent = `Couldn't reach the server: ${err}`;
    return;
  }
  if (document.body.classList.contains("is-reordering")) return;   // never rebuild the list under a dragged item

  // Hold + drag: pinned titles sit first, in the order you set (pins.js, reorder.js).
  if (window.PinList) await PinList.load(PIN_SCOPE);
  let entries = data.entries || [];
  if (window.PinList) entries = PinList.sort(PIN_SCOPE, entries, dlKey);
  if (window.PinList && !pinsAttached) {
    pinsAttached = true;
    PinList.attach({ scope: PIN_SCOPE, container: listEl, itemSelector: ".pin-item", keyOf: (el) => el.dataset.key, onChange: loadDownloads });
  }
  listEl.innerHTML = ""; // full re-render each call, including on refresh
  if (entries.length === 0) {
    showEmptyState(statusEl, "downloads", "Nothing downloaded yet", "Open a title and grab a chapter. It will show up here.");
    return;
  }

  statusEl.className = "hint";
  statusEl.textContent = `${entries.length} title${entries.length === 1 ? "" : "s"}`;

  for (const entry of entries) {
    listEl.appendChild(buildEntryRow(entry));
  }
}

// Cover image with a layered fallback: try this manga's locally cached
// cover first (works fully offline, and works for ANY folder on disk --
// see /api/cover-by-slug and common.find_cached_cover, which picks up a
// cover.<ext> whether this app cached it or it was copied in from a
// Kotatsu backup), then the remote thumbnail URL the source site gave us
// (only available for manga this app knows a manga_url for), then give
// up and let the colored/text card-cover-title underneath show through.
// Same "try, onerror, remove" pattern the Explore page's favicon tiles
// already use.
//
// Deliberately keyed by `slug` (the folder name -- always present, since
// /api/downloads only ever lists folders that actually exist) rather
// than `mangaUrl`, which a hand-added or Kotatsu-imported manga folder
// won't have (no _meta.json at all). That's what makes those folders'
// covers show up here too, not just manga this app downloaded itself.
function buildCoverImg(slug, mangaUrl, remoteThumbnail) {
  if (!slug && !remoteThumbnail) return null;

  const img = document.createElement("img");
  img.alt = "";
  img.loading = "lazy";

  if (slug) {
    img.src = `/api/cover-by-slug?slug=${encodeURIComponent(slug)}`;
    img.onerror = () => {
      img.onerror = null;
      if (remoteThumbnail) {
        img.src = remoteThumbnail;
        img.onerror = () => img.remove();
      } else {
        img.remove();
      }
    };
  } else {
    img.src = remoteThumbnail;
    img.onerror = () => img.remove();
  }

  return img;
}

function formatBytes(bytes) {
  if (!bytes) return "0 MB";
  const mb = bytes / (1024 * 1024);
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb.toFixed(1)} MB`;
}

function metaLine(downloaded, total, bytes, readCount, isEstimate) {
  let line = `${downloaded} of ${isEstimate ? "~" : ""}${total || downloaded} chapter${(total || downloaded) === 1 ? "" : "s"}` +
    ` \u00b7 ${formatBytes(bytes)}`;
  if (readCount) line += ` \u00b7 ${readCount} read`;
  return line;
}

function buildEntryRow(entry) {
  const row = entryTemplate.cloneNode(true);
  row.hidden = false;
  row.classList.add("pin-item");
  row.dataset.key = dlKey(entry);
  const pinBadge = window.PinList ? PinList.badge(PIN_SCOPE, dlKey(entry), loadDownloads) : null;
  if (pinBadge) row.appendChild(pinBadge);

  const link = row.querySelector(".download-entry-link");
  const titleEl = row.querySelector(".download-entry-title");
  const metaEl = row.querySelector(".download-entry-meta");
  const coverTitleEl = row.querySelector(".card-cover-title");
  const coverEl = row.querySelector(".download-entry-cover");
  const folderBtn = row.querySelector(".download-entry-folder-btn");

  titleEl.textContent = entry.manga_title;
  coverTitleEl.textContent = entry.manga_title;
  metaEl.textContent = metaLine(
    entry.downloaded_count, entry.last_known_total, entry.total_bytes,
    entry.read_count, !entry.last_known_total
  );

  const coverImg = buildCoverImg(entry.slug, entry.manga_url, entry.thumbnail);
  if (coverImg) {
    coverEl.textContent = "";
    coverEl.appendChild(coverImg);
  }

  // Pages whose template has no horizontal bar (Local storage) show the History-style ring on the cover instead.
  if (!row.querySelector(".download-entry-progress")) {
    const total = Math.max(entry.last_known_total || 0, entry.downloaded_count || 0);
    setRing(row, total ? Math.round((100 * (entry.read_count || 0)) / total) : 0);
  }

  if (entry.site && entry.manga_url) {
    link.href =
      `/manga?site=${encodeURIComponent(entry.site)}` +
      `&url=${encodeURIComponent(entry.manga_url)}` +
      `&title=${encodeURIComponent(entry.manga_title)}` +
      `&thumbnail=${encodeURIComponent(entry.thumbnail || "")}`;
    fillLiveProgress(row, entry);

    folderBtn.addEventListener("click", async () => {
      const original = folderBtn.textContent;
      folderBtn.textContent = "Opening...";
      try {
        const res = await fetch(`/api/open-folder?manga_url=${encodeURIComponent(entry.manga_url)}`);
        const data = await res.json();
        folderBtn.textContent = data.error ? "Couldn't open it" : original;
      } catch (err) {
        folderBtn.textContent = "Couldn't open it";
      }
      setTimeout(() => { folderBtn.textContent = original; }, 2000);
    });
  } else {
    // No saved site/URL -- this app never downloaded it itself, e.g. a
    // manga folder imported from a Kotatsu backup or copied in by hand.
    // No live chapter list to fetch (there's no site to ask), but the
    // slug-only /manga-local page still shows a card and a working Read
    // feature straight off whatever .cbz files are already in the folder
    // -- see /api/local-manga.
    link.href = `/manga-local?slug=${encodeURIComponent(entry.slug)}` +
      `&title=${encodeURIComponent(entry.manga_title)}`;

    folderBtn.addEventListener("click", async () => {
      const original = folderBtn.textContent;
      folderBtn.textContent = "Opening...";
      try {
        const res = await fetch(`/api/open-folder?slug=${encodeURIComponent(entry.slug)}`);
        const data = await res.json();
        folderBtn.textContent = data.error ? "Couldn't open it" : original;
      } catch (err) {
        folderBtn.textContent = "Couldn't open it";
      }
      setTimeout(() => { folderBtn.textContent = original; }, 2000);
    });
  }

  return row;
}

function setRing(row, pct) {
  pct = Math.max(0, Math.min(100, pct));
  const cover = row.querySelector(".download-entry-cover");
  if (!cover) return;
  let ring = cover.querySelector(".history-pct");
  if (!ring) {
    ring = document.createElement("span");
    ring.className = "history-pct";
    cover.appendChild(ring);
  }
  ring.style.setProperty("--p", pct);
  ring.dataset.len = String(String(pct).length);
  ring.innerHTML = `<span>${pct}%</span>`;
}

async function fillLiveProgress(row, entry) {
  const progressWrap = row.querySelector(".download-entry-progress");
  const fillEl = row.querySelector(".manga-progress-fill");
  const pctEl = row.querySelector(".manga-progress-pct");
  const metaEl = row.querySelector(".download-entry-meta");

  if (progressWrap && entry.last_known_total) {
    const pct = Math.round((entry.downloaded_count / entry.last_known_total) * 100);
    fillEl.style.width = `${Math.min(100, pct)}%`;
    pctEl.textContent = `${pct}%`;
    progressWrap.hidden = false;
  }

  try {
    let total = liveTotals.get(entry.manga_url);
    if (total === undefined) {
      const res = await fetch(
        `/api/chapters?site=${encodeURIComponent(entry.site)}&url=${encodeURIComponent(entry.manga_url)}`
      );
      const data = await res.json();
      total = (data.chapters || []).length;
      if (total) liveTotals.set(entry.manga_url, total);
    }
    if (!total) return; // site down / changed -- leave whatever's already shown

    metaEl.textContent = metaLine(entry.downloaded_count, total, entry.total_bytes, entry.read_count, false);
    if (progressWrap) {
      const pct = Math.round((entry.downloaded_count / total) * 100);
      fillEl.style.width = `${Math.min(100, pct)}%`;
      pctEl.textContent = `${pct}%`;
      progressWrap.hidden = false;
    } else {
      setRing(row, Math.round((100 * (entry.read_count || 0)) / Math.max(total, entry.downloaded_count || 0)));
    }
  } catch (err) {
    // Live total just couldn't be fetched (site down, network) -- the
    // last-known-total line already shown (if any) stays accurate enough,
    // so fail silently rather than showing an error on every row.
  }
}
