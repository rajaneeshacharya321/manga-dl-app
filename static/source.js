/*
 * The /source?site=<id> page. Two states:
 *   - default: that source's own "latest" home feed
 *     (GET /api/source/<id>/home?page=N), paginated -- keeps fetching
 *     successive pages as the user scrolls near the bottom, until a page
 *     comes back empty (exhausted) or {"supported": false}.
 *   - after using the scoped search box: that source's search results
 *     (GET /api/source/<id>/search?q=...) -- this endpoint is NOT paginated,
 *     the full result list comes back in one response, so instead of
 *     dumping every tile into the DOM at once we reveal it in batches as
 *     the user scrolls, same batch-reveal idea as app.js's horizontal
 *     per-site rows, just vertical here.
 *
 * home_fn isn't implemented for every site yet (see sites.py) -- the home
 * endpoint responds {"supported": false} for those, and this page shows an
 * explicit "browse isn't available for this source yet, try search" note
 * rather than a misleading empty grid.
 */

const BATCH_SIZE = 12;

const params = new URLSearchParams(location.search);
const siteId = params.get("site") || "";

const nameEl = document.getElementById("source-name");
const statusEl = document.getElementById("source-status");
const grid = document.getElementById("source-grid");
const form = document.getElementById("source-search-form");
const input = document.getElementById("source-search-input");
const tileTemplate = document.getElementById("tile-template").firstElementChild;

let siteName = siteId;

// Feed state -- reset at the top of loadHome()/loadSearch() each time, and
// used by the shared sentinel/observer machinery below regardless of which
// mode (paginated home vs batch-reveal search) is currently active.
let mode = null; // "home" | "search"
let homePage = 0; // next page to fetch, 0-based counter of pages already loaded
let homeExhausted = false;
let homeLoading = false;
let searchResults = [];
let searchRevealed = 0;
let sentinel = null;
let observer = null;

// The "Titles" selector (static/titles.js): how many titles a search tries.
// searchGen is bumped by every loadHome()/loadSearch(); a search response that
// arrives after another search (or the home feed) took over is dropped.
let searchGen = 0;
let currentSearchQuery = "";

TitleMode.mount(document.getElementById("title-mode"), {
  noteEl: document.getElementById("title-mode-note"),
  onChange: () => {
    // Picking another mode re-runs the search that's on screen. On the home
    // feed there is nothing to re-run: the choice just applies to the next search.
    if (mode === "search" && currentSearchQuery) {
      loadSearch(currentSearchQuery);
    }
  },
});

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const q = input.value.trim();
  const qs = new URLSearchParams({ site: siteId });
  if (q) qs.set("q", q);
  history.pushState({ q }, "", `/source?${qs.toString()}`);
  if (q) loadSearch(q);
  else loadHome();
});

init();

async function init() {
  if (!siteId) {
    statusEl.textContent = "No source selected -- go back to Explore and pick one.";
    return;
  }
  try {
    const res = await fetch("/api/sites");
    const sites = await res.json();
    const site = sites.find((s) => s.id === siteId);
    if (site) siteName = site.name;
  } catch (err) {
    // Falls back to the raw id in the title -- not worth blocking on.
  }
  nameEl.textContent = siteName;
  document.title = `${siteName} - manga_dl`;
  const initialQuery = params.get("q");
  if (initialQuery && initialQuery.trim()) {
    input.value = initialQuery.trim();
    loadSearch(initialQuery.trim());
  } else {
    loadHome();
  }
}

function resetFeed() {
  teardownSentinel();
  clearNetProblem();
  grid.innerHTML = "";
  homePage = 0;
  homeExhausted = false;
  homeLoading = false;
  searchResults = [];
  searchRevealed = 0;
}

// Cloudflare check / blocked / unreachable on this one source: same Solve / Open window / Retry actions the Search page shows per site
// (app.js renderNetProblem), using the same /api/solve endpoints, so the check can be solved right here and the search or feed re-run.
let netBox = null;

function clearNetProblem() {
  if (netBox) {
    netBox.remove();
    netBox = null;
  }
}

function showNetProblem(payload, retryFn) {
  clearNetProblem();
  teardownSentinel();
  netBox = document.createElement("div");
  netBox.className = "net-problem net-" + payload.state;
  const text = document.createElement("span");
  const actions = document.createElement("span");
  actions.className = "net-actions";
  netBox.appendChild(text);
  netBox.appendChild(actions);
  statusEl.after(netBox);

  const mkBtn = (label, fn) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "net-btn";
    b.textContent = label;
    b.addEventListener("click", () => fn(b));
    actions.appendChild(b);
    return b;
  };

  const runSolve = async (btn, solveMode) => {
    const label = btn.textContent;
    const buttons = Array.from(actions.querySelectorAll("button"));
    buttons.forEach((b) => { b.disabled = true; });
    btn.textContent = "Solving...";
    text.textContent = solveMode === "window"
      ? "Opening the check window..."
      : "Checking in the background, no window yet (up to 25 s). If it can't pass by itself, a window opens.";
    let alive = true;
    (async () => {
      while (alive) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        if (!alive) return;
        try {
          const s = await (await fetch(`/api/solve/${encodeURIComponent(siteId)}/status`)).json();
          if (s.stage === "window") text.textContent = "A window is open on the site. Tick the check there; it closes by itself. Not visible? Look for \"Solve the check\" in the taskbar.";
        } catch (e) { /* the solve request itself reports real failures */ }
      }
    })();
    let r = null;
    try {
      const res = await fetch(`/api/solve/${encodeURIComponent(siteId)}${solveMode === "window" ? "?mode=window" : ""}`, { method: "POST" });
      r = await res.json();
    } catch (e) { r = { ok: false, message: String(e) }; }
    alive = false;
    if (r && r.native && window.MangaDLNative) {
      // Android app: the check runs in a native browser screen that reports back by itself.
      window.MangaDLNative.solve(siteId, r.open_url);
      buttons.forEach((b) => { b.disabled = false; });
      btn.textContent = label;
      text.textContent = "Tick the check on the page that opened. When it closes, tap Retry.";
      return;
    }
    if (r && r.ok) {
      text.textContent = r.silent ? "Passed the check automatically. Loading..." : "Check passed. Loading...";
      retryFn();
    } else {
      buttons.forEach((b) => { b.disabled = false; });
      btn.textContent = label;
      text.textContent = (r && r.message) || "The check wasn't solved.";
    }
  };

  if (payload.state === "captcha") {
    statusEl.textContent = `${siteName} needs a check`;
    text.textContent = "This site requires solving a captcha to continue.";
    mkBtn("Solve", (btn) => runSolve(btn, "auto"));
    mkBtn("Open window", (btn) => runSolve(btn, "window"));
  } else if (payload.state === "blocked") {
    statusEl.textContent = `${siteName} blocked the request`;
    text.textContent = "The site refused the request (blocked by the server).";
    if (payload.solve_url) mkBtn("Try solving", (btn) => runSolve(btn, "auto"));
  } else {
    statusEl.textContent = `Couldn't reach ${siteName}`;
    text.textContent = "Couldn't be reached.";
  }
  mkBtn("Retry", () => retryFn());
}

async function loadHome() {
  mode = "home";
  searchGen++; // a search response still on its way must not draw over the feed
  currentSearchQuery = "";
  TitleMode.idle();
  resetFeed();
  statusEl.textContent = "Loading...";
  await loadNextHomePage();
}

async function loadNextHomePage() {
  if (mode !== "home" || homeExhausted || homeLoading) return;
  homeLoading = true;
  const page = homePage + 1;
  try {
    const res = await fetch(`/api/source/${encodeURIComponent(siteId)}/home?page=${page}`);
    const data = await res.json();

    if (data.supported === false) {
      homeExhausted = true;
      statusEl.textContent =
        `Browsing ${siteName}'s home feed isn't wired up yet -- use the search box above instead.`;
      teardownSentinel();
      return;
    }
    if (data.error && page === 1) {
      homeExhausted = true;
      if (data.state) { showNetProblem(data, () => loadHome()); return; }
      statusEl.textContent = `Couldn't load ${siteName}: ${data.error}`;
      teardownSentinel();
      return;
    }

    const results = data.results || [];
    homePage = page;

    if (results.length === 0) {
      homeExhausted = true;
      if (page === 1 && data.state) { showNetProblem(data, () => loadHome()); return; }
      if (page === 1) {
        statusEl.textContent = `Nothing showed up on ${siteName}'s home feed.`;
      } else {
        statusEl.textContent = `${grid.children.length} title${grid.children.length === 1 ? "" : "s"} -- that's everything.`;
      }
      teardownSentinel();
      return;
    }

    results.forEach((item, i) => grid.appendChild(buildTile(item, i)));
    statusEl.textContent = `${grid.children.length} title${grid.children.length === 1 ? "" : "s"}`;
    setUpSentinel(loadNextHomePage);
  } catch (err) {
    // A transient failure on page 2+ shouldn't nuke what's already loaded --
    // just stop advancing and let the sentinel's next intersection retry.
    if (page === 1) {
      homeExhausted = true;
      statusEl.textContent = `Couldn't reach the server: ${err}`;
      teardownSentinel();
    }
  } finally {
    homeLoading = false;
  }
}

async function loadSearch(query) {
  mode = "search";
  const gen = ++searchGen;
  currentSearchQuery = query;
  resetFeed();
  TitleMode.resetTitles();
  statusEl.textContent = `Searching ${siteName}...`;
  try {
    const qs = TitleMode.params(new URLSearchParams({ q: query }));
    const res = await fetch(`/api/source/${encodeURIComponent(siteId)}/search?${qs.toString()}`);
    const data = await res.json();
    if (gen !== searchGen) return;
    TitleMode.setTitles(data.titles);
    TitleMode.finish();
    if (data.error) {
      if (data.state) { showNetProblem(data, () => loadSearch(query)); return; }
      statusEl.textContent = `Search failed: ${data.error}`;
      return;
    }
    searchResults = data.results || [];
    if (searchResults.length === 0) {
      if (data.state) { showNetProblem(data, () => loadSearch(query)); return; }
      statusEl.textContent = `No matches for "${query}" on ${siteName}.`;
      return;
    }
    statusEl.textContent = `${searchResults.length} title${searchResults.length === 1 ? "" : "s"}`;
    revealNextSearchBatch();
  } catch (err) {
    if (gen !== searchGen) return;
    TitleMode.finish();
    statusEl.textContent = `Couldn't reach the server: ${err}`;
  }
}

function revealNextSearchBatch() {
  if (mode !== "search") return;
  const next = searchResults.slice(searchRevealed, searchRevealed + BATCH_SIZE);
  next.forEach((item, i) => grid.appendChild(buildTile(item, searchRevealed + i)));
  searchRevealed += next.length;

  if (searchRevealed >= searchResults.length) {
    teardownSentinel();
  } else {
    setUpSentinel(() => {
      revealNextSearchBatch();
      return Promise.resolve();
    });
  }
}

// Shared by both feed modes: appends a bottom sentinel and (re)watches it,
// calling loadMore() once it scrolls near into view. loadMore is expected
// to remove/replace the sentinel itself via teardownSentinel + a fresh
// setUpSentinel call once it has more to show (or leave it torn down if
// the feed is exhausted).
function setUpSentinel(loadMore) {
  teardownSentinel();
  sentinel = document.createElement("div");
  sentinel.className = "v-sentinel";
  grid.after(sentinel);

  observer = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) {
      observer.disconnect();
      loadMore();
    }
  }, { rootMargin: "600px 0px" });
  observer.observe(sentinel);
}

function teardownSentinel() {
  if (observer) {
    observer.disconnect();
    observer = null;
  }
  if (sentinel) {
    sentinel.remove();
    sentinel = null;
  }
}

function buildTile(item, batchIndex) {
  const tile = tileTemplate.cloneNode(true);
  tile.hidden = false;

  const qs = new URLSearchParams({ site: siteId, url: item.url, title: item.title });
  if (item.thumbnail) qs.set("thumbnail", item.thumbnail);
  tile.href = `/manga?${qs.toString()}`;
  tile.title = item.title;
  tile.querySelector(".card-title").textContent = item.title;

  if (item.thumbnail) {
    setTileCoverImage(tile, item.thumbnail);
  } else {
    tile.querySelector(".card-cover-title").textContent = item.title;
    fetchThumbnailLazily(item.url, tile, batchIndex);
  }
  return tile;
}

function setTileCoverImage(tile, thumbnailUrl) {
  const img = document.createElement("img");
  img.src = thumbnailUrl;
  img.alt = "";
  img.loading = "lazy";
  img.style.width = "100%";
  img.style.height = "100%";
  img.style.objectFit = "cover";
  img.style.borderRadius = "inherit";
  const cover = tile.querySelector(".card-cover");
  cover.textContent = "";
  cover.appendChild(img);
}

const THUMBNAIL_STAGGER_MS = 70;

async function fetchThumbnailLazily(itemUrl, tile, batchIndex = 0) {
  if (batchIndex > 0) {
    await new Promise((resolve) => setTimeout(resolve, Math.min(batchIndex, 12) * THUMBNAIL_STAGGER_MS));
  }
  try {
    const res = await fetch(`/api/thumbnail?url=${encodeURIComponent(itemUrl)}`);
    const data = await res.json();
    if (data.thumbnail) {
      setTileCoverImage(tile, data.thumbnail);
      // Same fix as app.js: the tile's href was built before this lazy
      // lookup resolved, so patch the thumbnail into it now so clicking
      // through still carries it to /manga (and on to cache_cover_image).
      const url = new URL(tile.href, window.location.origin);
      url.searchParams.set("thumbnail", data.thumbnail);
      tile.href = `${url.pathname}${url.search}`;
    }
  } catch (err) {
    // Silent, same as app.js -- a missing cover isn't worth surfacing.
  }
}

// Covers the browser cannot load itself (Cloudflare-protected image hosts, hotlink checks): retry once through the server, which holds the
// site's saved clearance. One delegated listener covers every <img> on the page, whichever code created it.
if (!window.__imgProxyFallback) {
  window.__imgProxyFallback = true;
  document.addEventListener("error", (ev) => {
    const img = ev.target;
    if (!(img instanceof HTMLImageElement) || img.dataset.proxied) return;
    const src = img.currentSrc || img.src;
    if (!/^https?:/i.test(src) || src.startsWith(window.location.origin)) return;
    img.dataset.proxied = "1";
    img.src = "/api/img?url=" + encodeURIComponent(src);
  }, true);
}
