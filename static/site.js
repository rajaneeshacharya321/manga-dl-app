/**
 * Small, page-agnostic enhancements shared by every static page --
 * intentionally kept separate from app.js/explore.js/source.js/etc, which
 * each own a single page's actual data-fetching and rendering. Nothing in
 * here knows about manga, sites, or downloads; it only touches DOM
 * structure every page already has (the #preloader div, a search input if
 * present) or creates itself (the scroll-to-top button).
 */
(() => {
  "use strict";

  /* ---------------------------------------------------------------- */
  /* Preloader                                                         */
  /* ---------------------------------------------------------------- */
  // Shown instantly (it's inline markup, not JS-created) so it actually
  // covers first paint; kept up for at least MIN_VISIBLE_MS so it never
  // just flickers on a fast connection load, then faded out.
  const MIN_VISIBLE_MS = 120;

  function hidePreloader() {
    const el = document.getElementById("preloader");
    if (!el) return;
    const shownAt = window.__preloaderShownAt || performance.now();
    const elapsed = performance.now() - shownAt;
    const wait = Math.max(0, MIN_VISIBLE_MS - elapsed);
    setTimeout(() => {
      el.classList.add("preloader-hide");
      // Remove after the fade finishes so it can't ever intercept clicks --
      // transitionend is the normal path, the timeout is just a fallback
      // for the (rare) case a browser skips it, e.g. display:none applied
      // elsewhere mid-transition.
      let removed = false;
      const remove = () => {
        if (removed) return;
        removed = true;
        el.remove();
      };
      el.addEventListener("transitionend", remove, { once: true });
      setTimeout(remove, 600);
    }, wait);
  }

  window.__preloaderShownAt = performance.now();
  if (document.readyState === "complete") {
    hidePreloader();
  } else {
    window.addEventListener("load", hidePreloader, { once: true });
  }

  /* ---------------------------------------------------------------- */
  /* Client-side chapter open                                          */
  /* ---------------------------------------------------------------- */
  // Why this exists: /api/open-chapter's server-side open (_open_chapter
  // in server.py) only ever affects whatever machine the Flask server
  // itself is running on -- a server subprocess can't reach out and open
  // a file on a *different* device that's merely browsing to it. That's
  // the "opens Yomikiru on my PC" bug: browsing from a phone to a server
  // running on a PC opened the file on the PC, not the phone. Only the
  // client (this code, in the phone's own browser) can act on its own
  // device -- so this always runs a plain navigation to the raw file
  // URL, letting the browser download it locally regardless of where
  // the server itself happens to be running.
  //
  // What this does NOT do (corrected from an earlier, wrong attempt):
  // hand the file to Kotatsu directly via an `intent://` VIEW request.
  // That was tried in an earlier version of this function and it cannot
  // work -- checked directly against Kotatsu's own AndroidManifest.xml
  // (KotatsuApp/Kotatsu on GitHub, `devel` branch) this session: its only
  // exported VIEW intent-filters are a kotatsu.app web deep-link and a
  // `kotatsu://manga` scheme for opening a manga from one of ITS OWN
  // catalog sources by URL -- there is no intent-filter anywhere in the
  // manifest for a comic/archive mimetype (no `application/x-cbz`,
  // `application/vnd.comicbook+zip`, etc.), so Android has nothing to
  // match an explicit `package=org.koitharu.kotatsu` VIEW intent against
  // for a local file. It silently falls through to the fallback URL
  // every time -- i.e. it never actually opened Kotatsu, it was already
  // just downloading, the same as what happens below.
  //
  // Kotatsu instead only ever reads local chapters by *scanning a folder
  // you've told it about* (Kotatsu's own Settings -> Storage -> Local
  // manga directories) -- there's no "hand it one file" mechanism to tap
  // into from outside the app. Re-verified directly against Kotatsu's
  // actual source this session (not just the manifest): its Import flow
  // (ImportDialogFragment) only ever runs from an in-app SAF picker the
  // *user* taps inside Kotatsu -- there's no intent-filter (ACTION_SEND,
  // a receiving GET_CONTENT, etc.) anywhere in the manifest that would let
  // an outside app hand it a file. Real Android/Kotatsu platform limit,
  // not a bug here -- see the chat reply for what actually gets chapters
  // into Kotatsu automatically (short version: point a Kotatsu "Local
  // storage" directory at wherever this app's downloads end up on the
  // *same phone* -- manga_dl already saves one folder per manga with one
  // .cbz per chapter inside, which is exactly the layout Kotatsu's own
  // local scanner expects, so once that folder is added there, nothing
  // further needs to happen here for future chapters).
  //
  // On Android, since we can't hand Kotatsu the file directly, the next
  // best thing this function CAN do for real: start the download, then
  // (after a short delay, so the download actually gets to fire before the
  // page navigates again) bring Kotatsu itself to the foreground via the
  // real LAUNCHER intent-filter below -- so tapping "Read" is one action
  // instead of two (download, then separately hit "Open Kotatsu"). This
  // only helps once the download folder is already registered as a local
  // directory in Kotatsu -- otherwise it just opens Kotatsu to wherever it
  // last was, same as tapping its icon.
  window.openChapterFile = function openChapterFile(fileUrl) {
    window.location.href = new URL(fileUrl, location.href).href;
    if (/Android/i.test(navigator.userAgent || "") && window.openKotatsuApp) {
      setTimeout(window.openKotatsuApp, 700);
    }
  };

  // A real, verified affordance: Kotatsu's MainActivity DOES declare a
  // normal LAUNCHER intent-filter (action.MAIN + category.LAUNCHER), so
  // this reliably opens the app itself on Android if it's installed --
  // it just can't jump straight to a specific chapter (see above), only
  // to wherever Kotatsu's own UI lands by default.
  window.openKotatsuApp = function openKotatsuApp() {
    window.location.href =
      "intent://launch#Intent;package=org.koitharu.kotatsu;" +
      "action=android.intent.action.MAIN;" +
      "category=android.intent.category.LAUNCHER;" +
      "S.browser_fallback_url=" +
      encodeURIComponent("https://play.google.com/store/apps/details?id=org.koitharu.kotatsu") +
      ";end";
  };

  /* ---------------------------------------------------------------- */
  /* Scroll-to-top                                                     */
  /* ---------------------------------------------------------------- */
  // Only worth having on pages tall enough to scroll in the first place --
  // built lazily on first scroll past the threshold rather than on every
  // page load, so short pages (Settings, empty Downloads) never grow an
  // unused button in the DOM.
  const SHOW_AFTER_PX = 480;
  let scrollBtn = null;

  function ensureScrollBtn() {
    if (scrollBtn) return scrollBtn;
    scrollBtn = document.createElement("button");
    scrollBtn.type = "button";
    scrollBtn.className = "scroll-top-btn";
    scrollBtn.setAttribute("aria-label", "Back to top");
    scrollBtn.textContent = "\u2191";
    scrollBtn.addEventListener("click", () => {
      window.scrollTo({ top: 0, behavior: "smooth" });
    });
    document.body.appendChild(scrollBtn);
    return scrollBtn;
  }

  let ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => {
      const past = window.scrollY > SHOW_AFTER_PX;
      if (past) ensureScrollBtn().classList.add("visible");
      else if (scrollBtn) scrollBtn.classList.remove("visible");
      ticking = false;
    });
  }
  window.addEventListener("scroll", onScroll, { passive: true });

  /* ---------------------------------------------------------------- */
  /* "/" focuses the page's search box                                 */
  /* ---------------------------------------------------------------- */
  // Common convention (GitHub, Slack, etc). Skipped entirely while the
  // person is already typing in any input/textarea/contenteditable, so it
  // never steals a literal "/" they meant to type.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
    const active = document.activeElement;
    const typing = active && (
      active.tagName === "INPUT" ||
      active.tagName === "TEXTAREA" ||
      active.isContentEditable
    );
    if (typing) return;
    const input = document.querySelector(".search-input");
    if (!input) return;
    e.preventDefault();
    input.focus();
    if (input.select) input.select();
  });
})();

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
