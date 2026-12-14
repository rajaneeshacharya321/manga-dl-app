/*
 * The in-app reader (/reader). Modeled on Mihon and Kotatsu:
 *   - reading modes: left-to-right, right-to-left, vertical paged, webtoon (continuous strip)
 *   - tap zones, swipe, double-tap + pinch zoom, fit screen / width / height / original
 *   - page slider, previous/next chapter, chapter list, end-of-chapter card
 *   - background colour, dim, page number, keep screen on, volume keys (Android app only)
 *
 * It reads a downloaded .cbz (fast, offline) or, for a chapter that isn't downloaded, streams the pages through the
 * server. Both come out of /api/reader/chapter as a plain list of image URLs.
 *
 * URL: /reader?site=&url=&title=&thumbnail=&pos=&ct=&cu=     (a series from a site; pos = chapter position)
 *      /reader?slug=&title=&file=                             (a folder with no site behind it)
 */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const q = new URLSearchParams(location.search);
  const siteId = q.get("site") || "";
  const mangaUrl = q.get("url") || "";
  const slug = q.get("slug") || "";
  const thumbnail = q.get("thumbnail") || "";
  const seriesTitle = q.get("title") || "";
  const isLocal = !!slug;
  const seriesKey = isLocal ? "slug:" + slug : "url:" + mangaUrl;

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Storage                                                                                                      */
  /* ------------------------------------------------------------------------------------------------------------ */

  const PREF_KEY = "manga_dl:reader:prefs";
  const MODE_KEY = "manga_dl:reader:mode:" + seriesKey;
  const PROG_KEY = "manga_dl:reader:progress:" + seriesKey;
  const CTX_KEY = "manga_dl:reader:ctx:" + seriesKey;
  const MODES = ["ltr", "rtl", "vertical", "webtoon"];

  function lsGet(key) {
    try { return JSON.parse(localStorage.getItem(key)); } catch (e) { return null; }
  }
  function lsSet(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* storage blocked: just don't remember */ }
  }

  const DEFAULTS = {
    mode: "webtoon", scale: "screen", bg: "black", sidePad: 0, dim: 0,
    tapZones: true, invertTaps: false, doubleTapZoom: true, pageNumber: true, keepAwake: true, volumeKeys: false,
    webtoonGaps: false, infoBar: false, infoBarClear: false, chapterPopup: true, pageAnimation: true,
    preloadPages: "3", brightness: 100, contrast: 100, grayscale: false, invert: false, sepia: false,
    invertNav: false, ergoKeys: false, blueFilter: false, autoScrollSpeed: 4, autoScrollButton: true,
  };
  const prefs = Object.assign({}, DEFAULTS, lsGet(PREF_KEY) || {});
  const seriesMode = lsGet(MODE_KEY);
  if (MODES.includes(seriesMode)) prefs.mode = seriesMode;
  if (!MODES.includes(prefs.mode)) prefs.mode = DEFAULTS.mode;

  function savePrefs() {
    lsSet(PREF_KEY, prefs);
    lsSet(MODE_KEY, prefs.mode);
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Elements and state                                                                                           */
  /* ------------------------------------------------------------------------------------------------------------ */

  const stage = $("stage");
  const pagedEl = $("paged");
  const img = $("page-img");
  const spinner = $("page-spinner");
  const pageError = $("page-error");
  const endCard = $("end-card");
  const wt = $("webtoon");
  const loadingEl = $("loading");
  const fatalEl = $("fatal");
  const topbar = $("topbar");
  const bottombar = $("bottombar");
  const seek = $("seek");
  const pageNumberEl = $("page-number");
  const toastEl = $("toast");

  const isApp = !!(window.MangaDLNative && typeof window.MangaDLNative.setReaderMode === "function");

  let chapters = [];          // oldest -> newest
  let cur = -1;               // index into chapters
  let pages = [];             // image URLs of the open chapter
  let page = 0;               // 0-based; === pages.length means "the end card" (paged modes)
  let loadGen = 0;
  let pageToken = 0;
  let markedRead = false;
  let uiVisible = false;
  let enterFrom = 0;          // +1 / -1: the next page slides in from that side
  let enterAxis = "x";

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Small helpers                                                                                                */
  /* ------------------------------------------------------------------------------------------------------------ */

  let toastTimer = null;
  function toast(text, ms = 1800) {
    toastEl.textContent = text;
    toastEl.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastEl.hidden = true; }, ms);
  }

  const isWebtoon = () => prefs.mode === "webtoon";
  const isVertical = () => prefs.mode === "vertical";
  const chLabel = (ch) => (ch ? ch.title || `Chapter ${ch.position}` : "");

  function seriesUrl() {
    if (isLocal) return `/manga-local?slug=${encodeURIComponent(slug)}&title=${encodeURIComponent(seriesTitle)}`;
    return `/manga?site=${encodeURIComponent(siteId)}&url=${encodeURIComponent(mangaUrl)}` +
      `&title=${encodeURIComponent(seriesTitle)}&thumbnail=${encodeURIComponent(thumbnail)}`;
  }

  function goBack() {
    let sameOrigin = false;
    try { sameOrigin = !!document.referrer && new URL(document.referrer).origin === location.origin; } catch (e) { /* none */ }
    if (sameOrigin && history.length > 1) history.back();
    else location.href = seriesUrl();
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Android app bridge + wake lock                                                                               */
  /* ------------------------------------------------------------------------------------------------------------ */

  function syncNative(active = true) {
    if (!isApp) return;
    try { window.MangaDLNative.setReaderMode(active && !uiVisible, active && prefs.keepAwake, active && prefs.volumeKeys); } catch (e) { /* old APK */ }
  }

  let wake = null;
  async function syncWake() {
    try {
      if (prefs.keepAwake && "wakeLock" in navigator && document.visibilityState === "visible") {
        if (!wake) {
          wake = await navigator.wakeLock.request("screen");
          wake.addEventListener("release", () => { wake = null; });
        }
      } else if (wake) {
        await wake.release();
        wake = null;
      }
    } catch (e) { /* not supported / denied */ }
  }
  document.addEventListener("visibilitychange", syncWake);
  window.addEventListener("pagehide", () => syncNative(false));
  window.onVolumeKey = (dir) => { if (dir === "up") prevPage(); else nextPage(); };

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Chapter list                                                                                                 */
  /* ------------------------------------------------------------------------------------------------------------ */

  function normalize(list) {
    return list.map((c, i) => {
      const position = c.position || i + 1;
      return isLocal
        ? { key: "file:" + c.filename, position, title: c.title || "", filename: c.filename, read: !!c.read }
        : { key: "pos:" + position, position, title: c.title || "", url: c.url || "", read: !!c.read };
    });
  }

  function findCurrent(list) {
    const pos = q.get("pos");
    const file = q.get("file");
    return list.findIndex((c) => (isLocal ? c.filename === file : String(c.position) === pos));
  }

  async function fetchChapterList() {
    const url = isLocal
      ? `/api/local-manga?slug=${encodeURIComponent(slug)}`
      : `/api/chapters?site=${encodeURIComponent(siteId)}&url=${encodeURIComponent(mangaUrl)}` +
        `&title=${encodeURIComponent(seriesTitle)}&thumbnail=${encodeURIComponent(thumbnail)}`;
    const res = await fetch(url);
    const data = await res.json();
    if (data.error && !(data.chapters || []).length) throw new Error(data.error);
    return normalize(data.chapters || []);
  }

  function fallbackChapter() {
    if (isLocal) {
      const file = q.get("file");
      return file ? normalize([{ position: 1, title: file.replace(/\.cbz$/i, ""), filename: file }]) : [];
    }
    const cu = q.get("cu");
    if (!cu) return [];
    return normalize([{ position: parseInt(q.get("pos"), 10) || 1, title: q.get("ct") || "", url: cu }]);
  }

  async function loadChapters() {
    const ctx = lsGet(CTX_KEY);
    if (ctx && Array.isArray(ctx.chapters) && ctx.chapters.length) {
      const list = normalize(ctx.chapters);
      if (findCurrent(list) >= 0) return list;
    }
    try {
      const list = await fetchChapterList();
      if (findCurrent(list) >= 0) return list;
    } catch (e) { /* fall through to the single-chapter fallback */ }
    return fallbackChapter();
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Opening a chapter                                                                                            */
  /* ------------------------------------------------------------------------------------------------------------ */

  function chapterRequest(ch) {
    const p = new URLSearchParams();
    if (isLocal) {
      p.set("slug", slug);
      p.set("filename", ch.filename);
    } else {
      p.set("site", siteId);
      p.set("chapter_url", ch.url);
      p.set("manga_url", mangaUrl);
      p.set("position", String(ch.position));
      p.set("title", ch.title || ch.url);   // same rule the downloader uses for the file name
    }
    return "/api/reader/chapter?" + p;
  }

  function showLoading(text) {
    $("loading-text").textContent = text || "Loading chapter...";
    loadingEl.hidden = false;
    fatalEl.hidden = true;
  }

  function showFatal(text, retry) {
    loadingEl.hidden = true;
    $("fatal-text").textContent = text;
    fatalEl.hidden = false;
    $("fatal-retry").onclick = retry;
  }

  function updateUrl(ch) {
    try {
      const u = new URL(location.href);
      if (isLocal) {
        u.searchParams.set("file", ch.filename);
      } else {
        u.searchParams.set("pos", String(ch.position));
        u.searchParams.set("ct", ch.title || "");
        u.searchParams.set("cu", ch.url || "");
      }
      history.replaceState(null, "", u);
    } catch (e) { /* ignore */ }
  }

  async function openChapter(index, where) {
    const gen = ++loadGen;
    cur = index;
    const ch = chapters[cur];
    updateUrl(ch);
    updateTitles();
    showLoading(`Loading ${chLabel(ch)}...`);
    let data;
    try {
      const res = await fetch(chapterRequest(ch));
      data = await res.json();
      if (!res.ok || data.error) throw new Error(data.error || `server returned ${res.status}`);
    } catch (e) {
      if (gen !== loadGen) return;
      showFatal(`Couldn't open this chapter: ${e.message || e}`, () => openChapter(index, where));
      return;
    }
    if (gen !== loadGen) return;

    pages = data.pages || [];
    markedRead = false;
    let start = 0;
    if (where === "last") {
      start = Math.max(0, pages.length - 1);
    } else if (where === "resume") {
      const pr = lsGet(PROG_KEY);
      if (pr && pr.key === ch.key && pr.page > 0 && pr.page < pages.length) start = pr.page;
    }
    loadingEl.hidden = true;
    fatalEl.hidden = true;
    buildViewer(start);
    if (prefs.chapterPopup) toast(`#${ch.position} \u00b7 ${chLabel(ch)}`, 2200);
  }

  function goNextChapter() {
    if (cur + 1 < chapters.length) openChapter(cur + 1, "first");
    else toast("That was the last chapter.");
  }
  function goPrevChapter(where = "first") {
    if (cur > 0) openChapter(cur - 1, where);
    else toast("This is the first chapter.");
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Progress                                                                                                     */
  /* ------------------------------------------------------------------------------------------------------------ */

  let saveTimer = null;
  function saveProgress() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      const ch = chapters[cur];
      if (ch) lsSet(PROG_KEY, { key: ch.key, page: Math.min(page, Math.max(0, pages.length - 1)), t: Date.now() });
    }, 300);
  }

  function maybeMarkRead() {
    if (markedRead || !pages.length || page + 1 < Math.ceil(pages.length * 0.9)) return;   // counts as read once ~90% of the pages have been seen
    markedRead = true;
    const ch = chapters[cur];
    if (!ch) return;
    ch.read = true;
    const body = isLocal ? { slug, filename: ch.filename } : { manga_url: mangaUrl, position: ch.position };
    fetch("/api/reader/mark-read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).catch(() => { markedRead = false; });
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* UI chrome                                                                                                    */
  /* ------------------------------------------------------------------------------------------------------------ */

  function updateTitles() {
    const ch = chapters[cur];
    $("series-title").textContent = seriesTitle || "Reader";
    $("chapter-title").textContent = ch ? `#${ch.position} \u00b7 ${chLabel(ch)}` : "";
    document.title = `${chLabel(ch)} - ${seriesTitle || "manga_dl"}`;
    $("prev-chapter").disabled = cur <= 0;
    $("next-chapter").disabled = cur < 0 || cur + 1 >= chapters.length;
  }

  function setUi(visible) {
    uiVisible = visible;
    topbar.hidden = bottombar.hidden = !visible;
    if (visible) updateSeek();
    updatePageNumber();
    syncNative();
  }
  const toggleUi = () => setUi(!uiVisible);

  function updateSeek() {
    const total = Math.max(1, pages.length);
    seek.max = String(total);
    seek.value = String(Math.min(page + 1, total));
    $("seek-cur").textContent = String(Math.min(page + 1, total));
    $("seek-total").textContent = String(total);
  }

  function updateInfoBar() {
    const el = $("info-bar");
    if (!el) return;
    el.hidden = !prefs.infoBar || uiVisible;
    if (el.hidden) return;
    const d = new Date();
    const t = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    const total = pages.length;
    const pct = total ? Math.round((Math.min(page + 1, total) / total) * 100) : 0;
    el.textContent = total ? `${t}  \u00b7  ${Math.min(page + 1, total)}/${total}  \u00b7  ${pct}%` : t;
  }
  setInterval(updateInfoBar, 20000);

  function updatePageNumber() {
    updateInfoBar();
    const show = prefs.pageNumber && !uiVisible && pages.length > 0 && loadingEl.hidden;
    pageNumberEl.hidden = !show;
    if (show) pageNumberEl.textContent = `${Math.min(page + 1, pages.length)} / ${pages.length}`;
  }

  function afterPageChange() {
    updateSeek();
    updatePageNumber();
    saveProgress();
    maybeMarkRead();
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Preferences -> the page                                                                                      */
  /* ------------------------------------------------------------------------------------------------------------ */

  function applyPrefs() {
    document.body.classList.remove("bg-black", "bg-gray", "bg-white", "mode-webtoon", "mode-paged", "dir-rtl");
    document.body.classList.add("bg-" + prefs.bg, isWebtoon() ? "mode-webtoon" : "mode-paged");
    if (prefs.mode === "rtl") document.body.classList.add("dir-rtl");
    pagedEl.className = "paged scale-" + prefs.scale;
    pagedEl.hidden = isWebtoon();
    wt.hidden = !isWebtoon();
    document.documentElement.style.setProperty("--wt-pad", prefs.sidePad + "%");
    document.body.classList.toggle("wt-gaps", !!prefs.webtoonGaps);
    document.body.classList.toggle("blue-on", !!prefs.blueFilter);
    document.body.classList.toggle("info-on", !!prefs.infoBar);
    document.body.classList.toggle("info-clear", !!prefs.infoBarClear);
    const f = [];
    if (prefs.brightness !== 100) f.push(`brightness(${prefs.brightness}%)`);
    if (prefs.contrast !== 100) f.push(`contrast(${prefs.contrast}%)`);
    if (prefs.grayscale) f.push("grayscale(1)");
    if (prefs.sepia) f.push("sepia(0.8)");
    if (prefs.invert) f.push("invert(1)");
    document.documentElement.style.setProperty("--img-filter", f.length ? f.join(" ") : "none");
    updateInfoBar();
    $("dim").style.opacity = String(prefs.dim / 100);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = prefs.bg === "white" ? "#ffffff" : prefs.bg === "gray" ? "#2b2b2e" : "#000000";
    syncNative();
    syncWake();
    updatePageNumber();
  }

  function renderSettings() {
    document.querySelectorAll("[data-seg]").forEach((seg) => {
      const key = seg.dataset.seg;
      seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.val === String(prefs[key])));
    });
    document.querySelectorAll("[data-toggle]").forEach((cb) => { cb.checked = !!prefs[cb.dataset.toggle]; });
    document.querySelectorAll("[data-range]").forEach((r) => { r.value = String(prefs[r.dataset.range]); });
    $("pad-val").textContent = prefs.sidePad + "%";
    $("dim-val").textContent = prefs.dim + "%";
    $("as-speed-val").textContent = prefs.autoScrollSpeed;
    $("brightness-val").textContent = prefs.brightness + "%";
    $("contrast-val").textContent = prefs.contrast + "%";
    document.querySelectorAll('[data-for="infobar"]').forEach((el) => { el.hidden = !prefs.infoBar; });
    document.querySelectorAll('[data-for="paged"]').forEach((el) => { el.hidden = isWebtoon(); });
    document.querySelectorAll('[data-for="webtoon"]').forEach((el) => { el.hidden = !isWebtoon(); });
    $("volume-switch").hidden = !isApp;
    $("fullscreen-btn").hidden = isApp || !document.fullscreenEnabled;
  }

  function wireSettings() {
    document.querySelectorAll("[data-seg]").forEach((seg) => {
      seg.addEventListener("click", (e) => {
        const b = e.target.closest("button");
        if (!b) return;
        const key = seg.dataset.seg;
        const val = b.dataset.val;
        if (prefs[key] === val) return;
        prefs[key] = val;
        savePrefs();
        applyPrefs();
        renderSettings();
        if (key === "mode" && pages.length) rebuildViewer();
        else if (key === "scale") relayoutPaged();
      });
    });
    document.querySelectorAll("[data-toggle]").forEach((cb) => {
      cb.addEventListener("change", () => {
        prefs[cb.dataset.toggle] = cb.checked;
        savePrefs();
        applyPrefs();
      });
    });
    document.querySelectorAll("[data-range]").forEach((r) => {
      r.addEventListener("input", () => {
        prefs[r.dataset.range] = parseInt(r.value, 10) || 0;
        savePrefs();
        applyPrefs();
        renderSettings();
      });
    });
    $("fullscreen-btn").addEventListener("click", () => {
      if (document.fullscreenElement) document.exitFullscreen();
      else document.documentElement.requestFullscreen().catch(() => {});
    });
    const overlay = $("settings-overlay");
    $("settings-btn").addEventListener("click", () => { renderSettings(); overlay.hidden = false; });
    $("settings-close").addEventListener("click", () => { overlay.hidden = true; });
    overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.hidden = true; });
  }

  function wireChapterSheet() {
    const overlay = $("chapters-overlay");
    const list = $("chapter-list");
    $("chapters-btn").addEventListener("click", () => {
      list.innerHTML = "";
      for (let i = chapters.length - 1; i >= 0; i--) {
        const ch = chapters[i];
        const li = document.createElement("li");
        li.className = "chapter-item" + (i === cur ? " current" : "") + (ch.read ? " is-read" : "");
        const num = document.createElement("span");
        num.className = "num";
        num.textContent = "#" + ch.position;
        const name = document.createElement("span");
        name.className = "name";
        name.textContent = chLabel(ch);
        li.append(num, name);
        if (ch.read) {
          const tag = document.createElement("span");
          tag.className = "tag";
          tag.textContent = "Read";
          li.appendChild(tag);
        }
        li.addEventListener("click", () => {
          overlay.hidden = true;
          if (i !== cur) openChapter(i, "resume");
        });
        list.appendChild(li);
      }
      overlay.hidden = false;
      const current = list.querySelector(".current");
      if (current) current.scrollIntoView({ block: "center" });
    });
    overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.hidden = true; });
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Viewer: build / rebuild                                                                                      */
  /* ------------------------------------------------------------------------------------------------------------ */

  function buildViewer(startPage) {
    page = startPage || 0;
    preloads.clear();
    endCard.hidden = true;
    img.removeAttribute("src");
    wt.textContent = "";
    wtPages = [];
    if (wtObserver) wtObserver.disconnect();
    applyPrefs();
    if (isWebtoon()) buildWebtoon();
    else goTo(page, { instant: true });
    if (isWebtoon()) goTo(page, { instant: true });
    afterPageChange();
  }

  function rebuildViewer() {
    const keep = Math.min(page, Math.max(0, pages.length - 1));
    buildViewer(keep);
  }

  function relayoutPaged() {
    if (isWebtoon() || !pages.length || page >= pages.length) return;
    requestAnimationFrame(() => { resetView(); applyView(false); });
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* End-of-chapter card                                                                                          */
  /* ------------------------------------------------------------------------------------------------------------ */

  function fillEndCard(el) {
    el.textContent = "";
    const ch = chapters[cur];
    const next = chapters[cur + 1];
    const h = document.createElement("h3");
    h.textContent = `Finished: ${chLabel(ch)}`;
    el.appendChild(h);
    const p = document.createElement("p");
    p.textContent = next ? `Next: ${chLabel(next)}` : "That was the last chapter available.";
    el.appendChild(p);
    if (next) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "rbtn rbtn--primary";
      b.textContent = "Next chapter";
      b.addEventListener("click", goNextChapter);
      el.appendChild(b);
    }
    const back = document.createElement("button");
    back.type = "button";
    back.className = "rbtn";
    back.textContent = "Back to the series";
    back.addEventListener("click", () => { location.href = seriesUrl(); });
    el.appendChild(back);
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Paged modes (left-to-right, right-to-left, vertical)                                                         */
  /* ------------------------------------------------------------------------------------------------------------ */

  const view = { s: 1, tx: 0, ty: 0 };
  const preloads = new Map();

  function preload(i) {
    if (i < 0 || i >= pages.length) return;
    const src = pages[i];
    if (preloads.has(src)) return;
    const im = new Image();
    im.decoding = "async";
    im.src = src;
    preloads.set(src, im);
    if (preloads.size > 14) preloads.delete(preloads.keys().next().value);
  }

  function metrics() {
    const vw = stage.clientWidth;
    const vh = stage.clientHeight;
    const cw = img.offsetWidth * view.s;
    const ch = img.offsetHeight * view.s;
    return { vw, vh, cw, ch, mx: Math.max(0, (cw - vw) / 2), my: Math.max(0, (ch - vh) / 2) };
  }

  function clampView() {
    const m = metrics();
    view.tx = Math.max(-m.mx, Math.min(m.mx, view.tx));
    view.ty = Math.max(-m.my, Math.min(m.my, view.ty));
  }

  function applyView(animated) {
    img.classList.toggle("anim", !!animated);
    img.style.transform = `translate(${view.tx}px, ${view.ty}px) scale(${view.s})`;
  }

  // A fresh page starts at its top, on the side you read from first (left for LTR, right for RTL).
  function resetView() {
    view.s = 1;
    const m = metrics();
    view.tx = prefs.mode === "rtl" ? -m.mx : m.mx;
    view.ty = m.my;
  }

  function showPage(i) {
    const token = ++pageToken;
    const src = pages[i];
    pageError.hidden = true;
    const onLoaded = () => {
      if (token !== pageToken) return;
      spinner.hidden = true;
      img.classList.remove("is-loading");
      resetView();
      if (enterFrom && !prefs.pageAnimation) enterFrom = 0;
      if (enterFrom) {
        const off = enterFrom * (enterAxis === "x" ? stage.clientWidth : stage.clientHeight);
        img.classList.remove("anim");
        const tx = view.tx + (enterAxis === "x" ? off : 0);
        const ty = view.ty + (enterAxis === "y" ? off : 0);
        img.style.transform = `translate(${tx}px, ${ty}px) scale(1)`;
        void img.offsetWidth;                 // flush, so the slide-in below actually animates
        enterFrom = 0;
        applyView(true);
      } else {
        applyView(false);
      }
    };
    img.onload = onLoaded;
    img.onerror = () => {
      if (token !== pageToken) return;
      spinner.hidden = true;
      $("page-error-text").textContent = `Page ${i + 1} didn't load.`;
      pageError.hidden = false;
      enterFrom = 0;
    };
    $("page-retry").onclick = () => {
      pageError.hidden = true;
      spinner.hidden = false;
      img.src = src + (src.includes("?") ? "&" : "?") + "r=" + Date.now();
    };
    if (img.getAttribute("src") === src && img.complete && img.naturalWidth) {
      onLoaded();
    } else {
      img.classList.add("is-loading");
      spinner.hidden = false;
      img.src = src;
    }
    const ahead = parseInt(prefs.preloadPages, 10);
    for (let k = 1; k <= (Number.isNaN(ahead) ? 3 : ahead); k++) preload(i + k);
    if (ahead > 0) preload(i - 1);
  }

  function showEnd() {
    pageToken++;
    spinner.hidden = true;
    pageError.hidden = true;
    fillEndCard(endCard);
    endCard.hidden = false;
  }

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Navigation (both layouts)                                                                                    */
  /* ------------------------------------------------------------------------------------------------------------ */

  let wtPages = [];
  let wtObserver = null;
  let restoreTarget = null;
  let restoreUntil = 0;

  function goTo(i, opts = {}) {
    if (!pages.length) return;
    i = Math.max(0, Math.min(isWebtoon() ? pages.length - 1 : pages.length, i));
    page = i;
    if (isWebtoon()) {
      scrollToPage(i, opts);
    } else if (i >= pages.length) {
      showEnd();
    } else {
      endCard.hidden = true;
      showPage(i);
    }
    afterPageChange();
  }

  function nextPage() {
    if (!pages.length) return;
    if (isWebtoon()) {
      const atEnd = wt.scrollTop + wt.clientHeight >= wt.scrollHeight - 4;
      if (atEnd) goNextChapter();
      else wt.scrollBy({ top: Math.round(wt.clientHeight * 0.85), behavior: "smooth" });
      return;
    }
    if (page < pages.length) goTo(page + 1);
    else goNextChapter();
  }

  function prevPage() {
    if (!pages.length) return;
    if (isWebtoon()) {
      if (wt.scrollTop <= 4) goPrevChapter("last");
      else wt.scrollBy({ top: -Math.round(wt.clientHeight * 0.85), behavior: "smooth" });
      return;
    }
    if (page > 0) goTo(page - 1);
    else goPrevChapter("last");
  }

  /* ---- Gestures on the paged viewer ---------------------------------------------------------------------------- */

  const ptrs = new Map();
  let g = null;
  let lastTap = { t: 0, x: 0, y: 0 };
  let tapTimer = null;

  function endCardOpen() { return !endCard.hidden; }

  pagedEl.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    pagedEl.setPointerCapture(e.pointerId);
    ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (ptrs.size === 1) {
      g = { mode: null, sx: e.clientX, sy: e.clientY, t: Date.now(), moved: false, tx: view.tx, ty: view.ty, dx: 0, dy: 0 };
    } else if (ptrs.size === 2 && !endCardOpen()) {
      const [a, b] = [...ptrs.values()];
      g = {
        mode: "pinch", moved: true, d0: Math.hypot(a.x - b.x, a.y - b.y) || 1,
        s0: view.s, tx0: view.tx, ty0: view.ty, cx0: (a.x + b.x) / 2, cy0: (a.y + b.y) / 2,
      };
      img.classList.remove("anim");
    } else {
      g = null;
    }
  });

  pagedEl.addEventListener("pointermove", (e) => {
    if (!ptrs.has(e.pointerId)) return;
    ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (!g) return;

    if (g.mode === "pinch" && ptrs.size >= 2) {
      const [a, b] = [...ptrs.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const s = Math.max(1, Math.min(5, g.s0 * d / g.d0));
      const vc = { x: stage.clientWidth / 2, y: stage.clientHeight / 2 };
      const p0 = { x: g.cx0 - vc.x, y: g.cy0 - vc.y };
      const pc = { x: (a.x + b.x) / 2 - vc.x, y: (a.y + b.y) / 2 - vc.y };
      // The point of the page that was under the fingers when the pinch began stays under the fingers.
      const qx = (p0.x - g.tx0) / g.s0;
      const qy = (p0.y - g.ty0) / g.s0;
      view.s = s;
      view.tx = pc.x - qx * s;
      view.ty = pc.y - qy * s;
      clampView();
      applyView(false);
      return;
    }
    if (ptrs.size !== 1) return;

    const dx = e.clientX - g.sx;
    const dy = e.clientY - g.sy;
    g.dx = dx;
    g.dy = dy;
    if (!g.moved && Math.hypot(dx, dy) > 10) {
      g.moved = true;
      const m = metrics();
      const canX = m.cw > m.vw + 1;
      const canY = m.ch > m.vh + 1;
      const horizontal = Math.abs(dx) > Math.abs(dy);
      const hasImage = !endCardOpen() && !img.classList.contains("is-loading");
      if (!hasImage) g.mode = horizontal !== isVertical() ? "swipe" : "none";
      else if (!isVertical()) g.mode = horizontal ? (canX ? "pan" : "swipe") : (canY ? "pan" : "none");
      else g.mode = !horizontal ? (canY ? "pan" : "swipe") : (canX ? "pan" : "none");
      g.axis = isVertical() ? "y" : "x";
      img.classList.remove("anim");
    }
    if (g.mode === "pan") {
      view.tx = g.tx + dx;
      view.ty = g.ty + dy;
      clampView();
      applyView(false);
    } else if (g.mode === "swipe" && !endCardOpen()) {
      const tx = g.axis === "x" ? view.tx + dx : view.tx;
      const ty = g.axis === "y" ? view.ty + dy : view.ty;
      img.style.transform = `translate(${tx}px, ${ty}px) scale(${view.s})`;
    }
  });

  function finishPointer(e, cancelled) {
    if (!ptrs.has(e.pointerId)) return;
    ptrs.delete(e.pointerId);
    const gesture = g;
    if (ptrs.size > 0) { if (gesture && gesture.mode === "pinch") g = null; return; }
    g = null;
    if (!gesture || cancelled) { applyView(true); return; }
    if (gesture.mode === "pinch") { applyView(false); return; }

    const dt = Date.now() - gesture.t;
    if (!gesture.moved && dt < 450) { onTap(e.clientX, e.clientY); return; }
    if (gesture.mode === "swipe") {
      const d = gesture.axis === "x" ? gesture.dx : gesture.dy;
      const size = gesture.axis === "x" ? stage.clientWidth : stage.clientHeight;
      const fast = Math.abs(d) / Math.max(dt, 1) > 0.5;
      if (Math.abs(d) > size * 0.18 || (fast && Math.abs(d) > 30)) {
        commitSwipe(d, size);
      } else {
        applyView(true);
      }
    }
  }
  pagedEl.addEventListener("pointerup", (e) => finishPointer(e, false));
  pagedEl.addEventListener("pointercancel", (e) => finishPointer(e, true));

  function commitSwipe(d, size) {
    const forward = ((d < 0) === (prefs.mode !== "rtl")) ? 1 : -1;
    const axis = isVertical() ? "y" : "x";
    const out = d < 0 ? -size : size;
    img.classList.add("anim");
    img.style.transform = axis === "x"
      ? `translate(${view.tx + out}px, ${view.ty}px) scale(${view.s})`
      : `translate(${view.tx}px, ${view.ty + out}px) scale(${view.s})`;
    const beforePage = page;
    const beforeChapter = cur;
    setTimeout(() => {
      enterAxis = axis;
      enterFrom = d < 0 ? 1 : -1;
      if (forward > 0) nextPage(); else prevPage();
      if (page === beforePage && cur === beforeChapter) { enterFrom = 0; applyView(true); }
    }, 150);
  }

  // The zoom button of the two-finger gesture, as a double tap.
  function toggleZoom(x, y) {
    if (endCardOpen() || img.classList.contains("is-loading")) return;
    const vc = { x: stage.clientWidth / 2, y: stage.clientHeight / 2 };
    const s2 = view.s > 1.05 ? 1 : 2.5;
    const p = { x: x - vc.x, y: y - vc.y };
    const qx = (p.x - view.tx) / view.s;
    const qy = (p.y - view.ty) / view.s;
    if (s2 === 1) {
      resetView();
    } else {
      view.s = s2;
      view.tx = p.x - qx * s2;
      view.ty = p.y - qy * s2;
      clampView();
    }
    applyView(true);
  }

  function onTap(x, y) {
    if (prefs.doubleTapZoom && !isWebtoon()) {
      const now = Date.now();
      if (tapTimer && now - lastTap.t < 300 && Math.hypot(x - lastTap.x, y - lastTap.y) < 48) {
        clearTimeout(tapTimer);
        tapTimer = null;
        toggleZoom(x, y);
        return;
      }
      lastTap = { t: now, x, y };
      tapTimer = setTimeout(() => { tapTimer = null; tapZone(x, y); }, 250);
    } else {
      tapZone(x, y);
    }
  }

  function tapZone(x, y) {
    if (uiVisible) { setUi(false); return; }
    if (!prefs.tapZones) { toggleUi(); return; }
    const w = stage.clientWidth;
    const h = stage.clientHeight;
    let zone = "menu";
    if (isWebtoon() || isVertical()) {
      const fy = y / h;
      zone = fy < 0.3 ? "prev" : fy > 0.7 ? "next" : "menu";
    } else {
      const fx = x / w;
      const left = fx < 0.3;
      const right = fx > 0.7;
      if (left || right) {
        let forward = right;                       // LTR: the right side goes forward
        if (prefs.mode === "rtl") forward = !forward;
        if (prefs.invertTaps) forward = !forward;
        zone = forward ? "next" : "prev";
      }
    }
    if (zone === "menu") toggleUi();
    else if (zone === "next") nextPage();
    else prevPage();
  }

  // Desktop: the wheel turns pages while the page fits, scrolls it when it doesn't.
  pagedEl.addEventListener("wheel", (e) => {
    if (endCardOpen()) return;
    e.preventDefault();
    const m = metrics();
    if (view.s > 1.001 || m.ch > m.vh + 1) {
      view.ty -= e.deltaY;
      view.tx -= e.deltaX;
      clampView();
      applyView(false);
      return;
    }
    if (Math.abs(e.deltaY) < 8) return;
    if (e.deltaY > 0) nextPage(); else prevPage();
  }, { passive: false });

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Webtoon (one long strip)                                                                                     */
  /* ------------------------------------------------------------------------------------------------------------ */

  function loadWtImage(w) {
    const im = w.firstChild;
    const i = parseInt(w.dataset.i, 10);
    if (im.dataset.state === "loading" || im.dataset.state === "done") return;
    im.dataset.state = "loading";
    im.onload = () => {
      im.dataset.state = "done";
      w.classList.add("loaded");
      const retry = w.querySelector(".wt-retry");
      if (retry) retry.remove();
      if (restoreTarget !== null && Date.now() < restoreUntil && wtPages[restoreTarget]) {
        wt.scrollTop = wtPages[restoreTarget].offsetTop;
      }
    };
    im.onerror = () => {
      im.dataset.state = "error";
      if (w.querySelector(".wt-retry")) return;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "rbtn wt-retry";
      b.textContent = `Page ${i + 1} failed \u2013 retry`;
      b.addEventListener("click", () => {
        b.remove();
        im.dataset.state = "";
        const src = pages[i];
        im.removeAttribute("src");
        im.src = src + (src.includes("?") ? "&" : "?") + "r=" + Date.now();
        im.dataset.state = "loading";
      });
      w.appendChild(b);
    };
    im.src = pages[i];
  }

  function buildWebtoon() {
    wt.textContent = "";
    wtPages = [];
    pages.forEach((_, i) => {
      const w = document.createElement("div");
      w.className = "wt-page";
      w.dataset.i = String(i);
      const im = document.createElement("img");
      im.alt = "";
      im.decoding = "async";
      im.draggable = false;
      w.appendChild(im);
      wt.appendChild(w);
      wtPages.push(w);
    });
    const end = document.createElement("div");
    end.className = "end-card wt-end";
    fillEndCard(end);
    wt.appendChild(end);

    if (wtObserver) wtObserver.disconnect();
    wtObserver = new IntersectionObserver((entries) => {
      entries.forEach((en) => { if (en.isIntersecting) loadWtImage(en.target); });
    }, { root: wt, rootMargin: "250% 0px 250% 0px" });
    wtPages.forEach((w) => wtObserver.observe(w));
  }

  function scrollToPage(i) {
    const w = wtPages[i];
    if (!w) return;
    for (let k = Math.max(0, i - 1); k <= Math.min(pages.length - 1, i + 2); k++) loadWtImage(wtPages[k]);
    restoreTarget = i;
    restoreUntil = Date.now() + 2500;
    wt.scrollTop = w.offsetTop;
  }

  function wtCurrentPage() {
    const mid = wt.scrollTop + wt.clientHeight * 0.4;
    let lo = 0;
    let hi = wtPages.length - 1;
    while (lo < hi) {
      const m = (lo + hi + 1) >> 1;
      if (wtPages[m].offsetTop <= mid) lo = m; else hi = m - 1;
    }
    return lo;
  }

  let wtTicking = false;
  wt.addEventListener("scroll", () => {
    if (wtTicking || !wtPages.length) return;
    wtTicking = true;
    requestAnimationFrame(() => {
      wtTicking = false;
      if (!wtPages.length) return;
      let i = wtCurrentPage();
      if (wt.scrollTop + wt.clientHeight >= wt.scrollHeight - 120) i = wtPages.length - 1;
      if (i !== page) { page = i; afterPageChange(); }
    });
  }, { passive: true });
  ["touchstart", "wheel", "pointerdown"].forEach((t) => wt.addEventListener(t, () => { restoreTarget = null; }, { passive: true }));

  wt.addEventListener("click", (e) => {
    if (e.target.closest("button")) return;
    onTap(e.clientX, e.clientY);
  });

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Keyboard                                                                                                     */
  /* ------------------------------------------------------------------------------------------------------------ */

  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key !== "Escape" && e.target && e.target.tagName === "INPUT" && e.target.type !== "range") return;
    const sheetOpen = !$("settings-overlay").hidden || !$("chapters-overlay").hidden;
    if (e.key === "Escape") {
      if (sheetOpen) { $("settings-overlay").hidden = true; $("chapters-overlay").hidden = true; }
      else if (uiVisible) setUi(false);
      else goBack();
      return;
    }
    if (sheetOpen) return;
    let rtl = prefs.mode === "rtl";
    if (prefs.ergoKeys) rtl = false;          // Right is always "next", whatever the reading mode
    if (prefs.invertNav) rtl = !rtl;
    switch (e.key) {
      case "ArrowRight": e.preventDefault(); if (isWebtoon()) break; if (rtl) prevPage(); else nextPage(); break;
      case "ArrowLeft": e.preventDefault(); if (isWebtoon()) break; if (rtl) nextPage(); else prevPage(); break;
      case "ArrowDown": e.preventDefault(); if (isWebtoon()) wt.scrollBy({ top: 120, behavior: "smooth" }); else if (isVertical()) nextPage(); break;
      case "ArrowUp": e.preventDefault(); if (isWebtoon()) wt.scrollBy({ top: -120, behavior: "smooth" }); else if (isVertical()) prevPage(); break;
      case "PageDown": e.preventDefault(); nextPage(); break;
      case "PageUp": e.preventDefault(); prevPage(); break;
      case " ": e.preventDefault(); if (e.shiftKey) prevPage(); else nextPage(); break;
      case "Home": e.preventDefault(); goTo(0); break;
      case "End": e.preventDefault(); goTo(pages.length - 1); break;
      case "m": case "M": toggleUi(); break;
      case "f": case "F":
        if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen().catch(() => {});
        break;
      case "]": goNextChapter(); break;
      case "[": goPrevChapter(); break;
      default: break;
    }
  });

  /* ------------------------------------------------------------------------------------------------------------ */
  /* Wiring + start                                                                                               */
  /* ------------------------------------------------------------------------------------------------------------ */

  /* ---- Automatic scroll, Save page, colour reset ---- */
  let auto = { on: false, raf: 0, last: 0, acc: 0, pageTimer: 0 };
  function autoStep(ts) {
    if (!auto.on) return;
    const dt = Math.min(0.1, (ts - (auto.last || ts)) / 1000);
    auto.last = ts;
    const paused = !$("settings-overlay").hidden || !$("chapters-overlay").hidden;
    if (!paused && isWebtoon()) {
      auto.acc += prefs.autoScrollSpeed * 25 * dt;       // pixels per second = speed * 25
      const whole = Math.floor(auto.acc);
      if (whole > 0) { wt.scrollTop += whole; auto.acc -= whole; }
    } else if (!paused && !isWebtoon()) {
      auto.acc += dt;
      if (auto.acc >= 12 - prefs.autoScrollSpeed) { auto.acc = 0; nextPage(); }
    }
    auto.raf = requestAnimationFrame(autoStep);
  }
  function setAuto(on) {
    auto.on = on;
    cancelAnimationFrame(auto.raf);
    auto.last = 0; auto.acc = 0;
    if (on) auto.raf = requestAnimationFrame(autoStep);
    const fab = $("auto-fab");
    fab.hidden = !(prefs.autoScrollButton && (on || $("as-enable").checked));
    fab.textContent = on ? "\u275a\u275a" : "\u25b6";
    $("as-enable").checked = on;
  }
  function currentPageSrc() {
    const i = isWebtoon() ? wtCurrentPage() : page;
    return { src: pages[Math.max(0, Math.min(i, pages.length - 1))], n: i + 1 };
  }
  async function savePage() {
    const { src, n } = currentPageSrc();
    if (!src) return;
    try {
      const blob = await (await fetch(src)).blob();
      const ext = (blob.type.split("/")[1] || "jpg").replace("jpeg", "jpg");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `${(seriesTitle || "page").replace(/[^\w\- ]+/g, "")}_${(chapters[cur] && chapters[cur].position) || 0}_p${n}.${ext}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      toast("Page saved");
    } catch (e) {
      toast("Couldn't save this page");
    }
  }
  function wireExtras() {
    $("save-page-btn").addEventListener("click", savePage);
    $("as-enable").addEventListener("change", (e) => setAuto(e.target.checked));
    $("auto-fab").addEventListener("click", () => setAuto(!auto.on));
    $("color-reset").addEventListener("click", () => {
      Object.assign(prefs, { brightness: 100, contrast: 100, grayscale: false, sepia: false, invert: false, blueFilter: false });
      savePrefs(); applyPrefs(); renderSettings();
    });
  }
  wireExtras();

  $("back-btn").addEventListener("click", goBack);
  $("fatal-back").addEventListener("click", goBack);
  $("prev-chapter").addEventListener("click", () => goPrevChapter("first"));
  $("next-chapter").addEventListener("click", goNextChapter);
  let seekFrame = 0;
  seek.addEventListener("input", () => {
    $("seek-cur").textContent = seek.value;
    cancelAnimationFrame(seekFrame);
    seekFrame = requestAnimationFrame(() => goTo(parseInt(seek.value, 10) - 1, { instant: true }));
  });
  window.addEventListener("resize", () => { if (!isWebtoon() && pages.length && page < pages.length) relayoutPaged(); });
  wireSettings();
  wireChapterSheet();

  async function start() {
    applyPrefs();
    if (!isLocal && !mangaUrl) {
      showFatal("Missing series link -- go back and open a chapter from its series page.", goBack);
      return;
    }
    showLoading("Loading...");
    chapters = await loadChapters();
    cur = findCurrent(chapters);
    if (cur < 0) {
      showFatal("Couldn't find that chapter.", () => location.reload());
      return;
    }
    openChapter(cur, "resume");
  }
  start();
})();
