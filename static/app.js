/*
 * Two independent lazy-reveal mechanisms, matching how this is meant to feel:
 *
 * 1. VERTICAL, two phases -- rows are only ever built right before they
 *    start loading, so the DOM (and the scrollable page) never has more
 *    rows in it than have actually started fetching. Nothing about this is
 *    tied to scroll position; it's purely time-sequenced:
 *
 *      Phase 1 (parallel):   the first INITIAL_PARALLEL_SITES rows are
 *                            built and their searches fired off together.
 *      Phase 2 (sequential): once ALL of phase 1 has settled (every one of
 *                            those searches has either succeeded or
 *                            failed), the remaining sites are revealed and
 *                            fetched strictly one at a time -- the next
 *                            row isn't even built until the previous one's
 *                            fetch has fully settled, success or failure,
 *                            it doesn't matter which.
 *
 *    See startAllSites(). This keeps a handful of slow/dead sites
 *    (unavoidable once you're searching hundreds of unverified ones, see
 *    sites.py) from either (a) all firing at once and drowning the
 *    browser/network, or (b) several dead ones queued in parallel all
 *    eating a timeout at once the way the old bounded-concurrency queue
 *    could.
 *
 * 2. HORIZONTAL: a site's search is NOT paginated or capped -- we fetch its
 *    full result list in one call -- but we only render a batch of cards at
 *    a time into the DOM, revealing more as the user scrolls that row
 *    sideways. This is what "uncapped but not infinite" means in practice:
 *    the underlying data has a hard end (the site's real result count), we
 *    just don't pay the DOM/layout cost of all of it until it's asked for.
 */

// Within each site's row, results are revealed in batches of 9 -- first 9
// cards render immediately once that site's search resolves, then 9 more
// each time the user scrolls that row's track sideways past the sentinel
// (setUpHorizontalReveal).
const BATCH_SIZE = 9;

// Phase 1 of the vertical reveal: this many sites are shown and searched
// together, right at the start, before anything else appears. Everything
// past this point is revealed one at a time (phase 2) -- see startAllSites.
const INITIAL_PARALLEL_SITES = 4;

// Cap on how many past searches' results we keep cached in sessionStorage
// for instant back-navigation (see Task 2 below) -- without a cap this
// would grow unboundedly across a long browsing session. Oldest entries
// are evicted first.
const SEARCH_CACHE_LIMIT = 20;
const SEARCH_CACHE_PREFIX = "manga_dl:search-cache:";
const SEARCH_CACHE_INDEX_KEY = "manga_dl:search-cache-index";

// A cache entry older than this is treated as a miss -- a site that failed
// once (e.g. a dropped mobile request) used to stay cached as "unavailable"
// for that query forever, since nothing ever invalidated it. 10 minutes is
// long enough to still make Back-navigation feel instant, short enough that
// a transient failure doesn't outlive the network hiccup that caused it.
const SEARCH_CACHE_TTL_MS = 10 * 60 * 1000;

const rowsEl = document.getElementById("rows");
const rowTemplate = document.getElementById("row-template").firstElementChild;
const cardTemplate = document.getElementById("card-template").firstElementChild;
const form = document.getElementById("search-form");
const input = document.getElementById("search-input");
const titleModeHost = document.getElementById("title-mode");
const titleModeNote = document.getElementById("title-mode-note");

let currentQuery = "";
// Which search is on screen: bumped by every startSearch(). Everything that
// continues after an await compares the number it started with against this
// one and drops its work when they differ -- a new query, another Titles
// mode, or the same search started again. (The old guard compared the query
// plus the alt-titles toggle, which couldn't tell "mode flipped and flipped
// back while a request was in flight" from "still the same search".)
let searchGen = 0;
// TitleMode.key() of the mode the current search runs under.
let currentModeKey = TitleMode.key();
let siteList = [];

// Sites the server held back from the automatic pass (see site_health.
// plan_search) -- searched only if the person asks, via the footer button.
let moreSites = [];
let moreRunning = false;
let moreRemaining = 0;
let autoPhaseDone = false;
// Names of sites whose row was collapsed because it had no matches / failed.
let hiddenNames = [];
let footerEl = null;
const MORE_SITES_CONCURRENCY = 4;

function resetSearchState() {
  moreSites = [];
  moreRunning = false;
  moreRemaining = 0;
  autoPhaseDone = false;
  hiddenNames = [];
  if (!footerEl) {
    footerEl = document.createElement("div");
    footerEl.className = "search-footer";
    rowsEl.after(footerEl);
  }
  footerEl.innerHTML = "";
}

function updateFooter() {
  if (!footerEl) return;
  footerEl.innerHTML = "";

  // (Developer-style "N sites had no matches" note removed on purpose;
  // empty/unreachable rows still collapse silently.)

  if (moreRunning) {
    const p = document.createElement("p");
    p.className = "hint search-footer-note";
    p.textContent = "Searching more sites\u2026";
    footerEl.appendChild(p);
  }
}

// A row with nothing to show (no matches, or the site errored) is removed
// instead of leaving a blank strip on the page -- it's counted in the footer.
function collapseRow(row, reason) {
  const nameEl = row.querySelector(".site-name");
  const name = nameEl ? nameEl.textContent : "site";
  hiddenNames.push(reason ? `${name} (${reason})` : name);
  row.remove();
  updateFooter();
}

async function searchMoreSites() {
  const gen = searchGen;
  const queue = moreSites.splice(0);
  moreRunning = true;
  moreRemaining = queue.length;
  updateFooter();

  const worker = async () => {
    while (queue.length > 0) {
      if (gen !== searchGen) return;
      const site = queue.shift();
      const row = buildSiteRow(site);
      rowsEl.appendChild(row);
      await loadSite(site, row, gen);
      if (gen !== searchGen) return;
      moreRemaining = queue.length;
      updateFooter();
    }
  };
  await Promise.allSettled(Array.from({ length: MORE_SITES_CONCURRENCY }, worker));

  if (gen === searchGen) {
    moreRunning = false;
    updateFooter();
  }
}

// The "Titles" selector (static/titles.js): how many titles each site is
// searched under -- the title as typed (the default, one request per site),
// plus an English and the native title, or a custom number of the most
// popular ones. The choice is remembered across visits; picking another one
// re-runs the current search under it (the session cache below is keyed by
// mode, so going back to a mode that was searched in the last few minutes is
// instant).
TitleMode.mount(titleModeHost, {
  noteEl: titleModeNote,
  onChange: () => {
    if (currentQuery) {
      startSearch(currentQuery);
    }
  },
});

form.addEventListener("submit", (e) => {
  e.preventDefault();
  const query = input.value.trim();
  if (!query) return;
  // Without this, hitting Back after opening a manga from these results
  // returned to a bare /search with no query -- there was no history
  // entry that actually recorded what was searched. Pushing the query
  // into the URL means the back-navigation restores this exact page
  // (the handoffQuery check below re-runs the search on load/restore).
  history.pushState({ q: query }, "", `/search?q=${encodeURIComponent(query)}`);
  startSearch(query);
});

// Lets other pages (Explore's search box, or the browser's own Back/
// Forward navigation restoring a previous /search?q=... URL) hand off a
// query instead of duplicating this page's own search logic.
const handoffQuery = new URLSearchParams(location.search).get("q");
if (handoffQuery && handoffQuery.trim()) {
  input.value = handoffQuery.trim();
  startSearch(handoffQuery.trim());
}

// Forward/Back between two /search?q=... states in the SAME tab (no full
// reload -- e.g. the user never left this page) needs its own handler,
// since the initial handoffQuery check above only runs once at page load.
window.addEventListener("popstate", () => {
  const q = new URLSearchParams(location.search).get("q");
  if (q && q.trim() && q.trim() !== currentQuery) {
    input.value = q.trim();
    startSearch(q.trim());
  } else if (!(q && q.trim()) && currentQuery) {
    // Back from the results to the bare /search: show the page as it was before the search was made.
    searchGen++;                       // abandon any search still running
    currentQuery = "";
    input.value = "";
    rowsEl.innerHTML = "";
    resetSearchState();
    TitleMode.resetTitles();
    TitleMode.idle();
  }
});

/* ------------------------------------------------------------------ */
/* Task 2: cache results per query in sessionStorage so Back restores   */
/* instantly instead of re-searching every site from scratch.           */
/* ------------------------------------------------------------------ */

function cacheKeyFor(query, modeKey) {
  // The Titles mode changes which results come back and how they're ranked,
  // so a cache entry for one mode must never be served for another -- the
  // mode is part of the key.
  return `${SEARCH_CACHE_PREFIX}${modeKey}:${query}`;
}

function readSearchCache(query, modeKey) {
  try {
    const key = cacheKeyFor(query, modeKey);
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    const entry = JSON.parse(raw);
    if (typeof entry.savedAt === "number" && Date.now() - entry.savedAt > SEARCH_CACHE_TTL_MS) {
      // Expired -- drop it so it doesn't linger in the index either.
      sessionStorage.removeItem(key);
      return null;
    }
    return entry;
  } catch (err) {
    return null;
  }
}

function touchCacheIndex(key) {
  try {
    let index = JSON.parse(sessionStorage.getItem(SEARCH_CACHE_INDEX_KEY) || "[]");
    index = index.filter((k) => k !== key);
    index.push(key);
    while (index.length > SEARCH_CACHE_LIMIT) {
      const evicted = index.shift();
      sessionStorage.removeItem(evicted);
    }
    sessionStorage.setItem(SEARCH_CACHE_INDEX_KEY, JSON.stringify(index));
  } catch (err) {
    // sessionStorage full or unavailable (e.g. private browsing) -- caching
    // is a nice-to-have, never worth failing the search over.
  }
}

function writeSearchCache(query, modeKey, entry) {
  const key = cacheKeyFor(query, modeKey);
  try {
    sessionStorage.setItem(key, JSON.stringify(entry));
    touchCacheIndex(key);
  } catch (err) {
    // Same as above -- silently give up on caching this one.
  }
}

// Updates just one site's slice of the cache entry for the current query,
// so a partial cache (some sites still loading) is still useful if the
// user navigates away before every site finishes.
function updateSiteCache(query, modeKey, siteId, payload) {
  // savedAt is only set the first time an entry is created for this query
  // (readSearchCache returning null) -- later per-site updates as other
  // sites resolve reuse the same timestamp, otherwise the TTL would keep
  // resetting itself on every write and never actually expire.
  const existing = readSearchCache(query, modeKey) || { sites: {}, scrollY: 0, savedAt: Date.now() };
  existing.sites[siteId] = payload;
  writeSearchCache(query, modeKey, existing);
}

function saveScrollPosition() {
  if (!currentQuery) return;
  const existing = readSearchCache(currentQuery, currentModeKey);
  if (!existing) return;
  existing.scrollY = window.scrollY;
  writeSearchCache(currentQuery, currentModeKey, existing);
}

// Save scroll position right before the user actually leaves the page (a
// card click, or any other navigation) so a later Back can restore it.
// "pagehide" fires reliably for both a normal navigation and the
// back/forward-cache case, unlike "beforeunload".
window.addEventListener("pagehide", saveScrollPosition);

async function startSearch(query, { skipCache = false } = {}) {
  currentQuery = query;
  currentModeKey = TitleMode.key();
  const gen = ++searchGen;
  rowsEl.innerHTML = "";
  resetSearchState();
  TitleMode.resetTitles();

  let sites;
  try {
    const res = await fetch("/api/sites");
    sites = await res.json();
  } catch (err) {
    if (gen !== searchGen) return;
    rowsEl.innerHTML = `<p class="error-note">Couldn't reach the server: ${escapeHtml(String(err))}</p>`;
    TitleMode.idle();
    return;
  }
  // Another search (or another Titles mode) started while the site list was
  // loading -- it owns the page now.
  if (gen !== searchGen) return;

  siteList = sites;
  if (siteList.length === 0) {
    rowsEl.innerHTML = `<p class="hint">No sites configured yet.</p>`;
    TitleMode.idle();
    return;
  }

  const cached = skipCache ? null : readSearchCache(query, currentModeKey);
  if (cached) {
    restoreFromCache(cached, gen);
    return;
  }

  startAllSites(gen);
}

/* ------------------------------------------------------------------ */
/* Two-phase vertical reveal (see header comment). A row is only ever   */
/* built right before its search fires -- never all up front -- so the  */
/* page is only ever as tall/scrollable as what's actually loading or   */
/* already loaded.                                                      */
/* ------------------------------------------------------------------ */

async function startAllSites(gen) {
  // Only the sites the server marked "auto" are searched right away; the
  // rest wait behind the footer button (see moreSites / searchMoreSites).
  const autoSites = siteList.filter((s) => s.auto !== false);
  moreSites = siteList.filter((s) => s.auto === false);

  const initialSites = autoSites.slice(0, INITIAL_PARALLEL_SITES);
  const restSites = autoSites.slice(INITIAL_PARALLEL_SITES);

  // Phase 1: build + fire the first batch together, then wait for every
  // one of them to settle (success or failure) before phase 2 starts.
  await Promise.allSettled(
    initialSites.map((site) => {
      const row = buildSiteRow(site);
      rowsEl.appendChild(row);
      return loadSite(site, row, gen);
    })
  );

  // If the user kicked off a different search (or picked another Titles
  // mode) while phase 1 was still in flight, this chain is stale -- stop
  // here instead of continuing to reveal rows for a search that's no longer
  // on screen.
  if (gen !== searchGen) return;

  // Phase 2: strictly one at a time. The next row isn't built (and its
  // fetch isn't fired) until the previous one has fully settled, whether
  // it succeeded or failed -- no scroll-position dependency at all.
  for (const site of restSites) {
    if (gen !== searchGen) return;
    const row = buildSiteRow(site);
    rowsEl.appendChild(row);
    await loadSite(site, row, gen);
  }

  if (gen !== searchGen) return;
  autoPhaseDone = true;
  updateFooter();
  // The held-back sites are searched automatically too, right after the main
  // pass -- no button, the search runs to the end of the list.
  if (moreSites.length > 0) await searchMoreSites();
  if (gen !== searchGen) return;
  TitleMode.finish();
}

async function restoreFromCache(cached, gen) {
  // Sites with real cached data are rows worth building immediately --
  // this is what makes Back feel instant, and it's not the "empty rows
  // piled up front to back" problem the two-phase reveal exists to avoid,
  // since these already have actual results in them, not a loading
  // skeleton.
  const needsRefetch = [];
  // Every site of one search reports the same title list; show it from the
  // first cached site that has one.
  let titlesShown = false;
  siteList.forEach((site) => {
    const cachedSite = cached.sites && cached.sites[site.id];
    // A cached error/empty result is re-fetched below -- it might have
    // been a transient failure (dropped mobile request, flaky wifi) that
    // would just succeed now, and there's no reason to keep showing
    // "unavailable" once the network has recovered.
    // A cached EMPTY result is a real answer for this query -- keep it
    // (counted in the footer) instead of re-querying that site on every
    // Back navigation. Only cached errors are retried.
    if (cachedSite && !cachedSite.error && !cachedSite.state) {
      if (!titlesShown) titlesShown = TitleMode.setTitles(cachedSite.titles);
      if ((cachedSite.results || []).length > 0) {
        const row = buildSiteRow(site);
        rowsEl.appendChild(row);
        renderSiteResult(row, cachedSite, site.id);
      } else {
        hiddenNames.push(site.name);
      }
    } else if (site.auto !== false) {
      needsRefetch.push(site);
    } else {
      moreSites.push(site);
    }
  });

  // Restore scroll position after the (synchronous) render above has laid
  // out the page. A rAF tick lets the browser paint the restored cards
  // first so this actually lands where it should.
  if (typeof cached.scrollY === "number") {
    requestAnimationFrame(() => window.scrollTo(0, cached.scrollY));
  }

  // Everything that needs a real network refetch follows the exact same
  // two-phase reveal as a fresh search (see startAllSites): first
  // INITIAL_PARALLEL_SITES together, then the rest one at a time -- rows
  // for these are only built as each one is about to actually load.
  const initial = needsRefetch.slice(0, INITIAL_PARALLEL_SITES);
  const rest = needsRefetch.slice(INITIAL_PARALLEL_SITES);

  await Promise.allSettled(
    initial.map((site) => {
      const row = buildSiteRow(site);
      rowsEl.appendChild(row);
      return loadSite(site, row, gen);
    })
  );

  if (gen !== searchGen) return;

  for (const site of rest) {
    if (gen !== searchGen) return;
    const row = buildSiteRow(site);
    rowsEl.appendChild(row);
    await loadSite(site, row, gen);
  }

  if (gen !== searchGen) return;
  autoPhaseDone = true;
  updateFooter();
  if (moreSites.length > 0) await searchMoreSites();
  if (gen !== searchGen) return;
  TitleMode.finish();
}

function buildSiteRow(site) {
  const row = rowTemplate.cloneNode(true);
  row.hidden = false;
  row.dataset.siteId = site.id;
  row.querySelector(".site-name").textContent = site.name;
  row.querySelector(".site-status").textContent = "loading...";

  const track = row.querySelector(".site-track");
  const skeleton = document.createElement("div");
  skeleton.className = "skeleton-track";
  for (let i = 0; i < 5; i++) {
    const c = document.createElement("div");
    c.className = "skeleton-card";
    skeleton.appendChild(c);
  }
  track.appendChild(skeleton);

  return row;
}

async function loadSite(site, row, gen) {
  // Taken before the await: these belong to the search this call was started
  // for, which is the one `gen` stands for.
  const query = currentQuery;
  const modeKey = currentModeKey;

  let data;
  try {
    const qs = TitleMode.params(new URLSearchParams({ q: query }));
    const res = await fetch(`/api/search/${encodeURIComponent(site.id)}?${qs.toString()}`);
    data = await res.json();
  } catch (err) {
    const payload = { error: String(err) };
    // Stale-response guard: if another search (or another Titles mode) took
    // over the page while this fetch was in flight, don't render a slower
    // site's late-arriving result over it. The result is still cached, under
    // the query + mode it belongs to.
    if (gen === searchGen) {
      renderSiteResult(row, payload, site.id);
    }
    updateSiteCache(query, modeKey, site.id, payload);
    return;
  }

  // "titles" is what the server really searched this site under (an empty
  // list for a scraper that doesn't go through smart_search()).
  // state/solve/solve_url: the server saw Cloudflare or a dead connection (netguard.py) -- the row says so instead of vanishing.
  const net = data.state ? { state: data.state, solve: !!data.solve, solve_url: data.solve_url || "" } : {};
  const payload = data.error
    ? { error: data.error, ...net }
    : { results: data.results || [], titles: Array.isArray(data.titles) ? data.titles : [], ...net };
  if (gen === searchGen) {
    TitleMode.setTitles(payload.titles);
    renderSiteResult(row, payload, site.id);
  }
  updateSiteCache(query, modeKey, site.id, payload);
}

// Shared by both a fresh /api/search/<id> response and a sessionStorage
// cache-hit restore, so the two code paths render identically.
function renderSiteResult(row, payload, siteId) {
  const statusEl = row.querySelector(".site-status");
  const track = row.querySelector(".site-track");
  track.innerHTML = "";

  const siteInfo = siteList.find((s) => s.id === siteId);
  if (siteInfo && siteInfo.login_required && !(payload.results || []).length) {
    statusEl.textContent = "Login required";
    const msg = document.createElement("div");
    msg.className = "net-problem net-login";
    msg.textContent = "This site only works when you're logged in, so it can't be searched here.";
    track.appendChild(msg);
    return;
  }

  if (payload.state && (payload.error || (payload.results || []).length === 0)) {
    renderNetProblem(row, payload, siteId);
    return;
  }

  if (payload.error) {
    collapseRow(row, "unreachable");
    return;
  }

  const results = payload.results || [];  if (results.length === 0) {
    collapseRow(row);
    return;
  }

  // With a Titles mode other than "As typed": " · 3 titles" after the count,
  // and the titles themselves as the tooltip.
  const note = TitleMode.rowNote(payload.titles);
  statusEl.textContent = `${results.length} result${results.length === 1 ? "" : "s"}${note.text}`;
  statusEl.title = note.tip;
  setUpHorizontalReveal(track, results, siteId);
}

// Kotatsu-style tile for a site that could not be searched: "Couldn't be reached", "Blocked", or a Solve button for a Cloudflare check.
function renderNetProblem(row, payload, siteId) {
  const statusEl = row.querySelector(".site-status");
  const track = row.querySelector(".site-track");
  track.innerHTML = "";
  const msg = document.createElement("div");
  msg.className = "net-problem net-" + payload.state;
  const text = document.createElement("span");
  const actions = document.createElement("span");
  actions.className = "net-actions";

  const mkBtn = (label, fn) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "net-btn";
    b.textContent = label;
    b.addEventListener("click", () => fn(b));
    actions.appendChild(b);
    return b;
  };
  const retry = (btn) => {
    // re-run just this site, in place
    const site = siteList.find((s) => s.id === siteId);
    if (!site) return;
    track.innerHTML = "";
    const sk = document.createElement("div");
    sk.className = "skeleton-track";
    for (let i = 0; i < 5; i++) { const c = document.createElement("div"); c.className = "skeleton-card"; sk.appendChild(c); }
    track.appendChild(sk);
    statusEl.textContent = "loading...";
    loadSite(site, row, searchGen);
  };

  // One solve run, shown honestly: first a hidden background attempt (no window, up to ~25 s), then -- only if that
  // can't pass by itself -- a window the person has to tick. The server reports which of the two is happening.
  const runSolve = async (btn, mode) => {
    const buttons = Array.from(actions.querySelectorAll("button"));
    buttons.forEach((b) => { b.disabled = true; });
    btn.textContent = "Solving...";
    text.textContent = mode === "window"
      ? "Opening the check window..."
      : "Checking in the background, no window yet (up to 25 s). If it can't pass by itself, a window opens.";
    let alive = true;
    const poll = async () => {
      while (alive) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        if (!alive) return;
        try {
          const s = await (await fetch(`/api/solve/${encodeURIComponent(siteId)}/status`)).json();
          if (s.stage === "window") text.textContent = "A window is open on the site. Tick the check there; it closes by itself. Not visible? Look for \"Solve the check\" in the taskbar.";
          else if (s.stage === "silent") text.textContent = "Checking in the background, no window yet (up to 25 s). If it can't pass by itself, a window opens.";
        } catch (e) { /* the solve request itself reports real failures */ }
      }
    };
    poll();
    let r = null;
    try {
      const res = await fetch(`/api/solve/${encodeURIComponent(siteId)}${mode === "window" ? "?mode=window" : ""}`, { method: "POST" });
      r = await res.json();
    } catch (e) { r = { ok: false, message: String(e) }; }
    alive = false;
    if (r && r.native && window.MangaDLNative) {
      // Android app: the check runs in a native browser screen that reports back by itself.
      window.MangaDLNative.solve(siteId, r.open_url);
      buttons.forEach((b) => { b.disabled = false; });
      btn.textContent = mode === "window" ? "Open window" : "Solve";
      text.textContent = "Tick the check on the page that opened. When it closes, tap Retry.";
      return;
    }
    if (r && r.ok) {
      text.textContent = r.silent ? "Passed the check automatically. Loading..." : "Check passed. Loading...";
      retry(btn);
    } else {
      buttons.forEach((b) => { b.disabled = false; });
      btn.textContent = mode === "window" ? "Open window" : "Solve";
      text.textContent = (r && r.message) || "The check wasn't solved.";
    }
  };

  if (payload.state === "captcha") {
    statusEl.textContent = "Needs a check";
    text.textContent = "This site requires solving a captcha to continue.";
    mkBtn("Solve", (btn) => runSolve(btn, "auto"));
    mkBtn("Open window", (btn) => runSolve(btn, "window"));
  } else if (payload.state === "blocked") {
    statusEl.textContent = "Blocked";
    text.textContent = "The site refused the request (blocked by the server).";
    if (payload.solve_url) mkBtn("Try solving", (btn) => runSolve(btn, "auto"));
  } else {
    statusEl.textContent = "Couldn't be reached";
    text.textContent = "Couldn't be reached.";
  }
  mkBtn("Retry", retry);
  msg.appendChild(text);
  msg.appendChild(actions);
  track.appendChild(msg);
}

function setUpHorizontalReveal(track, results, siteId) {
  const wrap = track.closest(".site-track-wrap");
  let shown = 0;
  let hSentinel = null;
  let hObserver = null;

  function renderBatch() {
    const next = results.slice(shown, shown + BATCH_SIZE);
    next.forEach((item, i) => {
      track.insertBefore(buildCard(item, siteId, i), hSentinel);
    });
    shown += next.length;

    if (shown >= results.length) {
      if (hObserver) hObserver.disconnect();
      if (hSentinel) hSentinel.remove();
      hSentinel = null;
    }
  }

  if (results.length > BATCH_SIZE) {
    hSentinel = document.createElement("div");
    hSentinel.className = "h-sentinel";
    track.appendChild(hSentinel);
  }

  renderBatch();

  if (hSentinel) {
    hObserver = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        renderBatch();
      }
    }, { root: wrap, rootMargin: "0px 300px 0px 0px" });
    hObserver.observe(hSentinel);
  }
}

function buildCard(item, siteId, batchIndex) {
  const card = cardTemplate.cloneNode(true);
  card.hidden = false;
  // Route into our own /manga detail/download page instead of straight to
  // the source site -- that's where chapter listing + downloading lives.
  // Everything the page needs travels in the query string (no server-side
  // session), including thumbnail (if we already have one) so it doesn't
  // need a redundant lookup on arrival.
  const qs = new URLSearchParams({
    site: siteId,
    url: item.url,
    title: item.title,
  });
  if (item.thumbnail) qs.set("thumbnail", item.thumbnail);
  card.href = `/manga?${qs.toString()}`;
  card.removeAttribute("target"); // open in the same tab, it's our own page now
  card.title = item.title;
  card.querySelector(".card-title").textContent = item.title;

  if (item.thumbnail) {
    setCardCoverImage(card, item.thumbnail);
  } else {
    // Fall back to a title card immediately (so the row never looks
    // broken/empty), then try a per-result thumbnail lookup in the
    // background. This only ever runs for a card that's actually been
    // rendered into the DOM -- the horizontal batch-reveal logic already
    // gates that -- so we never fetch thumbnails for the whole uncapped
    // result list up front, only for what's actually on screen (or about
    // to be).
    card.querySelector(".card-cover-title").textContent = item.title;
    // Hold off opening this card until we know as much as we're going to
    // about its cover -- fetchThumbnailLazily clears this once the lookup
    // settles, whether it found a thumbnail or not, so a card can never
    // get stuck un-clickable forever.
    card.dataset.pending = "1";
    card.classList.add("card-pending");
    card.addEventListener("click", guardPendingClick);
    fetchThumbnailLazily(item.url, card, batchIndex);
  }

  return card;
}

function guardPendingClick(e) {
  if (this.dataset.pending === "1") {
    e.preventDefault();
  }
}

function setCardCoverImage(card, thumbnailUrl) {
  const img = document.createElement("img");
  img.src = thumbnailUrl;
  img.alt = "";
  img.loading = "lazy";
  img.style.width = "100%";
  img.style.height = "100%";
  img.style.objectFit = "cover";
  img.style.borderRadius = "inherit";
  const cover = card.querySelector(".card-cover");
  cover.textContent = "";
  cover.appendChild(img);
}

// Small per-card head start so leftmost cards' thumbnail requests tend to
// land first, without meaningfully slowing the batch down overall (worst
// case is the last card in a 10-card batch starting ~0.6s later than it
// would've unstaggered -- the requests are still effectively concurrent).
// Without this, all 10 cards in a batch fire their thumbnail fetch in the
// same tick and whichever one the network/server happens to answer first
// pops in first, which reads as random rather than left-to-right.
const THUMBNAIL_STAGGER_MS = 70;

async function fetchThumbnailLazily(itemUrl, card, batchIndex = 0) {
  if (batchIndex > 0) {
    await new Promise((resolve) => setTimeout(resolve, batchIndex * THUMBNAIL_STAGGER_MS));
  }
  try {
    const res = await fetch(`/api/thumbnail?url=${encodeURIComponent(itemUrl)}`);
    const data = await res.json();
    if (data.thumbnail) {
      setCardCoverImage(card, data.thumbnail);
      // The card's href was built before this lazy lookup resolved, so it
      // still points to /manga with no thumbnail param. Patch it in now --
      // otherwise the manga page (and, later, the cover.<ext> cached on
      // chapter download) never learns this URL even though the card
      // visibly shows a cover.
      const url = new URL(card.href, window.location.origin);
      url.searchParams.set("thumbnail", data.thumbnail);
      card.href = `${url.pathname}${url.search}`;
    }
    // No thumbnail found (or the domain wasn't allowlisted, or the page
    // had no og:image) -- the title-card fallback already in place stays
    // as-is, no error shown. A missing cover isn't a failure worth
    // surfacing to the user.
  } catch (err) {
    // Network hiccup on a background thumbnail fetch -- keep the title
    // card, this is intentionally silent.
  } finally {
    // Whether the lookup found a thumbnail, found nothing, or errored out,
    // we now know as much as we're ever going to about this card's cover
    // without the user re-triggering it -- so let it become clickable.
    card.dataset.pending = "0";
    card.classList.remove("card-pending");
  }
}

function errorNote(message) {
  const note = document.createElement("p");
  note.className = "error-note";
  note.textContent = `Couldn't search this site: ${message}`;
  return note;
}

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str;
  return div.innerHTML;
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
