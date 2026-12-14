# manga_dl -- handoff addendum (alt-title ranking, AquaManga move, all-site probe)

**New this session** -- the Titles-selector addendum below still holds.
- Ranking in `alt` / `custom` mode (`smart_search._rank_key_any`): a result is
  placed by its best match against ANY searched title. A match on an alt title
  ranks half a tier behind the same match on the typed one (`ALT_TITLE_STEP`),
  an alt title under 4 characters (an acronym like "ORV") only counts as an
  exact match (`ALT_TITLE_MIN_LEN`), and a result that an alt query merely
  RETURNED is no longer promoted -- that is how a site's fuzzy filler used to
  climb above the real match. ManhwaTop, typed "na honjaman level up": the
  exact "Solo Leveling" was 4th in alt and 14th-17th in custom; it is 1st in
  all three modes now, and on MangaEffect too (live run). `_rank_key(query,
  title)` lost its `alt_title_only` / `promote_alt_titles` arguments;
  `promote_alt_titles` and `SearchPolicy.promote` now only mean "count the alt
  titles when ranking". Direct mode (one title) ranks exactly as before.
  Tests: `AltTitleRankingTests` in `tests/test_title_modes.py`; the suite is 40
  tests now (`python -m unittest discover -s tests`, offline, all pass).
- AquaManga moved: `aquareader.org` answers 410 ("Aqua Manga has moved to
  aquamanga.io"). `kotatsu_sources.py` and the home_fn in `sites.py` now use
  `aquamanga.io` (the thumbnail allow-list and the domain -> site map are built
  from SITES, so they follow). Checked live: home listing (2 pages x 20
  cards), Madara AJAX search, thumbnail endpoint.
- Probe of all 92 sites, 2026-12-06 (home page, plain requests):
  * 70 serve their home page normally (5 of them via a redirect inside the
    site). Only 14 of those returned results for "solo leveling"; the rest
    returned an empty list (sleepytranslations because it answered 429 under
    the sweep's 4 parallel requests). None was retried with a second title, so
    "not carried" vs "this engine isn't covered by the generic Madara search"
    is still open.
  * 9 sit behind a Cloudflare challenge (403, "Just a moment..."): dragontea,
    ero18x, huntersscanen, manhwaraw, ravenscans, setsuscans, toongod,
    webtoonxyz, yaoiscan. aryascans.com now redirects to brainrotcomics.com and
    hotcomics.me to hotcomics.io; both new hosts are challenged too. Plain
    requests can't get in -- these need the Manga Scout plugin route.
  * Moved, the new host answers, but it has no Madara AJAX search (needs its
    own method; capture real pages, don't guess): drakescans ->
    drakecomic.net, elftoon -> elftoon.net, madarascans -> madarascans.net,
    shojoscans -> violetmanga.com. manhwatoon .me -> .com times out (20 s).
  * Not moves: asurascansgg / asurascansus (asurascans.us redirects to the
    unrelated MangaPark), gourmetscans (a Ko-fi page), luxmanga (a Discord
    invite).
  * Host gone (DNS): mangabee / mangazin (mangazin.org), vyvymanga.
- Reading the log for blocked sites: a site with a cached method logs
  "previously-working method ... failed" as a WARNING, but a site without one
  logs "no working method identified yet -- all 1 method(s) failed: 403 ..."
  at INFO (its probe at DEBUG), so a WARNING-only scan misses most blocked
  sites.

# manga_dl -- handoff addendum (Titles selector: how many titles a search tries)

**New this session** -- replaces the old "alt titles" toggle. Older notes below
that mention `#alt-titles-toggle` or `?alt_titles=1` are history.
- `search_policy.py` (new): `SearchPolicy` with three modes. `direct` (the
  default) searches the title exactly as typed, ONE request per site, no title
  lookup. `alt` = typed + English + native-in-English-letters (3). `custom` =
  N titles in all (2..12, default 5). `/api/search/<id>` and
  `/api/source/<id>/search` read `?titles=direct|alt|custom&n=N` (the old
  `?alt_titles=1` still means `alt`) and run the site's `search_fn` under
  `search_policy.use(policy)`; `smart_search()` records what it really searched
  in `policy.titles`, and both endpoints return it as `"titles": [...]` (empty
  for a scraper that doesn't go through `smart_search()`).
- `static/titles.js` (new, loaded before `app.js` / `source.js` on `/search` and
  `/source`): the only global is `window.TitleMode`, everything else sits in one
  IIFE so it can't clash with the top-level consts of the page scripts. It
  builds the "Titles" selector (As typed / + Alt titles / Custom + count box),
  remembers the choice in localStorage (`manga_dl:title-mode`), adds
  `titles`/`n` to requests (`TitleMode.params`) and owns the note under the
  search bar: "Searched under N titles: ...", a warning when only the typed
  title was searched, "looking up ..." while waiting (`finish()` clears that
  when no site reports titles).
- `app.js`: every search gets a generation number (`searchGen`); anything that
  continues after an `await` drops its work when the number has moved on (new
  query, other mode, same search started again) -- this replaced the old
  "query + toggle" comparison. The session cache key contains the mode
  (`manga_dl:search-cache:<direct|alt|custom5>:<query>`) and each cached site
  keeps its `titles`. A row's status line gets a "3 titles" suffix after the
  count (tooltip: the titles).
- `source.js` / `source.html`: same selector inside the scoped search form;
  picking another mode re-runs the scoped search, not the home feed.
- Tests: `python -m unittest discover -s tests` (33, offline; pytest isn't
  installed in that Python) and `node tests/browser_smoke.mjs` (~16 s, nothing
  to install): headless Chrome/Edge driven over DevTools against a fake of the
  API. It checks the selector, the note and row status lines, the per-mode
  cache, late answers of an old search being dropped, the 390 px layout and
  that the console stays clean. Taking the stale-answer guards out of `app.js`
  / `source.js` makes it fail (tried).
- Not covered: real sites and the real title lookup (AniList / Jikan /
  MangaDex) -- try each mode once against the running server.

# manga_dl -- handoff addendum (site management: hide / restore / pin)

**New this session**
- `site_prefs.py` + `data/site_prefs.json`: hidden sites, permanently removed
  sites, and pinned ranks. `sites.py` is untouched; by-id lookups still work
  for hidden sites, so downloads/favourites/reading are unaffected.
- Explore (`/`): **Edit** pill -> tap tiles to select, filter box, Remove bar,
  Undo toast. Hide only; restoring lives in Settings.
- Settings > **Removed sites** (`/settings/removed-sites`): search, select,
  Restore, Remove permanently (only for already-hidden sites).
- Settings > **Site rankings** (`/settings/rankings`): search, filters, pin a
  site to a fixed rank (typing a rank moves it; taken slot -> confirm replace).
- Ordering rule (`site_prefs.build_plan`): pinned sites are taken out of the
  pool, `site_health.plan_search` ranks everyone else exactly as before, then
  pins are inserted at their fixed ranks and always count as "auto-searched".
  Hiding a site also drops its pin. Training skips hidden sites.
- API: `/api/sites` (now filtered + pinned-aware), `/api/site-prefs` (GET),
  `/api/site-prefs/{hide,restore,delete,pin,unpin}` (POST). The public
  server (`server_public.py`) blocks the POSTs.
- Rankings also has a **Not working** section at the bottom (status
  "Unreachable" only; "No matches" sites still work), a Not-working filter
  chip, a per-row Remove, and "Remove all N" -- all hide-only with Undo.
- Fixed an existing bug: `settings.js` and `training.js` both declared
  `const statusEl`, so `training.js` never ran on the Settings page.

# manga_dl -- handoff (2026-07-29d, follow-up: fixed the actual bug -- false "opened" success on Termux)

Continue from this. Attach the current project zip at the start of the
next session.

## What THIS session did

User tested the previous session's fix for real on Termux (server running
directly on the phone, which is the setup where this was supposed to
work): downloaded chapters, tapped Read, button showed "Opening..." for a
while, then just silently landed on "Mark unread" -- nothing actually
opened. That was a genuine, previously-unfound bug, not the same platform
limit as before.

**Root cause, found in `server.py`:** `_open_with_kotatsu()` (the
server-side attempt, which only ever runs meaningfully when the browser
and server are on the same device -- i.e. exactly the Termux case) tried
a VIEW intent with a guessed comic MIME type pinned to Kotatsu's package.
Re-confirmed against Kotatsu's actual manifest this session: Kotatsu
declares no VIEW intent-filter for any comic/archive MIME type, so that
intent could never resolve to anything. On this user's device, `am
start`'s failure message apparently doesn't land in stdout the way the
old code assumed, so the `"Error" not in result.stdout` check read every
failed attempt as a success. `api_open_chapter()` then reported `opened:
true` to the browser -- which is also *why the client-side JS fallback
from the previous session's fix never ran*: `manga.js`'s `openChapter()`
only calls `window.openChapterFile()` when the server admits `opened:
false`. So the server was lying about success, and that lie suppressed
the one thing that could have actually shown something. Two independent
things had to both be true for this to look like nothing happened, and
now both are fixed.

**Fix:** replaced `_open_with_kotatsu()` with `_launch_kotatsu_app()`,
which no longer tries to match a file to Kotatsu at all -- it launches
Kotatsu's actual `MainActivity` component by its exact class name
(confirmed exported with a LAUNCHER filter in the manifest), the same
outcome as tapping its icon. No MIME/VIEW-intent matching involved, so
there's nothing left for `am` to silently fail to resolve. Also checks
both stdout *and* stderr for the failure message this time, in case that
was part of why the old check missed it. `_open_chapter()` now calls
this instead.

**What this means in practice on Termux:** tapping Read now reliably
brings Kotatsu itself to the foreground (can't jump to the specific
chapter -- still a real Kotatsu limit, unchanged from last session) --
and since the user's Kotatsu is already watching manga_dl's downloads
folder as a local storage directory, the chapter is already sitting
there waiting; just needed to actually land in the app to see it (may
need a pull-to-refresh on Kotatsu's Local tab the first time after each
new download -- still no auto-file-watching found in Kotatsu's code).

**Not yet verified:** whether `am start -n
org.koitharu.kotatsu/org.koitharu.kotatsu.main.ui.MainActivity` actually
succeeds in this user's specific Termux setup (permissions, whether
their installed Kotatsu is the standard release build vs. a `.debug`/
`.nightly` variant with a different package id -- checked
`app/build.gradle`, release is plain `org.koitharu.kotatsu`, debug/
nightly append a suffix). **User action needed:** test again and report
whether Kotatsu actually comes to the foreground now, and if not, what
appears (a permission prompt, a toast, literally nothing) and whether
their installed Kotatsu build is the regular one from F-Droid/Play/
GitHub release (not a debug/nightly build) -- that's the next thing to
check if this still doesn't work.

# manga_dl -- handoff (2026-07-29c, follow-up: re-verified Kotatsu against full source, chained mobile launch)

Continue from this. Attach the current project zip at the start of the
next session.

## What THIS session did

User provided Kotatsu's actual full source zip (`Kotatsu-devel`, not just
the manifest) this time and asked to re-check whether "Read" can open a
specific chapter in Kotatsu on mobile. Re-verified the prior session's
conclusion against the real source, not just the manifest:

- `AndroidManifest.xml`: confirmed (again) no `VIEW` intent-filter for any
  comic/archive mimetype -- only a `kotatsu.app` web deep-link, a
  `kotatsu://manga` scheme for its own catalog sources, and a plain
  `LAUNCHER` filter.
- `local/ui/ImportDialogFragment.kt`: confirmed Kotatsu's "Import" feature
  (the only way a local file gets added outside of directory-scanning) is
  entirely in-app -- `registerForActivityResult(OpenMultipleDocuments())`,
  triggered by the user tapping a button *inside* Kotatsu. Nothing in the
  manifest lets an outside app hand it a file (no `ACTION_SEND` receiver,
  no external-facing `GET_CONTENT`). So this really is a hard platform
  limit, not something we missed.
- `local/data/input/LocalMangaParser.kt`: confirmed the local-scan format
  Kotatsu expects -- root folder (or zip) = one manga, optional
  `index.json`, chapters as either subfolders of images or per-chapter
  `.cbz`/zip files. That's *exactly* what `common.py`/`server.py` already
  save to disk (`{downloads}/{manga_slug}/{NNNN_title}.cbz`), so no
  server-side change was needed there -- it already matches.

**The one real code change:** `static/site.js`, `openChapterFile()` --
on Android it now chains the existing download with an automatic
`openKotatsuApp()` call ~700ms later, so tapping **Read** is a single
action (download, then Kotatsu comes to the foreground) instead of two
(download, then separately tap "Open Kotatsu"). Still can't jump to the
specific chapter -- nothing outside Kotatsu can, confirmed above -- this
just removes the second tap.

**What actually makes chapters show up ready-to-read in Kotatsu (no code
can do this, it's a one-time setting on the phone):** in Kotatsu, go to
Settings -> Storage & network -> Local storage, and add manga_dl's
downloads folder as a local directory. That only works if the folder is
physically on the *same phone* Kotatsu is installed on -- see the
Termux/Pydroid "Run it" section below for running the server on-device
instead of on a PC, if that's not already the setup. Once added, newly
downloaded chapters appear in Kotatsu's own Local list (may need a
pull-to-refresh there the first time after each new download -- no
auto-file-watching was found in Kotatsu's local-list code either).

# manga_dl -- handoff (2026-07-29b, follow-up: design fixes + corrected Kotatsu approach)

Continue from this. Attach the current project zip (the one from THIS
session's output, not an older one) at the start of the next session.
This is a same-day follow-up to the "vibrant redesign" session below --
that one shipped a broken assumption about Kotatsu that THIS session
found and fixed for real (see item 5); read that part even if skimming
the rest.

## What THIS session did (from user feedback on the previous session's screenshots)

1. **Info card (Source/Chapters/On device) was flat text pairs --
   `static/manga.html`, `static/manga-local.html`, `static/style.css`.**
   Added a small icon per row, dividers between rows, a gradient top
   edge on the card (echoing the modal's), and bolder/higher-contrast
   values. Same treatment on the local-manga page's version of this card.
2. **Chapter row Download button read as an afterthought --
   `static/style.css`.** Bigger pill shape, added a down-arrow icon,
   stronger hover glow. Was functionally fine, just visually
   under-weighted next to the (correctly) much bigger bottom-bar
   "Continue reading" button.
3. **Save-manga modal had lost one of Kotatsu's two "quick pick"
   options -- `static/manga.html`, `static/manga.js`.** A prior session
   (before either of today's) had collapsed Kotatsu's separate "First N
   chapters" / "Next unread N chapters" into a single context-guessing
   "quick" radio that only ever showed ONE of the two depending on
   current progress -- e.g. once you're partway through a series, there
   was no way to pick "download the first 5 from the start" any more,
   only "continue from where I left off". Restored as two independent,
   always-both-visible radios, each with its own count dropdown, matching
   the original Kotatsu screenshots the user's been designing against.
4. **Search page (`/search`, served by `static/index.html`) navbar
   buttons overlapped on real phones -- `static/style.css`.** The
   `@media (max-width: 480px)` block shrunk gaps/padding but never gave
   `.topbar` `flex-wrap`, so wordmark + search form (input, Search
   button, Alt-titles toggle) + 3 nav links all tried to fit on one
   un-wrapping flex line and overlapped. Fixed by wrapping the topbar and
   forcing the search form onto its own full-width row below
   wordmark+nav on narrow screens, instead of trying to shrink everything
   to fit one line.
5. **Corrected the Kotatsu-open feature -- this is the important one.**
   The previous session's `intent://...package=org.koitharu.kotatsu;
   type=application/vnd.comicbook+zip` handoff (in `static/site.js`,
   flagged "not independently verified" in its own handoff note) does
   NOT work, and could not have worked. Checked directly against
   Kotatsu's own `AndroidManifest.xml` on GitHub
   (github.com/KotatsuApp/Kotatsu, `devel` branch) this session: its only
   exported `VIEW` intent-filters are a `kotatsu.app` web deep-link and a
   `kotatsu://manga` scheme for opening a manga from one of *its own*
   catalog sources by URL -- there is no intent-filter anywhere in the
   manifest for a comic/archive mimetype (no `application/x-cbz`, no
   `application/vnd.comicbook+zip`, nothing), so an explicit
   `package=org.koitharu.kotatsu` VIEW intent for a local file has
   nothing to match against and always silently falls through to the
   fallback URL. In practice the old code was just downloading the file
   every time -- it never once actually opened Kotatsu. **Kotatsu only
   ever reads local chapters by scanning a folder you've pointed it at**
   (its own Settings -> Storage -> Local manga directories) -- there is
   no "hand it one file from outside" mechanism at all.
   Fixed in `static/site.js`: `openChapterFile()` now just does a plain
   download (honest, and it's what was actually happening before anyway)
   . Added a **separate, verified-real** `openKotatsuApp()` that launches
   the Kotatsu app itself via its actual `LAUNCHER` intent-filter
   (`action.MAIN` + `category.LAUNCHER`, confirmed present in the
   manifest) -- wired to a new Android-only "Open Kotatsu" button in the
   manga page's `⋮` menu and an icon button on the local-manga page's
   topbar. It can't jump to a specific chapter (nothing can, from outside
   Kotatsu), only open the app itself.
   **What the user needs to do, for real this time:** for downloaded
   chapters to actually show up in Kotatsu, add manga_dl's download
   folder as a Local manga directory inside Kotatsu's own settings. That
   only works if manga_dl's server is running on the same phone Kotatsu
   is installed on (e.g. via Termux, per the existing setup below) --
   Kotatsu can't scan a folder that only exists on a remote PC's disk.
   There is no code fix that changes this; it's a real Android platform
   constraint on what Kotatsu itself is willing to do, not a bug in this
   app.

## What THIS session did

1. **Read vs. "mark read/unread" split (`server.py`, `manga.js`,
   `manga-local.js`, `manga.html`, `manga-local.html`).** The old single
   button conflated "open this chapter" with "toggle its read status" --
   clicking Read opened the file *and* flipped it to read, then the same
   button became "Mark unread", which un-marked it but wouldn't reopen it
   without a second click. Replaced with two independent buttons per
   chapter row: **Read** (always opens/reopens, always marks read,
   *never* un-marks -- rereading a chapter no longer disturbs its read
   badge) and **Mark read / Mark unread** (status only, opens nothing).
   Backend split accordingly: `/api/read-chapter` -> `/api/toggle-read` +
   `/api/open-chapter` (site-tracked manga), `/api/local-read-chapter` ->
   `/api/local-toggle-read` + `/api/local-open-chapter` (slug-only/
   imported manga). Both `open-chapter` routes also return a `file_url`
   pointing at a new `/api/chapter-file` (and `/api/local-chapter-file`)
   endpoint that serves the raw `.cbz` directly.
2. **Client-side Kotatsu handoff on Android (`static/site.js`,
   wired from both `openChapter()` functions).** The reported bug --
   "clicking Read opens Yomikiru on my PC" regardless of which device
   was actually browsing -- is because the OLD code's open always ran
   *server-side* (`_open_chapter`/`_open_with_kotatsu` in `server.py`),
   which can only ever affect whatever machine the Flask process itself
   is running on. A server subprocess can't reach out and launch an app
   on a different device that's merely browsing to it over the network.
   Added `window.openChapterFile()` in `site.js`: on Android it navigates
   to an `intent://` URL pinned to `package=org.koitharu.kotatsu` with
   `S.browser_fallback_url` pointing at the same plain file URL as a
   fallback; everywhere else it just navigates to the file URL and lets
   the OS's own default `.cbz` handler take over (same mechanism as the
   existing working PC/Yomikiru path). The server-side open is still
   attempted first and still works fine for the normal desktop case
   (browser and server on the same machine); the client-side path only
   kicks in when the server reports it couldn't open it itself.
   **NOT independently verified against a real Kotatsu install** -- no
   device/network access this session. Kotatsu's own docs only describe
   opening local files from device storage, not receiving a `VIEW`
   intent pointed at a remote HTTP URL, so it's possible Kotatsu ignores
   the intent's data URI and only the fallback (a normal download, opened
   by hand or via whatever's set as the default `.cbz` app) actually
   fires in practice. **User action needed:** test on your phone and
   report back whether it opens Kotatsu directly or falls back to a
   download -- that determines whether this needs another pass.
3. **Favorites -- a Kotatsu-style starred library, independent of
   downloads (`server.py`, `static/manga.html`/`manga.js`,
   `static/favorites.html`/`favorites.js` (new), `static/explore.html`).**
   Backed by a flat `favorites.json` in `CONFIG_DIR` (not the storage
   root, same reasoning as `config.json`), keyed by `(site, manga_url)` --
   so a title can be favorited before it's ever been downloaded, unlike
   everything else in this app which is keyed off an on-disk folder. New
   routes: `/api/favorites` (list), `/api/favorites/toggle`,
   `/api/favorites/check`, and a `/favorites` page. The manga page got a
   "Favorite this" pill under the title (fills solid with the accent
   gradient once favorited); Explore got a Favorites tile/nav link.
4. **Visual redesign (`static/style.css`, largely in place, same file
   structure).** The `:root` palette went from a single flat accent
   color to a dual-tone gradient system (`--accent-gradient`, coral ->
   pink -> purple) used across buttons, badges, progress fills, the
   wordmark, hover glows, and a new subtle multi-color radial background
   wash on `body`. Card/row/tile hover states now use a shared
   `--shadow-glow` token (a soft colored ring + lift) instead of a flat
   border-color swap. Added `.btn--favorite` / `.btn--favorite-active`.
   This was a broad pass across most components (topbar, search, cards,
   chips, chapter rows, download entries, source tiles, explore quick
   actions, settings cards, the Save-manga modal, the read/unread
   toggle switch) rather than a full rewrite -- structure/layout/spacing
   mostly untouched, just color/shadow/gradient treatment. Worth a look
   on a real device/browser next session in case anything reads as too
   saturated or a contrast pass is needed -- this was designed but not
   visually screenshotted/verified this session.
5. **Preloader (`static/style.css` + every page's inline preloader
   markup).** Was a single small pulsing bar; replaced with a bigger
   3-bar staggered "equalizer" animation using the gradient + a glow,
   across all 8 pages. Minimum-visible time (`site.js`) cut from 320ms to
   120ms so it clears noticeably faster on a fast connection.

## Still open / not attempted this session

- No metadata scraping added (author, rating, genre tags, description
  "More" toggle, state/ongoing-completed) -- the Kotatsu screenshots the
  user keeps sending as a design reference show these, but actually
  populating them needs real per-site HTML/selector work this session
  had no way to verify against live pages, so it was left alone rather
  than guessed at. Same for the "Find similar" / "Alternatives" / "Edit"
  / "Create shortcut" menu items and "Incognito mode" / history tracking
  from those screenshots -- no history-tracking system exists in this
  app at all yet, so that would be new infrastructure, not a fix.
- Favorites has no drag-to-reorder, categories/groups, or sort options
  (Kotatsu has these) -- kept to a flat starred list for this pass.

User runs this via **Termux** on Android (not Pydroid -- corrected after
an earlier wrong assumption in chat; the Pydroid instructions further
down in this file are still valid for anyone using that route, just not
this user).

## What THIS session did (implemented tasks 1, 2, 4 from the prior handoff)

The user clarified the ambiguous point from the prior handoff: "don't open
a page before it's fully loaded" means (a) -- don't let a card be
clickable until its own thumbnail lookup has settled.

1. **Parallel site search, stable row order (`static/app.js`).** All
   configured sites' `/api/search/<id>` requests now fire at once instead
   of one-`await`ing-the-next. The out-of-order bug the old sequential
   design guarded against is avoided by pre-rendering every row (in
   registry order) synchronously *before* any of the searches are fired,
   so each site's row is already in its correct visual position and just
   gets filled in whenever its own request resolves -- resolution order no
   longer affects display order. The original sequential-reveal-on-scroll
   path (`revealNextSite`) is kept intact and used as a fallback if the
   site count ever exceeds `PARALLEL_SITE_LIMIT` (currently 8; today's 4
   sites always take the parallel path). A card with no thumbnail yet is
   marked `card-pending` and its click is suppressed
   (`guardPendingClick`) until `fetchThumbnailLazily`'s `finally` block
   clears it -- which happens whether the lookup finds a thumbnail, finds
   nothing, or errors out, so a card can never get stuck permanently
   un-clickable.
2. **Back-navigation restores results instantly (`static/app.js`).**
   Each site's raw result payload is cached in `sessionStorage`, keyed by
   `query + alt-titles-toggle-state` (the toggle changes ranking, so the
   two states never share a cache entry), updated incrementally as each
   site resolves. `startSearch()` checks this cache before firing any
   network requests; a hit renders every row straight from cache (falling
   back to a fresh fetch only for a site with no cached entry, e.g. the
   user left before it finished last time) and restores scroll position
   via a `pagehide`-captured `scrollY`. Capped at the last 20 distinct
   query/toggle combos (oldest evicted first) so this can't grow
   unbounded across a long session. **Not implemented:** re-checking
   "downloaded" badge state on a cache-hit restore -- there's currently no
   such badge on the search-results cards in `app.js` at all (unlike
   `downloads.js`), so there was nothing to refresh; flagging in case
   that was assumed to already exist.
3. **Alt-titles priority toggle (`smart_search.py`, `sites.py`,
   `madara.py`, `asurascans.py`, `hentai20.py`, `server.py`,
   `static/index.html`/`app.js`).** `smart_search()` now tracks, per
   result url, which fan-out query variant *first* surfaced it
   (`literal` / `word` / `alt_title`) instead of only merging by url with
   no provenance. A new `promote_alt_titles` parameter (threaded through
   every site's `search_fn` and the `/api/search/<id>` and
   `/api/source/<id>/search` routes as `?alt_titles=1`) makes `_rank_key`
   put a result that was found *only* via the alt-title fan-out into a
   new tier 1.5 -- right after tier 0/1 exact-and-phrase matches, ahead of
   the tier 2/3 word-overlap tiers -- instead of wherever its own
   (often unrelated-looking) title text would otherwise land it, usually
   tier 4. Off by default; a button next to the search box
   (`#alt-titles-toggle`) flips it and re-runs the current search (a
   cache hit is intentionally skipped on toggle so the new ordering
   always reflects the new toggle state). Verified with a standalone
   script (fake `search_fn`, no network) that a result only reachable via
   an alt-title query lands last with the toggle off and jumps to right
   after the phrase match with it on.

**Not touched: task 3 (ranking regression).** The prior handoff's own
instruction was explicit -- don't guess at a fix without a fresh
`manga_dl.log` from a reproduction, since the log's `smart_search(...) ->
... top 5: [(title, rank_key), ...]` line is what actually shows whether
the tiering math itself is wrong or something upstream (dedup order, a
site's own `search()` returning a stale title for a url, etc.) is the real
cause. I didn't have a real run or that log available in this session, so
I left this alone rather than changing ranking code blind -- **next
session needs the specific query text + that log line** to actually
diagnose it. (Note: the tier-1.5 addition above changes rank_key's
signature and adds a case, but only takes effect when
`promote_alt_titles=True` is explicitly passed -- default/off behavior
for tiers 0-4 is unchanged from before this session, so it shouldn't be a
new source of the reported regression.)

**Verified this session:** all modified `.py` files compile
(`py_compile`); `static/app.js` passes `node --check`; every route still
loads via Flask's test client; `/api/search/<id>` and
`/api/source/<id>/search` were exercised with a stubbed `search_fn` to
confirm `alt_titles=1`/`0` actually reaches `promote_alt_titles` end to
end. **Not verified: an actual live search in a browser** -- no network
access in this sandbox, so the parallel-row-ordering and back-nav-cache
behavior need a real click-through (search something, watch all 4 rows
fill in out of sync but stay in order, open a result, hit Back) before
calling this done.

## Follow-up: thumbnails weren't being cached on chapter download

Found the actual bug (no live testing needed, just tracing the code): in
`static/manga.js`, the `thumbnail` variable that gets sent to
`/api/download-chapter` was declared with `const`, frozen at whatever
value was in the page's `?thumbnail=...` query param at load time. Any
page opened with that param empty (from Downloads for a manga with no
known remote thumbnail on file, or any other entry point that doesn't
carry one) had no way to ever pick one up afterward: `fetchThumbnailLazily()`
resolves a real thumbnail URL via `/api/thumbnail` and displays it fine
with `setCover()`, but never fed that resolved value back into the frozen
`const` -- so `downloadOneChapter()` kept sending an empty string, and the
server's `cache_cover_image()` (gated on `if thumbnail and
_check_allowed(thumbnail) is None`) silently skipped every time, no error
surfaced anywhere.

Fixed by making it `let` and assigning `thumbnail = data.thumbnail` once
`fetchThumbnailLazily()` resolves. Since `/api/chapters`'s own
thumbnail-backfill call and every `downloadOneChapter()` call read the
same shared variable rather than a copy, both now pick up the resolved
value automatically. **One remaining known gap:** the very first
`/api/chapters` call fires immediately on page load (by design, for the
offline-first paint), which can still race ahead of the async
`fetchThumbnailLazily()` resolving -- so that specific auto-backfill call
may occasionally still go out with an empty thumbnail on a cold page load.
Actually clicking Download on a chapter happens well after that race
window, so this doesn't affect the reported symptom, but it's worth
knowing about if a manga's cover still doesn't backfill on a mere page
visit (as opposed to an actual chapter download).

Also added debug/warning logging to `common.cache_cover_image()` and both
`cache_cover_image()` call sites in `server.py`'s `/api/download-chapter`
(missing thumbnail, disallowed domain, already cached, fetch failure,
successful write) -- this whole path used to fail completely silently, so
if a cover still doesn't show up after this fix, `logs/manga_dl.log` will
now say exactly why instead of leaving it a mystery again.

**Verified:** `py_compile` on `server.py`/`common.py`, `node --check` on
`manga.js`, all routes still load, and a standalone script confirmed
`cache_cover_image()` now logs its skip/failure reasons (ran against a
deliberately bad domain and an empty thumbnail, both showed up correctly
in `manga_dl.log`). **Not verified: an actual chapter download from a
manga page opened with no thumbnail param, live, in a browser** -- no
network access in this sandbox, so this needs one real click-through
(open a manga from Downloads that has no cached cover yet, download a
chapter, confirm `cover.<ext>` appears in its folder) to fully confirm.

## What THIS session fixed (cover images)

Two independent bugs, both already fixed in this zip, confirmed against
real DevTools screenshots + `manga_dl.log` the user provided (not
guessed):

1. **Lazy-loaded thumbnails never reached the download.** When a site's
   search result has no thumbnail up front (confirmed via log: both
   manhwatop.com's and mangatop.org's AJAX search responses return only
   `{title, url, type}`, no thumbnail key), `static/app.js`'s
   `fetchThumbnailLazily()` and `static/source.js`'s equivalent update
   the *visible* card image once a background `/api/thumbnail` lookup
   resolves, but never updated the card/tile's `href` -- so clicking
   into the manga page still carried an empty `thumbnail` query param,
   and `common.cache_cover_image()` was correctly-but-silently skipped
   (no thumbnail URL = nothing to cache). Fixed by patching `card.href`
   / `tile.href` with the resolved thumbnail once the lazy fetch
   returns, in both files.
2. **AsuraScans cover images live on a different domain than the site
   itself.** `sites.py`'s `ALLOWED_THUMBNAIL_DOMAINS` (an SSRF-style
   allowlist gating every route that fetches a caller-supplied URL,
   including cover-caching) only had `asurascans.com`. A real DevTools
   screenshot showed AsuraScans' actual cover `<img src>` pointing at
   `cdn.asurascans.com/asura-images/covers/...webp` -- a separate CDN
   subdomain. Added `cdn.asurascans.com` to the allowlist. (manhwatop.com,
   mangatop.org, and hentai20.io were all confirmed via the same
   screenshots to serve covers from their own bare domain already in the
   allowlist -- no change needed for those three.)

Not yet re-confirmed against a real run after the fix -- ask the user if
`cover.<ext>` now actually appears next to freshly-downloaded `.cbz`
files for both a manhwatop/mangatop title (tests fix #1) and an
AsuraScans title (tests fix #2).

## Full context for the next task: browsing/search feels slow + ranking regression

The user has NOT asked for this to be implemented yet in the session
that requested it -- they explicitly asked for a handoff write-up
instead, to avoid a rushed/half-finished implementation. Do NOT assume
any of this is already built. Read this section fully before touching
code; it's written to stand on its own so you don't need to open every
file cold.

### Project shape (for orientation)

- `server.py` (Flask) -- all `/api/...` routes + the storage-root/config
  logic + the downloaded-chapter bookkeeping (`_meta.json` per manga
  folder, position-based `.cbz` filenames via `common.chapter_filename`).
- `sites.py` -- registry: each site is a dict with `id`, `name`, `color`,
  `domain`, `search_fn`, `chapter_list_fn`, `chapter_images_fn`, optional
  `home_fn`. Currently 4 sites: manhwatop (Madara), mangatop (Madara),
  asurascans (own scraper in `asurascans.py`), hentai20 (own scraper in
  `hentai20.py`). Also holds `ALLOWED_THUMBNAIL_DOMAINS` (see above).
- `madara.py` -- shared scraper for the two Madara-theme WordPress
  sites (manhwatop, mangatop): search, chapter list (with AJAX-pagination
  fallback), chapter images, home listing (unconfirmed selector, see
  older handoff sections below this one).
- `smart_search.py` -- generic ranking/fan-out wrapper any site's plain
  `search_fn` gets passed through. Full detail below.
- `title_lookup.py` -- queries AniList (GraphQL), Jikan/MAL, MangaDex,
  and MangaUpdates (all real public APIs, no scraping) to find
  alternate/romanized/native titles for a query. Each is best-effort/
  isolated -- one API being down never breaks the others. Results are
  cached per-query for the server's process lifetime
  (`smart_search._cached_alternate_titles`, `lru_cache(maxsize=256)`).
- `common.py` -- shared download/CBZ/cover-cache utilities used by every
  scraper module.
- `static/app.js` + `static/index.html` -- the cross-site search page
  (`/search`), full detail below.
- `static/source.js` + `static/source.html` -- per-site scoped browse/
  search page (`/source?site=<id>`), same lazy-thumbnail pattern as
  `app.js`, already got the same href-patch fix this session.
- `static/manga.js` / `manga.html` -- manga detail + chapter list +
  download page. Reads `site`, `url`, `title`, `thumbnail` from its own
  query string (set by whichever card/tile linked to it).

### How a search currently works, end to end

1. User submits the search box on `/search` (`app.js`). Query is pushed
   into the URL (`history.pushState`) so Back/Forward can restore it --
   this was itself a fix from an earlier session (see "What THIS session
   fixed" section further down in this file, item 2).
2. `startSearch(query)` fetches `/api/sites` (just `[{id, name, color,
   domain}, ...]`, no query yet -- `server.py`'s `api_sites()`), then
   calls `revealNextSite()`.
3. `revealNextSite()` builds site 1's row (skeleton placeholder cards),
   appends it, then **`await`s `loadSite()` fully before even creating
   site 2's row**. This sequential-await was itself a deliberate earlier
   fix (comment in the code explains: without it, site 2's scroll-reveal
   sentinel could already sit inside the trigger margin at page load,
   so site 2's results sometimes rendered before site 1's -- "results
   from a lower site show up first" bug). Only after site 1 fully
   resolves does a scroll-triggered `IntersectionObserver` sentinel get
   placed to reveal site 2 on scroll.
4. `loadSite()` calls `/api/search/<site_id>?q=...` -- this ONE HTTP
   request, server-side, runs that entire site's full `smart_search()`
   fan-out (see below) and returns the final ranked, deduped, uncapped
   result list in one response. This is the slow part: each site's
   fan-out is itself many real HTTP round-trips to that site's own
   search endpoint (site-search AJAX calls) plus up to 4 external API
   calls for alt-titles (deduped/cached across sites for the same query
   via the `lru_cache` mentioned above, so only the FIRST site to search
   a given query pays the alt-title-lookup cost).
5. Once a site's full result list comes back, `setUpHorizontalReveal()`
   renders the first `BATCH_SIZE = 9` cards immediately (more on
   horizontal scroll within that row). Each card (`buildCard()`) shows
   its thumbnail immediately IF `item.thumbnail` was already present in
   the search response; otherwise it shows a text-only placeholder
   (`.card-cover-title`) and kicks off `fetchThumbnailLazily()` in the
   background (now href-patching on resolve, per this session's fix).
6. `/api/sites` route in `server.py` returns sites in registry order
   (`sites.py`'s `SITES` list order) -- that's what fixes row order
   today, combined with step 3's strict sequential await.

### `smart_search.py` in detail -- the ranking/fan-out logic

For a given site's plain `search_fn(query) -> [{title, url, thumbnail}]`:

1. Run the literal query once, alone, first. Its results are added to a
   `seen` dict keyed by `url` (first-seen wins on dedup -- so if a later
   fan-out variant finds the same url, the literal query's copy, often
   richer/with-a-thumbnail, is kept).
2. Word fan-out: every word longer than 2 chars in the query, searched
   individually, run concurrently (`ThreadPoolExecutor`,
   `MAX_FANOUT_WORKERS = 6`).
3. Alt-title fan-out: `title_lookup.get_alternate_titles(query)` (cached
   per-query, see above) -- each alt title found is ALSO searched
   individually, same concurrent pool, same queries list as the word
   fan-out (both just get thrown into one `fanout_queries` list and
   `executor.map`'d together -- **there is currently no per-result
   tracking of which fan-out query (word vs. alt-title vs. literal)
   actually surfaced a given result** -- this matters for the toggle
   feature below).
4. Merge (dedup by url, first-seen-wins as above), then sort everything
   by `_rank_key(query, result_title)`:
   - Tier 0: exact match (case/whitespace-insensitive).
   - Tier 1: title contains the full query as one contiguous phrase;
     within-tier, tighter matches (query is more of the title) rank
     higher.
   - Tier 2: every query word appears somewhere in the title, just not
     as one phrase; within-tier, ranked by word-coverage ratio.
   - Tier 3: SOME but not all query words present; ranked by how many
     words matched.
   - Tier 4: no word overlap at all (this is where a pure alt-title-only
     match usually lands, since the alt title's own text may share
     nothing with what the user actually typed); ranked by
     `difflib.SequenceMatcher` similarity as a last resort.
   - Returns a tuple, ascending = better, so `sorted(..., key=_rank_key)`
     puts the best match first.
5. Logs (already present, useful for debugging without adding new
   logging): `smart_search(%r) -> %d unique result(s) after merge; top
   5: [(title, rank_key), ...]`.

### Task 1 -- parallelize site loading, show text before thumbnails

**Current:** strictly sequential per-site (`await loadSite()` before the
next row even exists), justified by the out-of-order bug described in
step 3 above.

**Wanted:** since there are only 4 sites today, fire all 4 sites'
`/api/search/<id>` requests in parallel (not sequential). As each
resolves, that row should render immediately with text-only
placeholders for every result at once (not waiting on thumbnails), then
thumbnails fill in per-card as they individually resolve (this part
already basically works via the existing lazy-thumbnail path once a
site's response is in hand -- the new part is not blocking the ROW
itself on anything but that site's own search call finishing).
Reserve the current sequential-reveal-on-scroll mechanism for handling
a future larger site count (explicitly: keep it as a fallback for when
more sites get added, don't rip it out).

**The catch:** naive parallelization reintroduces the exact bug that
motivated today's sequential design -- a faster site's row finishing
and rendering before a slower, earlier site's row. Solution needs to
decouple "visual position" from "resolution order": e.g. render all 4
row containers (with their skeleton loading state) in registry order
immediately/synchronously, THEN fire all 4 searches in parallel and let
each one fill in its own already-positioned row whenever its own
request resolves, regardless of which one finishes first.

**Needs clarification from the user before implementing** (they were
unclear on this point): "if inside things arent loaded you can make it
like not open any page before its fully loaded" -- could mean (a) don't
make a card clickable until its own thumbnail resolves, (b) don't let
navigation into `/manga` proceed until that manga's OWN detail data
(chapters etc, an entirely separate page/fetch) has loaded, or something
else. Ask before building this part.

### Task 2 -- back-navigation should restore results, not re-search

**Current:** both the initial `handoffQuery` check and the `popstate`
listener in `app.js` call `startSearch(query)` unconditionally -- Back
from `/manga` to `/search?q=...` always re-runs the ENTIRE multi-site
search fresh (all 4 sites' full smart_search fan-outs again), even
though nothing about the query changed.

**Wanted:** Back should restore the exact previous results (and ideally
scroll position) instantly, no re-fetch, no visible reload.

**Suggested approach (not yet validated with the user):** cache
rendered results (or just the raw per-site JSON responses) in
`sessionStorage`, keyed by the query string, and check that cache before
hitting `/api/search/<id>` again on a `popstate` restore. `sessionStorage`
is fine here -- this is a real browser page in this actual Flask app,
not a Claude Artifact/Visualizer sandbox (the "no browser storage APIs"
rule some Claude tooling enforces applies only to those sandboxed
preview environments, not to this project's own codebase).

**Open question to flag to the user:** if a manga was downloaded during
the visit to `/manga` and the user then hits Back, should the restored
cached results show updated "downloaded" state? Probably yes but that
implies at least a lightweight re-check isn't purely "restore from
cache and do nothing else" -- worth confirming expected behavior rather
than guessing.

### Task 3 -- ranking regression (user reports top matches landing 4th/5th)

The tiered ranker in `_rank_key` (detailed above) looks sound on paper
-- a genuine top match should already land in tier 0/1. The user says
recent versions feel regressed. **Do not attempt a fix without first
getting a fresh `manga_dl.log` from a reproduction with a specific,
named query** -- the log already prints exactly the diagnostic needed:
```
smart_search(%r) -> %d unique result(s) after merge; top 5: [(title, rank_key), ...]
```
That line alone will show whether (a) the ranking math itself is
computing a wrong tier/tiebreak for the actual top result, or (b)
something upstream of ranking is the real cause -- e.g. the dedup's
first-seen-wins merge keeping a worse title-string for a given url over
a better one, a site's own `search_fn` returning a wrong/stale title for
the right url, or the literal-query-first ordering interacting badly
with the concurrent fan-out's `executor.map` ordering. Get the query
text + that log line before writing any fix.

### Task 4 -- alt-title priority toggle

**Current gap:** results found only via the alt-title fan-out aren't
tagged as such anywhere -- `add_results()` just merges everything by
url with no provenance tracking, so `_rank_key` has no way to treat an
alt-title-sourced match differently from a word-fan-out-sourced one.
They currently just fall wherever their own title text's overlap with
the query lands them (usually tier 4, since an alt title's text often
shares nothing with what was typed).

**Wanted:** a UI toggle (button, likely near the search box in
`index.html`/`app.js`) that when ON, promotes alt-title-sourced matches
to rank right after tier-0 exact matches -- ahead of tier 2/3
word-overlap matches -- and when OFF, keeps today's behavior (alt-title
matches stay lowest priority). This needs:
1. `smart_search()` (or `add_results()` within it) to tag each result
   with whether it was found ONLY via an alt-title query (never via the
   literal query or a word-fan-out query for the same url).
2. `_rank_key` (or a second sort pass) to accept a
   `promote_alt_titles: bool` parameter and adjust tiering when true --
   e.g. an alt-title-tagged result gets tier 1.5-equivalent treatment
   instead of falling through to tier 4's no-overlap bucket.
3. The toggle's state needs to reach wherever ranking actually happens.
   Since ranking currently happens server-side (inside `smart_search()`,
   called per-site by `/api/search/<site_id>`), the toggle likely needs
   to be a query param on that endpoint (e.g.
   `/api/search/<id>?q=...&alt_titles=1`) rather than a client-only
   re-sort, since the client never sees the per-result tier info today
   (only the final sorted array) -- unless you decide to also return
   the tier/tag info to the client and let it re-sort locally without a
   new request, which would make toggling instant without re-hitting
   every site. Worth deciding which approach before implementing, since
   it changes the API response shape.

---



## What THIS session added (on top of everything below)

**Cover filename renamed to match Kotatsu exactly, and Kotatsu-imported
folders now show their cover too.**

- Locally cached covers are now written as `cover.<ext>` (no underscore),
  matching Kotatsu's own convention exactly, instead of the `_cover.<ext>`
  name a previous session invented. `common.find_cached_cover()` still
  also matches the old `_cover.<ext>` name so covers already cached
  before this change keep working with no re-download.
- Any manga folder under the storage root that has `.cbz` files in it
  now gets its cover picked up automatically if a `cover.<ext>` sits
  alongside them -- including folders this app never touched at all,
  e.g. copied straight in from a Kotatsu backup. No `_meta.json` or
  known `manga_url` required.
- New `/api/cover-by-slug?slug=<folder name>` route -- a pure disk
  lookup keyed by folder name (validated against path traversal), unlike
  `/api/cover?url=<manga_url>` which needs a manga_url on record. The
  Downloads library (`downloads.js`) now uses this for every row instead
  of the url-based route, since it already knows every row's folder name
  from its own `/api/downloads` scan. This is what makes Kotatsu-imported
  manga (which have no manga_url at all) show a real cover instead of
  nothing.
- `static/manga.js` (the manga detail page) is unchanged -- it's only
  ever opened with a `manga_url` in the query string, so the existing
  `/api/cover?url=...` route still applies there and benefits from the
  filename fix automatically.

## Run it

### On a PC

    uv run server.py

(or `pip install -r requirements.txt && python server.py` if you're not
using `uv`). Then open http://127.0.0.1:5000 in a browser. Storage root
defaults to `~/manga_dl/downloads`, changeable on the Settings page.

### On Android, standalone, no PC involved (Pydroid 3)

This runs entirely on the phone, no command line needed -- **Pydroid 3**
is a free Python IDE app (Play Store) with a GUI package installer and a
Run button, instead of Termux's terminal-based setup. The server still
only ever binds to `127.0.0.1` (localhost), so nothing leaves the phone
and no LAN/auth setup is needed. Everything below is free -- no in-app
purchase is required for any of this (Pydroid 3's paid add-ons are for
things like an offline pip mirror and a background-service mode; neither
is needed to run this project).

1. Install **Pydroid 3** from the Play Store.
2. First launch: Pydroid 3 will prompt to install its bundled pip/build
   tools -- let it finish (one-time, needs internet).
3. **Storage permission** -- open Android's own Settings app -> Apps ->
   Pydroid 3 -> Permissions, and grant it storage/"All files access".
   Without this, Pydroid can only see its own private app folder, and
   downloaded chapters won't show up in a comic reader app. (Older
   Pydroid/Android versions phrase this slightly differently -- look for
   "Files and media" or "All files access" under its permissions.)
4. Get the project onto the phone -- copy `manga_dl.zip` there (e.g.
   download it, or transfer via cable/cloud storage), then unzip it
   using your phone's Files app into somewhere like
   `Internal Storage/manga_dl` (not a folder private to another app).
5. In Pydroid 3, use its own file browser (folder icon) to open that
   `manga_dl` folder and open `server.py`.
6. Install dependencies -- tap the menu (three lines, top-left) -> **Pip**,
   then search for and install each of `flask`, `requests`,
   `beautifulsoup4`. (This is the GUI equivalent of
   `pip install -r requirements.txt`; no terminal typing needed, though
   Pydroid does also have a Terminal tab under the same menu if you'd
   rather run that command directly.)
7. Tap the **Run** (play) button with `server.py` open. The first run
   will print a `Running on http://127.0.0.1:5000` line in Pydroid's
   console -- leave that tab running.
8. Open **http://127.0.0.1:5000** in the phone's own browser (Chrome,
   Firefox, whatever). Same app, same code, just running on the phone.
9. **Storage root** -- on the Settings page (in the app, not Android's
   Settings), point the storage root at a folder under your phone's
   shared storage (e.g. `/storage/emulated/0/Manga`) instead of the
   default, so a gallery/comic-reader app can actually see the files.
   This only works once step 3's permission is granted.
10. Keep the Pydroid app open while you want the server available --
    the free version doesn't run it as a background service, so
    switching away from Pydroid for a long time (or Android killing it
    to save battery) can stop the server. That's fine for "open it,
    browse/download, close it" use, just not for a 24/7 always-on
    server -- if you want that later, Termux is still the better fit for
    that specific case since it can run headless.
11. To stop the server: go back to the Pydroid tab and tap Stop (or
    close the app). To run it again later: reopen `server.py` in Pydroid
    and hit Run again.
12. "Show file location" (the 3-dot menu on the manga page, and the
    equivalent on Downloads) opens the OS file manager via `xdg-open`,
    which doesn't exist on Android/Pydroid -- so this one convenience
    button will fail gracefully (shows "Couldn't open it" instead of
    crashing) rather than actually opening a file manager. It's not
    required for downloading/reading, just that one button.

## What THIS session added

**Locally cached cover thumbnails.** Previously, both the Downloads
library and the manga page's cover image pointed straight at the source
site's own thumbnail URL -- so a downloaded manga would fall back to the
plain text/colored tile whenever you were offline, or if that URL later
broke. Now, once a manga has at least one chapter actually downloaded,
its cover image is fetched once and saved locally as `_cover.<ext>`
right inside that manga's own folder, alongside its `.cbz` files and
`_meta.json`. This mirrors how apps like Kotatsu cache a manga's cover
instead of depending on the source site being reachable every time.

- `common.cache_cover_image()` / `common.find_cached_cover()` -- the
  actual fetch-once/find-on-disk logic. Silent-fail like every other
  thumbnail lookup in this project (a missing cover is never worth
  failing a chapter download over), and only ever fetches once per
  manga -- it skips entirely if `_cover.<ext>` already exists.
- Wired into `/api/download-chapter` (both the fresh-download and
  already-cached-chapter branches) so it happens automatically as part
  of downloading, no separate step. Also backfilled in `/api/chapters`
  for manga that already had chapters downloaded before this feature
  existed -- just open that manga's page once more and it'll get cached
  the same way.
- New `/api/cover?url=<manga_url>` route serves it (404 if nothing's
  cached yet -- not a hard error, same "nice-to-have" pattern as
  everywhere else here).
- Frontend (`downloads.js`'s `buildCoverImg`, `manga.js`'s
  `setCoverFromCacheOrFallback`): tries the local cache first, then the
  remote thumbnail URL, then gives up and lets the colored/text
  card-cover-title show through -- same layered "try, onerror, remove"
  pattern the Explore page's favicon tiles already use.

**NOT verified against a real download** (no network access in this
sandbox) -- the route/caching logic is exercised with a fake on-disk
cover in a quick script, but the actual "download a chapter -> real
cover shows up in the library" path needs a real run. Try it and let me
know if the cover doesn't show up, or shows up as a broken image (would
point at a Content-Type/extension mismatch worth checking).

## What this session did

Rebuilt the manga detail page and added an Explore section, aiming to
match the Kotatsu screenshots you sent (thumbnail/info layout, download
icon + 3-dot menu, the "Save manga" dialog, and a source-browsing page).

**Manga page (`static/manga.html` / `manga.js`)**
- Icon top bar: back arrow, share (copies the page link to clipboard),
  download icon (opens the modal below), 3-dot menu (View on source site
  / Show file location -- these used to be separate always-visible
  links/buttons, now tucked into the menu like the reference).
- Info card under the cover: Source / Chapters / On device. Deliberately
  does NOT show Author/Rating/State/Description like Kotatsu's real
  screenshot -- this project doesn't scrape any of that metadata yet, and
  I didn't want to fake rows with no data behind them. If you want those,
  that's new scraper work (per-site "get manga metadata" functions), not
  a UI change -- say the word and I'll scope it.
- Bottom bar: "Continue reading" button that jumps to the earliest
  downloaded-but-unread chapter. Hidden if nothing's downloaded yet.
  Backend change to support this: `/api/chapters` now also returns a
  per-chapter `read` flag (previously only an aggregate `read_count`
  existed), so this survives a page reload, not just the current tab.
- Save-manga modal: "The whole manga" vs "Next chapters" (dropdown of
  1/5/10/15/20/30/40/50/all-remaining, replacing the old chip row) +
  Start-download toggle + More options (custom chapter range, kept from
  the old batch panel so nothing was lost; destination directory shown
  read-only with a link to Settings -- there's no native folder-picker in
  a web app, so I didn't fake one). Per your note, dropped the CBZ
  single-file/multi-file format choice entirely.
- If "Start download" is off and you hit Save, it just closes the modal
  without downloading -- there's no persistent "queue for later" list
  yet, so that's the honest behavior today, not a stub.

**Explore + per-source browsing (new)**
- `/explore`: search bar (hands off to the existing cross-site search
  page via `/?q=...`), quick links to Downloads/Settings, and a grid of
  source tiles (colored initial per site -- no real logo images stored
  anywhere in this project, so this is the fallback, same idea as the
  existing card-cover-title fallback for missing thumbnails).
- `/source?site=<id>`: that source's own "latest" feed in a tile grid,
  plus a search box scoped to just that site. Tapping a tile goes to the
  same `/manga` page as everywhere else.
- Backend: each site in `sites.py` now has an optional `home_fn`.
  - **ManhwaTop/MangaTop (Madara sites):** implemented in
    `madara.get_home_listing()`, scraping `{base_url}/manga/?m_orderby=latest`.
    **Flagging this honestly: the selector is a standard-Madara-theme
    guess, NOT confirmed against either site's real HTML** (unlike
    `search()` and `get_search_page_thumbnails()` in the same file, which
    were both built from actual saved pages). If it comes back empty for
    a real request, that selector is the first thing to check -- save
    the page HTML and send it over.
  - **AsuraScans/hentai20:** `get_home_listing()` returns `None`
    (distinct from an empty list) meaning "not built yet" -- no real
    saved homepage HTML exists for either site in this project. The
    `/source` page shows an explicit "browsing isn't available for this
    source yet, try search" message rather than a fake empty grid.
    Next step: save each site's homepage/latest-listing HTML and send it
    over.
  - `/api/source/<id>/home` and `/api/source/<id>/search` are the two new
    endpoints backing this page.

## What THIS session fixed (on top of the mobile-UI session above)

1. **Modal/menu never actually closed.** Root cause: `.modal-overlay`,
   `.menu-dropdown`, and `.modal-more-panel` each set `display: flex`
   unconditionally in CSS, at the exact same specificity as the
   browser's built-in `[hidden] { display: none }` rule -- and an
   author stylesheet always wins that tie, so setting `.hidden = true`
   in JS was doing nothing visually. Fixed with one global
   `[hidden] { display: none !important; }` rule instead of patching
   each element individually (also fixes any future element with the
   same pattern).
2. **Browser Back went to a blank homepage instead of your search
   results.** The search page never put the query into the URL, so
   there was no history entry recording what you'd searched -- Back
   just landed on a bare, empty page. Fixed by pushing `?q=<query>`
   into the URL on search (both the cross-site search page and the
   per-source scoped search), so Back restores the exact results you
   were looking at. The manga page's back arrow now also uses real
   browser history (`history.back()`) instead of a hardcoded link to
   home, so it goes back to wherever you actually came from --
   search results, a source's browse page, wherever.
3. **Explore is now the homepage.** `/` serves what used to live at
   `/explore`; the old cross-site "search everything" page moved to
   `/search` (still reachable from Explore's nav and its own search
   box). All the nav links across every page were updated to match.
4. **Source logos on Explore.** Each tile now tries that site's real
   favicon (via Google's public favicon service, keyed off the
   domain already in `sites.py`'s `ALLOWED_THUMBNAIL_DOMAINS`) before
   falling back to the colored-initial tile if the image fails to
   load. Not a scrape of our own -- same "small icon for a domain"
   technique lots of RSS readers/browsers already use.
5. **The Termux "show file location" fix mentioned in an earlier
   session's handoff had NOT actually made it into this codebase** --
   `_open_in_file_manager()` still only had the Windows/Mac/xdg-open
   branches. Actually implemented now (needs `termux-api` installed in
   Termux + the Termux:API app from F-Droid; degrades gracefully to a
   normal error if that's missing, same as any other open-folder
   failure).


## far as I could confirm)
- Every route loads via Flask's test client (`/`, `/manga`, `/downloads`,
  `/settings`, `/explore`, `/source`, and all the new `/api/...` ones).
- Every element ID referenced in `manga.js` exists in `manga.html` (and
  vice versa) -- cross-checked programmatically, not just by eye.
- All modified `.py` files compile; all modified `.js` files pass
  `node --check`.
- **NOT verified: the actual scraping selectors against real live pages**
  (`madara.get_home_listing`, the Explore tile flow end-to-end, the
  Kotatsu-visual-fidelity of the modal). I have no network access in this
  sandbox. Next session: run it for real, click through Explore -> a
  Madara source -> browse feed, and the Save-manga modal, and tell me
  what's off -- screenshots help a lot, same as last time with style.css.

## Still open
1. Metadata scraping (author/rating/state/description) if you want the
   info card to match Kotatsu's fuller field set -- currently skipped,
   see above.
2. AsuraScans/hentai20 home-feed scrapers -- need real saved HTML.
3. Confirm the Madara home-feed selector against a real ManhwaTop/
   MangaTop page.
4. "Hundreds of websites" scaling: the `home_fn`/`search_fn`/
   `chapter_list_fn` per-site registry pattern in `sites.py` is meant to
   make this additive (one new module + one registry entry per site) --
   worth a sanity check once site #5 or #6 gets added, to catch anything
   that's secretly still single-source-shaped.
5. Mobile-responsive CSS pass on everything BUT the manga page (Explore/
   source pages got fresh CSS this session and should already be
   phone-sized; downloads/settings/index haven't been touched).
