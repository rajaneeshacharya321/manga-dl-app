/*
 * The /manga page. All the data it needs comes from query params the
 * search page's card links already carry (site, url, title, thumbnail) --
 * no server-side session/state, so this page works from a bookmarked or
 * shared link too.
 *
 * Offline-first paint: /api/manga/local-status is a pure disk scan (no
 * network to the source site) and always resolves instantly, online or
 * off -- it paints the progress bar and read count right away. THEN a
 * live /api/chapters call is attempted to get the real chapter list and
 * an up-to-date total; if that fails (offline, site down), the page just
 * keeps showing what local-status already painted, with a banner
 * explaining why, instead of erroring or going blank.
 *
 * Download UX: every chapter download happens through a plain JSON
 * endpoint that saves straight to disk on the server -- there is no
 * browser "Save As" dialog and no zip. Downloading several chapters loops
 * over that same endpoint client-side, one chapter at a time, from inside
 * the Save-manga modal, which is also what gives it its live per-chapter
 * progress bar.
 */

const params = new URLSearchParams(location.search);
const siteId = params.get("site") || "";
const mangaUrl = params.get("url") || "";
const mangaTitle = params.get("title") || "(untitled)";
// This used to be `const`, which was itself the bug: a manga page opened
// with no ?thumbnail=... in its URL (e.g. from Downloads for a manga with
// no known remote thumbnail, or any other entry point that doesn't carry
// one) had NO way to ever learn one afterward -- fetchThumbnailLazily()
// below resolves a real thumbnail URL and displays it via setCover(), but
// with `thumbnail` frozen as `const ""`, that resolved URL never reached
// downloadOneChapter()'s request body, so cache_cover_image() on the
// server was always called with an empty string and silently skipped
// caching the cover for every chapter downloaded from a page like that.
let thumbnail = params.get("thumbnail") || "";

// Remember this title for the History tab (best effort).
if (siteId && mangaUrl) {
  fetch("/api/history", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ site: siteId, manga_url: mangaUrl, title: params.get("title") || "", thumbnail }),
  }).catch(() => {});
}

const titleEl = document.getElementById("manga-title");
const infoSourceEl = document.getElementById("manga-info-source");
const infoChaptersRow = document.getElementById("manga-info-chapters-row");
const infoChaptersEl = document.getElementById("manga-info-chapters");
const infoDeviceRow = document.getElementById("manga-info-device-row");
const infoDeviceEl = document.getElementById("manga-info-device");
const sourceLinkEl = document.getElementById("manga-source-link");
const coverEl = document.getElementById("manga-cover");
const coverTitleEl = document.getElementById("manga-cover-title");
const statusEl = document.getElementById("chapters-status");
const listEl = document.getElementById("chapter-list");
const rowTemplate = document.getElementById("chapter-row-template").firstElementChild;
const offlineBanner = document.getElementById("offline-banner");
const openFolderBtn = document.getElementById("open-folder-btn");
const openKotatsuBtn = document.getElementById("open-kotatsu-btn");
const continueBtn = document.getElementById("continue-btn");
const bottomBarStatus = document.getElementById("bottom-bar-status");

// Real app-launch, not a per-chapter deep link -- Kotatsu has no way to
// be handed a specific file from outside itself (see openKotatsuApp()'s
// own comment in site.js for why, checked against its actual source).
// This just opens the app itself, same as tapping its icon would.
// window.openKotatsuApp is defined by site.js, which loads AFTER this
// file -- so it's resolved lazily inside the handler, not looked up here.
if (/Android/i.test(navigator.userAgent || "")) {
  openKotatsuBtn.hidden = false;
  openKotatsuBtn.addEventListener("click", () => window.openKotatsuApp && window.openKotatsuApp());
}

let allChapters = []; // oldest -> newest, each with .position/.downloaded once loaded live

titleEl.textContent = mangaTitle;
document.title = `${mangaTitle} - manga_dl`;
infoSourceEl.textContent = siteNameFor(siteId);
sourceLinkEl.href = mangaUrl;
coverTitleEl.textContent = mangaTitle;

if (mangaUrl) {
  setCoverFromCacheOrFallback();
} else if (thumbnail) {
  setCover(thumbnail);
}

if (!siteId || !mangaUrl) {
  statusEl.textContent = "Missing site or manga link -- go back and pick a title from search.";
} else {
  openFolderBtn.hidden = false;
  openFolderBtn.addEventListener("click", openFolder);
  paintLocalStatusThenLoadChapters();
  setUpFavoriteButton();
  loadMangaDetails();
}

/* ---------------------------------------------------------------------- */
/* Details: description, tags, author, state, rating + collapsing top bar */
/* ---------------------------------------------------------------------- */

const topbarTitleEl = document.getElementById("topbar-title");
topbarTitleEl.textContent = mangaTitle;
const showTopbarTitle = () => topbarTitleEl.classList.toggle("is-visible", window.scrollY > 150);
window.addEventListener("scroll", showTopbarTitle, { passive: true });
showTopbarTitle();

function showInfoRow(rowId, valueId, text) {
  if (!text) return;
  document.getElementById(valueId).textContent = text;
  document.getElementById(rowId).hidden = false;
}

function starsFor(rating) {
  const full = Math.floor(rating), half = rating - full >= 0.25 && rating - full < 0.75, extra = rating - full >= 0.75;
  let out = "";
  for (let i = 0; i < 5; i++) out += i < full + (extra ? 1 : 0) ? "\u2605" : (i === full && half ? "\u2BE8" : "\u2606");
  return `${out} ${rating.toFixed(1)}`;
}

async function loadMangaDetails() {
  try {
    const res = await fetch(`/api/manga/details?url=${encodeURIComponent(mangaUrl)}`);
    const d = await res.json();
    if (!res.ok) return;
    showInfoRow("manga-info-author-row", "manga-info-author", d.author);
    showInfoRow("manga-info-status-row", "manga-info-status", d.status);
    if (typeof d.rating === "number") showInfoRow("manga-info-rating-row", "manga-info-rating", starsFor(d.rating));
    const section = document.getElementById("manga-desc-section");
    const descEl = document.getElementById("manga-desc");
    const moreBtn = document.getElementById("manga-desc-more");
    const genresEl = document.getElementById("manga-genres");
    if (d.description) {
      descEl.textContent = d.description;
      section.hidden = false;
      requestAnimationFrame(() => {
        if (descEl.scrollHeight > descEl.clientHeight + 2) {
          moreBtn.hidden = false;
          moreBtn.addEventListener("click", () => {
            const open = descEl.classList.toggle("manga-desc--clamped") === false;
            moreBtn.textContent = open ? "Less" : "More";
          });
        }
      });
    } else {
      descEl.hidden = true;
    }
    (d.genres || []).forEach((g) => {
      const a = document.createElement("a");
      a.className = "chip manga-genre";
      a.textContent = g;
      a.href = `/search?q=${encodeURIComponent(g)}`;
      genresEl.appendChild(a);
    });
    if ((d.genres || []).length) section.hidden = false;
  } catch (err) {
    /* details are a bonus; the page works without them */
  }
}

/* ---------------------------------------------------------------------- */
/* Favorite toggle (Kotatsu-style library, independent of downloads)      */
/* ---------------------------------------------------------------------- */

const favoriteBtn = document.getElementById("favorite-btn");

function paintFavoriteState(isFavorited) {
  favoriteBtn.classList.toggle("btn--favorite-active", isFavorited);
  favoriteBtn.querySelector(".favorite-heart").innerHTML = isFavorited ? "&#9829;" : "&#9825;";
  favoriteBtn.querySelector(".favorite-label").textContent = isFavorited ? "Favorited" : "Favorite this";
}

async function setUpFavoriteButton() {
  favoriteBtn.addEventListener("click", async () => {
    favoriteBtn.disabled = true;
    try {
      const res = await fetch("/api/favorites/toggle", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site: siteId, manga_url: mangaUrl, title: mangaTitle, thumbnail }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);
      paintFavoriteState(data.favorited);
    } catch (err) {
      favoriteBtn.title = `Couldn't update favorites: ${err.message || err}`;
    } finally {
      favoriteBtn.disabled = false;
    }
  });

  try {
    const res = await fetch(`/api/favorites/check?site=${encodeURIComponent(siteId)}&manga_url=${encodeURIComponent(mangaUrl)}`);
    const data = await res.json();
    if (res.ok) paintFavoriteState(data.favorited);
  } catch (err) {
    // Best-effort -- button just starts in its default "not favorited"
    // state if this fails (offline first paint, etc.); the click handler
    // above still works fine either way.
  }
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

// Same locally-cached-cover-first idea as the Downloads library (see
// common.cache_cover_image / /api/cover) -- tries this manga's cached
// cover on disk before falling back to whatever the caller already knew
// (the `thumbnail` query param) or, failing that, a fresh og:image
// lookup against the source site. Works fully offline as far as the
// cache-hit case goes, since /api/cover is served by this same local
// server, not the source site.
function setCoverFromCacheOrFallback() {
  const img = document.createElement("img");
  img.alt = "";
  img.loading = "lazy";
  img.src = `/api/cover?url=${encodeURIComponent(mangaUrl)}`;
  img.onerror = () => {
    img.onerror = null;
    if (thumbnail) {
      setCover(thumbnail);
    } else {
      fetchThumbnailLazily();
    }
  };
  coverEl.textContent = "";
  coverEl.appendChild(img);
}

function setCover(url) {
  const img = document.createElement("img");
  img.src = url;
  img.alt = "";
  img.loading = "lazy";
  coverEl.textContent = "";
  coverEl.appendChild(img);
}

async function fetchThumbnailLazily() {
  try {
    const res = await fetch(`/api/thumbnail?url=${encodeURIComponent(mangaUrl)}`);
    const data = await res.json();
    if (data.thumbnail) {
      setCover(data.thumbnail);
      // Without this, a chapter downloaded from this page would still send
      // the original (empty) `thumbnail` to /api/download-chapter, and its
      // cover would never get cached -- see the comment on the `thumbnail`
      // declaration above.
      thumbnail = data.thumbnail;
      fetch("/api/history", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ site: siteId, manga_url: mangaUrl, title: params.get("title") || mangaTitle, thumbnail }),
      }).catch(() => {});
    }
  } catch (err) {
    // Silent -- title-card fallback stays as-is, same as the search page.
  }
}

async function openFolder() {
  const original = openFolderBtn.textContent;
  openFolderBtn.textContent = "Opening...";
  try {
    const res = await fetch(`/api/open-folder?manga_url=${encodeURIComponent(mangaUrl)}`);
    const data = await res.json();
    if (data.error) openFolderBtn.textContent = "Couldn't open it";
    else openFolderBtn.textContent = original;
  } catch (err) {
    openFolderBtn.textContent = "Couldn't open it";
  }
  setTimeout(() => { openFolderBtn.textContent = original; }, 2000);
  closeMenu();
}

/* ---------------------------------------------------------------------- */
/* Top bar: share button, 3-dot menu                                      */
/* ---------------------------------------------------------------------- */

const shareBtn = document.getElementById("share-btn");
const menuBtn = document.getElementById("menu-btn");
const menuDropdown = document.getElementById("menu-dropdown");

shareBtn.addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(location.href);
    const original = shareBtn.textContent;
    shareBtn.title = "Link copied!";
    setTimeout(() => { shareBtn.title = "Copy link to this manga"; }, 1500);
  } catch (err) {
    shareBtn.title = "Couldn't copy link";
  }
});

menuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  menuDropdown.hidden = !menuDropdown.hidden;
});

document.addEventListener("click", (e) => {
  if (!menuDropdown.hidden && !menuDropdown.contains(e.target) && e.target !== menuBtn) {
    closeMenu();
  }
});

function closeMenu() {
  menuDropdown.hidden = true;
}

/* ---------------------------------------------------------------------- */
/* Back button -- real browser history, not a hardcoded link. Fixes         */
/* "back always goes to homepage instead of my search results": a plain    */
/* href="/" ignored wherever the user actually came from (search results,  */
/* a source browse page, etc). document.referrer being same-origin is the  */
/* signal that there IS somewhere to go back to in this tab's history;     */
/* a direct/bookmarked visit (no referrer, or from another site) falls     */
/* back to Explore, the app's homepage, instead of a dead end.             */
/* ---------------------------------------------------------------------- */

document.getElementById("back-btn").addEventListener("click", () => {
  if (document.referrer && new URL(document.referrer).origin === location.origin) {
    history.back();
  } else {
    location.href = "/";
  }
});

/* ---------------------------------------------------------------------- */
/* Offline-first status paint, then live chapter list                     */
/* ---------------------------------------------------------------------- */

async function paintLocalStatusThenLoadChapters() {
  try {
    const res = await fetch(`/api/manga/local-status?url=${encodeURIComponent(mangaUrl)}`);
    const data = await res.json();
    if (data.exists) {
      renderProgress(data.downloaded_count, data.last_known_total || data.downloaded_count,
        data.total_bytes, data.read_count, !data.last_known_total);
    }
  } catch (err) {
    // Server itself unreachable -- nothing to paint yet, live load below
    // will surface the real error.
  }
  loadChapters();
}

function openOfflineCopy(slug) {
  const p = new URLSearchParams({ slug: slug, title: mangaTitle, offline: "1" });
  location.replace("/manga-local?" + p);
}

async function loadChapters() {
  let data;
  try {
    const res = await fetch(
      `/api/chapters?site=${encodeURIComponent(siteId)}&url=${encodeURIComponent(mangaUrl)}` +
      `&title=${encodeURIComponent(mangaTitle)}&thumbnail=${encodeURIComponent(thumbnail)}`
    );
    data = await res.json();
  } catch (err) {
    offlineBanner.hidden = false;
    statusEl.textContent = "Couldn't load the live chapter list right now.";
    return;
  }

  // The live list is unavailable (site down / blocked / not supported on this build) but chapters are on disk:
  // open the offline copy of this series instead of a dead end.
  if (data.local_slug && !allChapters.length && (data.error || !(data.chapters || []).length)) {
    openOfflineCopy(data.local_slug);
    return;
  }

  if (data.error) {
    offlineBanner.hidden = false;
    statusEl.textContent = `Couldn't load chapters: ${data.error}`;
    return;
  }

  const chapters = data.chapters || [];
  if (chapters.length === 0) {
    statusEl.textContent = "No chapters found for this title.";
    return;
  }

  // Chapters come back oldest -> newest with a 1-based `position` already
  // attached (that position is what the filename on disk is keyed to --
  // see common.chapter_filename -- so it has to travel with the chapter
  // object everywhere, including through the reversed display order).
  allChapters = chapters;

  const ordered = chapters.slice().reverse();
  statusEl.textContent = `${ordered.length} chapter${ordered.length === 1 ? "" : "s"}`;
  infoChaptersRow.hidden = false;
  infoChaptersEl.textContent = `${ordered.length}`;

  listEl.innerHTML = "";
  for (const ch of ordered) {
    listEl.appendChild(buildChapterRow(ch));
  }

  renderProgress(data.downloaded_count || 0, chapters.length, data.total_bytes || 0);
  setUpDownloadModal();
  updateContinueButton();
  startDownloadedStatusPolling();
}

/* ---------------------------------------------------------------------- */
/* Keep downloaded status fresh: files can change on disk from outside    */
/* this app (deleted by hand, moved in from elsewhere, synced from        */
/* another device), and simply reopening this page should always show    */
/* the current real state, not a stale one. Two mechanisms:               */
/*   - a cheap disk-only re-check on a timer while the page stays open    */
/*     (no network call to the source site, so it's fine to run often)    */
/*   - a full live reload (chapter list + disk check) whenever the tab    */
/*     regains focus/visibility, which also picks up new chapters the    */
/*     site itself has published since the page was last opened          */
/* ---------------------------------------------------------------------- */

let downloadedPollTimer = null;

function startDownloadedStatusPolling() {
  if (downloadedPollTimer) clearInterval(downloadedPollTimer);
  downloadedPollTimer = setInterval(refreshDownloadedStatus, 15000);
}

async function refreshDownloadedStatus() {
  if (!allChapters.length || document.visibilityState !== "visible") return;
  try {
    const res = await fetch("/api/manga/refresh-downloaded", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        manga_url: mangaUrl,
        chapters: allChapters.map((ch) => ({ title: ch.title })),
      }),
    });
    const data = await res.json();
    if (data.error || !Array.isArray(data.downloaded)) return;

    let changed = false;
    data.downloaded.forEach((isDownloaded, i) => {
      const ch = allChapters[i];
      if (!ch || ch.downloaded === isDownloaded) return;
      changed = true;
      ch.downloaded = isDownloaded;
      const row = document.getElementById(`chapter-row-${ch.position}`);
      if (row) applyDownloadedState(row, isDownloaded);
    });

    if (changed) {
      renderProgress(data.downloaded_count, allChapters.length, data.total_bytes);
      setUpDownloadModal();
      updateContinueButton();
    }
  } catch (err) {
    // Best-effort background refresh -- a transient failure just means
    // we try again on the next tick or the next visibility change.
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && allChapters.length) {
    loadChapters(); // full live reload -- also catches new chapters upstream
  }
});

function formatBytes(bytes) {
  if (!bytes) return "0 MB";
  const mb = bytes / (1024 * 1024);
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${mb.toFixed(1)} MB`;
}

function renderProgress(downloadedCount, total, totalBytes, readCount, isEstimate) {
  const wrap = document.getElementById("manga-progress");
  const fillEl = document.getElementById("manga-progress-fill");
  const pctEl = document.getElementById("manga-progress-pct");
  const detailEl = document.getElementById("manga-progress-detail");

  const pct = total > 0 ? Math.round((downloadedCount / total) * 100) : 0;
  fillEl.style.width = `${Math.min(100, pct)}%`;
  pctEl.textContent = `${pct}%`;

  let detail =
    `${downloadedCount} of ${isEstimate ? "~" : ""}${total} chapter${total === 1 ? "" : "s"} on device` +
    (totalBytes ? ` \u00b7 ${formatBytes(totalBytes)}` : "");
  if (readCount) detail += ` \u00b7 ${readCount} read`;
  detailEl.textContent = detail;
  wrap.hidden = false;

  infoDeviceRow.hidden = false;
  infoDeviceEl.textContent = `${downloadedCount}${totalBytes ? ` \u00b7 ${formatBytes(totalBytes)}` : ""}`;
}

/* ---------------------------------------------------------------------- */
/* Bottom bar -- "continue reading" jumps to the earliest downloaded,     */
/* not-yet-read chapter. Hidden entirely if nothing is downloaded yet.    */
/* ---------------------------------------------------------------------- */

function updateContinueButton() {
  // Next chapter to read: the first one after the furthest chapter read so far, or chapter one when nothing is read.
  let lastRead = -1;
  allChapters.forEach((ch, i) => { if (ch.read) lastRead = i; });
  const next = allChapters[lastRead + 1] || null;

  if (!allChapters.length) {
    continueBtn.hidden = true;
    return;
  }

  bottomBarStatus.textContent = "";
  if (!next) {
    continueBtn.hidden = true;
    bottomBarStatus.textContent = "All chapters read \u2713";
    return;
  }

  continueBtn.hidden = false;
  continueBtn.textContent = (lastRead < 0 ? "Start reading" : "Continue") + ` \u2013 #${next.position}`;
  continueBtn.onclick = () => openReader(next);
}

/* ---------------------------------------------------------------------- */
/* Save-manga modal                                                        */
/* ---------------------------------------------------------------------- */

const QUICK_N_PRESETS = [1, 5, 10, 15, 20, 30, 40, 50];
let cancelRequested = false;

const modalOverlay = document.getElementById("download-modal-overlay");
const openModalBtn = document.getElementById("open-download-modal-btn");
const modalSubtitle = document.getElementById("download-modal-subtitle");
const totalLabelEl = document.getElementById("batch-total-label");
const nextLabelEl = document.getElementById("batch-next-label");
const firstCountSelect = document.getElementById("batch-first-count");
const nextCountSelect = document.getElementById("batch-next-count");
const rangeEnableCheckbox = document.getElementById("batch-range-enable");
const rangeInputsWrap = document.getElementById("batch-range-inputs");
const rangeStartInput = document.getElementById("batch-range-start");
const rangeEndInput = document.getElementById("batch-range-end");
const previewEl = document.getElementById("batch-preview");
const downloadBtn = document.getElementById("batch-download-btn");
const cancelBtn = document.getElementById("batch-cancel-btn");
const startToggle = document.getElementById("batch-start-toggle");
const moreOptionsToggle = document.getElementById("more-options-toggle");
const moreOptionsPanel = document.getElementById("more-options-panel");
const destinationPathEl = document.getElementById("batch-destination-path");

openModalBtn.addEventListener("click", () => {
  modalOverlay.hidden = false;
  modalSubtitle.textContent = mangaTitle;
});
cancelBtn.addEventListener("click", closeModal);
modalOverlay.addEventListener("click", (e) => {
  if (e.target === modalOverlay) closeModal();
});

function closeModal() {
  modalOverlay.hidden = true;
}

moreOptionsToggle.addEventListener("click", () => {
  const expanded = moreOptionsToggle.getAttribute("aria-expanded") === "true";
  moreOptionsToggle.setAttribute("aria-expanded", String(!expanded));
  moreOptionsPanel.hidden = expanded;
});

rangeEnableCheckbox.addEventListener("change", () => {
  rangeInputsWrap.hidden = !rangeEnableCheckbox.checked;
  updatePreview();
});

// Destination directory is display-only here (no native folder picker in
// a web app) -- shows the configured storage root; actually changing it
// happens on the Settings page, linked directly from the modal.
fetch("/api/settings")
  .then((res) => res.json())
  .then((data) => {
    if (data.storage_root) {
      destinationPathEl.textContent = `${data.storage_root} (one folder per manga)`;
    }
  })
  .catch(() => {
    destinationPathEl.textContent = "Couldn't load -- check Settings.";
  });

function firstUndownloadedPosition() {
  const found = allChapters.find((ch) => !ch.downloaded);
  return found ? found.position : allChapters.length + 1; // everything done
}

function setUpDownloadModal() {
  const total = allChapters.length;
  totalLabelEl.textContent = `${total} chapter${total === 1 ? "" : "s"}`;
  rangeStartInput.max = String(total);
  rangeEndInput.max = String(total);
  rangeEndInput.value = String(total);

  // "Next unread N" is relative to whatever's already downloaded (not
  // always chapter 1) -- but "First N" always starts from #1 regardless,
  // exactly like Kotatsu's own two separate options: pick "First 5" to
  // (re)grab the very start of a series you're mid-way through, or "Next
  // unread 5" to keep going from where you left off. Both are always
  // offered side by side rather than the app guessing which one you want.
  const startPos = firstUndownloadedPosition();
  const remaining = total - startPos + 1;

  populateCountSelect(firstCountSelect, total);
  populateCountSelect(nextCountSelect, remaining);

  const modeRadios = Array.from(document.querySelectorAll('input[name="batch-mode"]'));
  const nextRadio = document.querySelector('input[name="batch-mode"][value="next"]');
  if (remaining <= 0) {
    nextLabelEl.textContent = "Everything already downloaded";
    nextCountSelect.disabled = true;
    nextRadio.disabled = true;
    document.querySelector('input[name="batch-mode"][value="all"]').checked = true;
  } else {
    nextLabelEl.textContent = startPos > 1 ? `Next unread chapters (from #${startPos})` : "Next unread chapters";
    nextCountSelect.disabled = false;
    nextRadio.disabled = false;
  }

  function currentMode() {
    if (rangeEnableCheckbox.checked) return "range";
    return modeRadios.find((r) => r.checked)?.value || "next";
  }

  function resolveRange() {
    const mode = currentMode();
    if (mode === "range") {
      let start = Math.max(1, Math.min(total, parseInt(rangeStartInput.value, 10) || 1));
      let end = Math.max(1, Math.min(total, parseInt(rangeEndInput.value, 10) || total));
      if (start > end) [start, end] = [end, start];
      return { start, end };
    }
    if (mode === "all") return { start: 1, end: total };
    if (mode === "first") {
      const n = parseInt(firstCountSelect.value, 10) || 1;
      return { start: 1, end: Math.min(total, n) };
    }
    const n = parseInt(nextCountSelect.value, 10) || 1;
    return { start: startPos, end: Math.min(total, startPos + n - 1) }; // next
  }

  function updatePreviewInner() {
    const { start, end } = resolveRange();
    const count = Math.max(0, end - start + 1);
    const already = allChapters.slice(start - 1, end).filter((c) => c.downloaded).length;
    const toFetch = count - already;
    previewEl.textContent = count === 0
      ? "Nothing to download in this range."
      : `Chapters #${start}\u2013#${end} (${count} total, ${toFetch} new` +
        (already ? `, ${already} already on device` : "") + ").";
  }

  // Re-bind updatePreview to the version closed over this call's `total`/
  // `startPos` (setUpDownloadModal reruns every time chapters refresh).
  updatePreview = updatePreviewInner;
  window.__resolveRange = resolveRange;

  for (const radio of modeRadios) radio.onchange = updatePreview;
  firstCountSelect.onchange = updatePreview;
  nextCountSelect.onchange = updatePreview;
  rangeStartInput.oninput = updatePreview;
  rangeEndInput.oninput = updatePreview;
  updatePreview();

  downloadBtn.onclick = () => {
    if (!startToggle.checked) {
      // "Start download" off -- honor the intent literally: just close
      // without downloading, rather than starting anyway. There's no
      // persistent queue in this app yet to "save for later" into.
      closeModal();
      return;
    }
    runBatchDownload(resolveRange());
  };
}

// Fills a <select> with the shared N presets, capped to `remaining`
// (whatever base count that select's mode is relative to -- the whole
// manga for "First N", or whatever's left unread for "Next unread N"),
// always including the exact remaining count itself even if it's not one
// of the round presets, labeled "All remaining (N)".
function populateCountSelect(select, remaining) {
  select.innerHTML = "";
  const presetValues = QUICK_N_PRESETS.filter((n) => n <= remaining);
  if (remaining > 0 && !presetValues.includes(remaining)) presetValues.push(remaining);
  for (const n of presetValues) {
    const opt = document.createElement("option");
    opt.value = String(n);
    opt.textContent = n === remaining ? `All remaining (${n})` : String(n);
    select.appendChild(opt);
  }
  const defaultN = QUICK_N_PRESETS.find((n) => n >= 5 && n <= remaining) || presetValues[0];
  if (defaultN) select.value = String(defaultN);
}

let updatePreview = () => {};

async function runBatchDownload({ start, end }) {
  const progressWrap = document.getElementById("batch-progress");
  const fillEl = document.getElementById("batch-progress-fill");
  const pctEl = document.getElementById("batch-progress-pct");
  const detailEl = document.getElementById("batch-progress-detail");

  const targets = allChapters.slice(start - 1, end);
  if (targets.length === 0) return;

  cancelRequested = false;
  downloadBtn.disabled = true;
  cancelBtn.textContent = "Stop";
  progressWrap.hidden = false;

  let done = 0;
  let failed = 0;
  const todo = targets.filter((c) => !c.downloaded);
  try {
    if (todo.length) {
      const res = await fetch("/api/queue/add", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          site: siteId, manga_url: mangaUrl, manga_title: mangaTitle, thumbnail: thumbnail,
          chapters: todo.map((c) => ({ position: c.position, title: c.title, url: c.url })),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);
    }
    done = targets.length;
    fillEl.style.width = "100%";
    pctEl.textContent = "100%";
  } catch (err) {
    failed = todo.length;
  }

  detailEl.textContent = failed
    ? "Couldn't add to the download queue."
    : `Added ${todo.length} chapter${todo.length === 1 ? "" : "s"} to Downloads.`;
  if (!failed) setTimeout(() => { location.href = "/downloads"; }, 700);

  downloadBtn.disabled = false;
  cancelBtn.textContent = "Cancel";
  setUpDownloadModal();
  updateContinueButton();
}

async function runBatchDownloadOld({ start, end }) {
  const targets = allChapters.slice(start - 1, end);
  let done = 0;
  let failed = 0;
  const fillEl = document.getElementById("batch-progress-fill");
  const pctEl = document.getElementById("batch-progress-pct");
  const detailEl = document.getElementById("batch-progress-detail");
  for (const ch of targets) {
    if (cancelRequested) break;
    const row = document.getElementById(`chapter-row-${ch.position}`);
    const rowBtn = row?.querySelector(".chapter-download-btn");
    const rowBadge = row?.querySelector(".chapter-row-badge--downloaded");
    if (!ch.downloaded) {
      const ok = await downloadOneChapter(ch, rowBtn, rowBadge);
      if (!ok) failed++;
    }
    done++;
    const pct = Math.round((done / targets.length) * 100);
    fillEl.style.width = `${pct}%`;
    pctEl.textContent = `${pct}%`;
    detailEl.textContent = `${done} of ${targets.length}` + (failed ? ` \u00b7 ${failed} failed` : "");
  }

  detailEl.textContent = cancelRequested
    ? `Stopped -- ${done} of ${targets.length} processed.`
    : `Done \u2713 -- ${done} of ${targets.length} processed` + (failed ? `, ${failed} failed.` : ".");

  downloadBtn.disabled = false;
  cancelBtn.textContent = "Cancel";

  const downloadedCount = allChapters.filter((c) => c.downloaded).length;
  renderProgress(downloadedCount, allChapters.length, undefined);
  setUpDownloadModal(); // refresh "next N" now that some chapters may be done
  updateContinueButton();
}

cancelBtn.addEventListener("click", () => {
  if (downloadBtn.disabled) cancelRequested = true; // mid-download -- "Stop"
});

/* ---------------------------------------------------------------------- */
/* Per-chapter rows                                                       */
/* ---------------------------------------------------------------------- */

function buildChapterRow(chapter) {
  const row = rowTemplate.cloneNode(true);
  row.hidden = false;
  row.id = `chapter-row-${chapter.position}`;
  row.querySelector(".chapter-row-num").textContent = `#${chapter.position}`;
  row.querySelector(".chapter-row-title").textContent = chapter.title;

  const btn = row.querySelector(".chapter-download-btn");
  const readBtn = row.querySelector(".chapter-read-btn");
  const readStateBtn = row.querySelector(".chapter-readstate-btn");
  const downloadedBadge = row.querySelector(".chapter-row-badge--downloaded");
  const readBadge = row.querySelector(".chapter-row-badge--read");

  applyDownloadedState(row, chapter.downloaded);
  if (chapter.read) {
    readBadge.hidden = false;
    readStateBtn.textContent = "Mark unread";
  }

  btn.addEventListener("click", () => downloadOneChapter(chapter, btn, downloadedBadge));
  // "Read" always opens/re-opens the chapter, regardless of its current
  // read state -- it never used to be possible to reread a chapter
  // without first un-marking it, since the old single button conflated
  // "open this" with "toggle read status". Now that's two buttons.
  readBtn.addEventListener("click", () => openChapter(chapter, readBtn, readBadge, readStateBtn));
  readStateBtn.addEventListener("click", () => toggleRead(chapter, readStateBtn, readBadge));
  // Mihon/Kotatsu behaviour: tapping anywhere on the row opens the reader (the buttons keep their own jobs).
  row.addEventListener("click", (e) => { if (!e.target.closest("button, a")) readBtn.click(); });

  return row;
}

function applyDownloadedState(row, isDownloaded) {
  const btn = row.querySelector(".chapter-download-btn");
  const badge = row.querySelector(".chapter-row-badge--downloaded");
  const readBtn = row.querySelector(".chapter-read-btn");
  const readStateBtn = row.querySelector(".chapter-readstate-btn");
  badge.hidden = !isDownloaded;
  btn.textContent = isDownloaded ? "Re-download" : "Download";
  readBtn.hidden = false;           // the reader streams a chapter that isn't downloaded
  readStateBtn.hidden = false;
}

async function downloadOneChapter(chapter, btn, badge) {
  const originalLabel = btn ? btn.textContent : "";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Downloading...";
    btn.classList.remove("btn--error");
  }

  try {
    const res = await fetch("/api/download-chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        site: siteId,
        manga_url: mangaUrl,
        chapter_url: chapter.url,
        chapter_title: chapter.title,
        manga_title: mangaTitle,
        thumbnail: thumbnail,
        position: chapter.position,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);

    chapter.downloaded = true;
    if (badge) badge.hidden = false;
    const row = document.getElementById(`chapter-row-${chapter.position}`);
    if (row) applyDownloadedState(row, true);
    if (btn) btn.textContent = "Downloaded \u2713";
    setTimeout(() => {
      if (btn) { btn.textContent = "Re-download"; btn.disabled = false; }
    }, 1500);
    updateContinueButton();
    return true;
  } catch (err) {
    if (btn) {
      btn.textContent = "Failed -- retry";
      btn.classList.add("btn--error");
      btn.disabled = false;
    } else {
      btn && (btn.textContent = originalLabel);
    }
    return false;
  }
}

// "Read" button -- opens the built-in reader (/reader). A downloaded chapter is read from its .cbz, any other chapter
// is streamed from the site. The reader marks the chapter read itself once its last page is reached (it never
// un-marks), so nothing is marked here. Safe to click on an already-read chapter to reread it.
function openReader(chapter) {
  // Hand the reader the chapter list we already have, so it can offer next/previous chapter without another request.
  try {
    localStorage.setItem(
      "manga_dl:reader:ctx:url:" + mangaUrl,
      JSON.stringify({
        chapters: allChapters.map((c) => ({
          position: c.position, title: c.title, url: c.url, read: !!c.read,
        })),
      })
    );
  } catch (e) { /* storage blocked: the reader fetches the list itself */ }
  const p = new URLSearchParams({
    site: siteId, url: mangaUrl, title: mangaTitle, thumbnail: thumbnail || "",
    pos: String(chapter.position), ct: chapter.title || "", cu: chapter.url || "",
  });
  location.href = "/reader?" + p;
}

function openChapter(chapter) {
  openReader(chapter);
}

// "Mark read" / "Mark unread" -- status only, never opens anything. Lets
// you correct read state (e.g. mark something read you skimmed outside
// this app, or unmark something to re-track it) without that side effect.
async function toggleRead(chapter, btn, badge) {
  btn.disabled = true;
  try {
    const res = await fetch("/api/toggle-read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manga_url: mangaUrl, position: chapter.position }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);
    chapter.read = data.read;
    badge.hidden = !data.read;
    btn.textContent = data.read ? "Mark unread" : "Mark read";
    updateContinueButton();
  } catch (err) {
    btn.title = `Couldn't update read status: ${err.message || err}`;
  } finally {
    btn.disabled = false;
  }
}
