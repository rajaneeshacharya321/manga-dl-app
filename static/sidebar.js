/*
 * Shared left navigation bar. Loaded at the top of <body> on every page, so
 * the same links show everywhere without copying markup into each HTML file.
 * The styles are in style.css (".sidebar", shown from 900px wide up; narrower
 * windows keep each page's own top bar).
 *
 * The Explore page ships its own copy of the markup and is skipped here.
 */
(() => {
  "use strict";

  // The full-screen loading cover (#preloader) is only worth showing the first
  // time the app opens in this tab. On every later page change it just blanked
  // the whole window -- sidebar included -- for a moment, which read as a
  // flash. Pages are served locally, so they paint fast enough without it.
  try {
    if (sessionStorage.getItem("manga_dl:seen")) {
      const st = document.createElement("style");
      st.textContent = "#preloader{display:none!important}";
      document.head.appendChild(st);
    } else {
      sessionStorage.setItem("manga_dl:seen", "1");
    }
  } catch (err) {
    // Storage blocked: the cover just shows as before.
  }

  // The Explore page carries its own copy of the sidebar markup.
  const ownSidebar = document.body.hasAttribute("data-own-sidebar");

  const ICONS = {
    explore: '<circle cx="12" cy="12" r="9"/><path d="m15.5 8.5-2 5-5 2 2-5Z"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    favorites: '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8Z"/>',
    downloads: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
    verify: '<path d="M12 3 4 6v6c0 4.5 3.2 8 8 9 4.8-1 8-4.5 8-9V6Z"/><path d="m9 12 2.2 2.2L15.5 10"/>',
    history: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1Z"/>',
  };

  ICONS.local = '<path d="M3 6h7l2 2h9v11H3Z"/>';
  ICONS.home = '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10v10h4.5v-6h4v6h4.5V10"/>';

  const MAIN = [
    ["home", "Home", "/"],
    ["explore", "Explore", "/explore"],
    ["search", "Search", "/search"],
    ["favorites", "Favorites", "/favorites"],
    ["downloads", "Downloads", "/downloads"],
    ["local", "Local storage", "/local.html"],
  ];
  const BOTTOM = [["settings", "Settings", "/settings"]];

  // Which entry the current page belongs to. Series pages (/manga,
  // /manga-local) belong to none of them.
  function activeKey(path) {
    if (path === "/" || path.startsWith("/history")) return "home";
    if (path === "/explore" || path.startsWith("/source")) return "explore";
    if (path.startsWith("/search")) return "search";
    if (path.startsWith("/local")) return "local";
    if (path.startsWith("/favorites")) return "favorites";
    if (path.startsWith("/downloads")) return "downloads";
    if (path.startsWith("/verify")) return "verify";
    if (path.startsWith("/settings") || path.startsWith("/rankings") || path.startsWith("/removed")) {
      return "settings";
    }
    return "";
  }

  const active = activeKey(location.pathname);

  // Empty Favorites / Downloads / History: an original line mascot, a heading and a way forward instead of one grey line.
  // (A sprout on a round bean, with a small accent heart; drawn here, not taken from any other app.)
  const MASCOT =
    `<svg class="mascot" viewBox="0 0 200 170" fill="none" stroke="currentColor" stroke-width="3.5" ` +
    `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">` +
    `<path d="M100 150c-36 0-58-20-58-52 0-36 24-62 58-62s58 26 58 62c0 32-22 52-58 52z"/>` +
    `<circle cx="78" cy="98" r="9"/><circle cx="122" cy="98" r="9"/>` +
    `<circle cx="78" cy="98" r="2.6" fill="currentColor" stroke="none"/><circle cx="122" cy="98" r="2.6" fill="currentColor" stroke="none"/>` +
    `<path d="M100 36c0-14 8-24 22-26-1 14-9 24-22 26zM100 36v-9"/>` +
    `<path d="M76 150l-6 9M100 152v9M124 150l6 9"/>` +
    `<path class="mascot-accent" d="M152 44c-5-7-15-1-10 6l10 10 10-10c5-7-5-13-10-6z"/></svg>`;
  window.showEmptyState = (el, key, heading, text) => {
    el.className = "empty-state";
    el.innerHTML =
      MASCOT + `<strong>${heading}</strong><span>${text}</span><a class="btn btn--primary" href="/search">Find manga</a>`;
  };

  function link([key, label, href]) {
    const a = document.createElement("a");
    a.className = "sidebar-link" + (key === active ? " sidebar-link--active" : "");
    a.href = href;
    a.innerHTML =
      `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" ` +
      `stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[key]}</svg>` +
      `<span>${label}</span>`;
    return a;
  }

  // Phone layout: a bottom tab bar, icons only (the label is kept as the
  // accessible name). Shown below 900px; the sidebar takes over above that.
  const tabbar = document.createElement("nav");
  tabbar.className = "tabbar";
  tabbar.setAttribute("aria-label", "Main navigation");
  // The phone bar has its own order: Home, Explore, Settings (far right). No Search, Favorites or Downloads tab:
  // Explore has the search box and shortcuts to Favorites / Downloads.
  const entries = MAIN.concat(BOTTOM);
  const tabActive = ["search", "local", "downloads", "favorites"].includes(active) ? "explore" : active;
  ["home", "explore", "settings"].map((k) => entries.find((e) => e[0] === k)).forEach((entry) => {
    const a = link(entry);
    a.className = "tabbar-link" + (entry[0] === tabActive ? " tabbar-link--active" : "");
    a.setAttribute("aria-label", entry[1]);
    a.title = entry[1];
    a.querySelector("span").className = "tabbar-label";
    tabbar.appendChild(a);
  });
  document.body.appendChild(tabbar);

  // mobile.css and theme.css are linked in each page's <head>, so the first paint already has the current look.
  const vp = document.querySelector('meta[name="viewport"]');
  if (vp && !/viewport-fit/.test(vp.content)) vp.content += ", viewport-fit=cover";
  if (window.MangaDLNative || /MangaDLApp/.test(navigator.userAgent)) document.documentElement.classList.add("is-app");

  if (!ownSidebar) {
    const aside = document.createElement("aside");
    aside.className = "sidebar";
    aside.setAttribute("aria-label", "Main navigation");

    // No "manga_dl" wordmark at the top (the phone app has none either), and no Search / Favorites entries:
    // those live in Explore (its search box and its shortcut buttons). Pages that belong to a removed entry
    // (/search, /favorites) light up Explore, the same way the phone's tab bar does.
    const sideActive = ["search", "favorites"].includes(active) ? "explore" : active;
    // Collapse button (icons only when collapsed); the choice is remembered.
    const COLLAPSE_KEY = "manga_dl:sidebar-collapsed";
    const setCollapsed = (on) => {
      document.body.classList.toggle("sidebar-collapsed", on);
      try { localStorage.setItem(COLLAPSE_KEY, on ? "1" : "0"); } catch (err) { /* storage blocked: not remembered */ }
    };
    try { if (localStorage.getItem(COLLAPSE_KEY) === "1") document.body.classList.add("sidebar-collapsed"); } catch (err) { /* ignore */ }
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "sidebar-toggle";
    toggle.setAttribute("aria-label", "Collapse or expand the sidebar");
    toggle.title = "Collapse / expand";
    toggle.innerHTML =
      '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16"/></svg>';
    toggle.addEventListener("click", () => setCollapsed(!document.body.classList.contains("sidebar-collapsed")));

    const sideLink = (entry) => {
      const a = link(entry);
      a.title = entry[1];
      a.classList.toggle("sidebar-link--active", entry[0] === sideActive);
      return a;
    };

    const nav = document.createElement("nav");
    nav.className = "sidebar-nav";
    MAIN.filter(([key]) => key !== "search" && key !== "favorites").forEach((entry) => nav.appendChild(sideLink(entry)));

    const bottom = document.createElement("div");
    bottom.className = "sidebar-bottom";
    BOTTOM.forEach((entry) => bottom.appendChild(sideLink(entry)));

    aside.append(toggle, nav, bottom);
    document.body.prepend(aside);
    document.body.classList.add("has-sidebar");
  }
  document.body.classList.add("has-tabbar");

  /* ---- Back navigation: the phone's back button (MainActivity asks window.__appBack) and the on-screen arrow ----
     Home is the first screen: back there never walks into an old search, the app asks to press back again to quit.
     Explore and Settings are tabs: back goes to Home. On a search, back first returns to the empty search box
     (app.js handles that), then to where the search was started. Anything else goes back one step. */
  const parentOf = (path) => {
    if (path.startsWith("/settings/")) return path === "/settings/directories" ? "/settings/downloads" : "/settings";
    if (path.startsWith("/rankings") || path.startsWith("/removed")) return "/settings";
    if (/^\/(search|favorites|downloads|local|source|verify)/.test(path)) return "/explore";
    return "/";
  };
  function appBack() {
    const path = location.pathname;
    // A page can consume the press (close a menu, clear a selection) with event.preventDefault().
    if (!window.dispatchEvent(new CustomEvent("appback", { cancelable: true }))) return "handled";
    if (path === "/" || path.startsWith("/history")) return "exit";
    if (path === "/explore" || path === "/settings") { location.replace("/"); return "handled"; }
    if (history.length > 1) history.back(); else location.replace(parentOf(path));
    return "handled";
  }
  window.__appBack = appBack;

  // Pages with no back arrow of their own (Favorites, Local storage, Search, Rankings...) get one, so no page has an
  // empty top-left corner. Home and Explore are the main screens and have none.
  const onReady = (fn) => (document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", fn) : fn());
  const isMainScreen = ownSidebar || location.pathname === "/" || location.pathname === "/explore" || location.pathname.startsWith("/history");
  onReady(() => {
    const hasOwnBack = document.querySelector(".kt-appbar-btn, #dl-back, #back-btn, .back-icon-btn, .manga-topbar, .history-page");
    if (hasOwnBack || isMainScreen) return;
    const css = document.createElement("style");
    css.textContent =
      ".app-backbar{display:flex;align-items:center;padding:calc(6px + env(safe-area-inset-top,0px)) 8px 0;position:sticky;top:0;z-index:30;background:var(--ink,#0f1013)}" +
      ".app-backbtn{width:44px;height:44px;border:0;border-radius:50%;background:none;color:var(--text,#e3e2e9);display:grid;place-items:center;padding:0;cursor:pointer}" +
      ".app-backbtn:active{background:#ffffff1f}.app-backbtn svg{width:24px;height:24px;fill:currentColor;display:block}" +
      "@media (min-width:900px){.app-backbar{display:none}}" +
      "@media (max-width:899px){.app-backbar~.topbar{padding-top:.3rem}}";
    document.head.appendChild(css);
    const backBar = document.createElement("div");
    backBar.className = "app-backbar";
    backBar.innerHTML =
      '<button type="button" class="app-backbtn" aria-label="Back"><svg viewBox="0 0 24 24"><path d="M20 11H7.83l5.59-5.59L12 4l-8 8 8 8 1.41-1.41L7.83 13H20v-2z"/></svg></button>';
    backBar.firstChild.addEventListener("click", appBack);
    document.body.prepend(backBar);
  });

  // A top bar that only held the wordmark and the page links says nothing the
  // sidebar doesn't (Settings, Downloads, Favorites): hide it on wide windows
  // instead of leaving an empty strip. Bars with anything else in them (a
  // search form, a back button) stay.
  onReady(() => document.querySelectorAll("header.topbar").forEach((bar) => {
    const onlyNav = Array.from(bar.children).every(
      (el) => el.matches("a.wordmark") || el.matches(".topbar-nav")
    );
    if (onlyNav) bar.classList.add("topbar--redundant");
  }));
})();
