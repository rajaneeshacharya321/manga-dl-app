/*
 * The "Titles" selector: how many titles one search tries. Shared by the
 * Search page (app.js) and the per-source page (source.js).
 *
 *   direct   the title exactly as typed, ONE request per site. The default:
 *            the fastest, and it trusts each site's own search.
 *   alt      the typed title + an English alternative + the native title in
 *            English letters (3 in all). Looks the other names up online
 *            first, so a search takes a few seconds longer.
 *   custom   the typed title + the most popular other titles, N in all
 *            (2-12). The slowest: every extra title is one more request to
 *            every site.
 *
 * The choice is remembered in localStorage (so it also applies to searches
 * handed over from Explore) and sent to the server as
 *   ?titles=direct|alt|custom&n=<count>     (n only for custom)
 * -- see search_policy.py. The server answers with "titles": the titles it
 * really searched, which this module shows in the note under the search bar.
 *
 * Everything lives inside one function and the only global is
 * window.TitleMode: app.js and source.js each declare their own top-level
 * consts (form, input, mode, ...), and a second classic script declaring the
 * same name would stop the whole page's script from running.
 */
(() => {
  "use strict";

  const STORAGE_KEY = "manga_dl:title-mode";
  const MODES = ["direct", "alt", "custom"];
  const COUNT_MIN = 2;
  const COUNT_MAX = 12;
  const COUNT_DEFAULT = 5;
  const DOT = " \u00b7 ";

  const HELP =
    "Typed: the title you typed, one request per site -- the fastest.\n" +
    "+ Alt: also an English title and the native title (3 in all) -- a few seconds slower.\n" +
    "Custom: also the most popular other titles, as many as you choose -- the slowest.";

  const state = { mode: "direct", count: COUNT_DEFAULT };

  // What the server says the current search tried: null until the first site
  // answers, then the list of titles (just the typed one when the lookup found
  // nothing else). `active` is false while no search is on screen, so the note
  // stays hidden before the first search and on the source page's home feed.
  // `waiting` is true from the start of a search until a site has reported its
  // titles or the page calls finish(): it keeps "looking up..." from staying on
  // screen when no site ever reports any (all failed, or none uses the lookup).
  let titles = null;
  let active = false;
  let waiting = false;

  let noteEl = null;
  let selectEl = null;
  let countEl = null;
  let hostEl = null;
  let onChange = null;

  function clampCount(value) {
    const n = parseInt(value, 10);
    if (Number.isNaN(n)) return COUNT_DEFAULT;
    return Math.max(COUNT_MIN, Math.min(COUNT_MAX, n));
  }

  function load() {
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
      if (saved && MODES.includes(saved.mode)) {
        state.mode = saved.mode;
        state.count = clampCount(saved.count);
      }
    } catch (err) {
      // Storage blocked or holding junk -- the defaults are fine.
    }
  }

  function save() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (err) {
      // Remembering the choice is a nicety, never worth an error.
    }
  }

  load();

  /* ---------------------------------------------------------------- */
  /* What the page asks the server for                                  */
  /* ---------------------------------------------------------------- */

  // A string that is different for every mode (and every custom count): used
  // in cache keys, so results for one mode are never served for another.
  function key() {
    return state.mode === "custom" ? `custom${state.count}` : state.mode;
  }

  // Adds the mode to a URLSearchParams and returns it.
  function params(qs) {
    qs.set("titles", state.mode);
    if (state.mode === "custom") qs.set("n", String(state.count));
    return qs;
  }

  /* ---------------------------------------------------------------- */
  /* The note under the search bar                                      */
  /* ---------------------------------------------------------------- */

  function noteText() {
    if (!active || state.mode === "direct") return { text: "", warn: false };
    if (titles === null) {
      if (!waiting) return { text: "", warn: false };
      return {
        text: state.mode === "alt"
          ? "Alt titles: looking up an English title and the native title first, so this search takes a few seconds longer."
          : `Custom: looking up the ${state.count - 1} most popular other titles first. This is the slowest mode -- every extra title is another request to each site.`,
        warn: false,
      };
    }
    if (titles.length <= 1) {
      return {
        text: "No other titles found for this one (the lookup services didn't answer or don't know it), so only the title you typed was searched.",
        warn: true,
      };
    }
    return { text: `Searched under ${titles.length} titles: ${titles.join(DOT)}`, warn: false };
  }

  function renderNote() {
    if (!noteEl) return;
    const { text, warn } = noteText();
    noteEl.textContent = text;
    noteEl.hidden = !text;
    noteEl.classList.toggle("title-mode-note--warn", warn);
  }

  // A new search is starting: forget the previous search's titles.
  function resetTitles() {
    active = true;
    waiting = true;
    titles = null;
    renderNote();
  }

  // No search is on screen (home feed, nothing typed yet): hide the note.
  function idle() {
    active = false;
    waiting = false;
    titles = null;
    renderNote();
  }

  // The server's answer for one site. Sites whose scraper doesn't go through
  // smart_search() answer with an empty list -- that says nothing, so it is
  // ignored. Every site of one search normally reports the same list; if they
  // ever differ (a lookup that timed out for one of them), the longest wins.
  // Returns true when the list was used.
  function setTitles(list) {
    if (!Array.isArray(list) || list.length === 0) return false;
    waiting = false;
    if (titles === null || list.length > titles.length) titles = list.slice();
    renderNote();
    return true;
  }

  // The page has heard from every site it was going to wait for. If none of
  // them reported its titles, "looking up..." would be out of date -- drop it.
  function finish() {
    waiting = false;
    renderNote();
  }

  // For a site row's status line: " · 3 titles" and a tooltip listing them.
  function rowNote(list) {
    if (!Array.isArray(list) || list.length < 2) return { text: "", tip: "" };
    return { text: `${DOT}${list.length} titles`, tip: `Searched as: ${list.join(" | ")}` };
  }

  /* ---------------------------------------------------------------- */
  /* The controls                                                       */
  /* ---------------------------------------------------------------- */

  function syncControls() {
    selectEl.value = state.mode;
    countEl.value = String(state.count);
    countEl.hidden = state.mode !== "custom";
    hostEl.classList.toggle("title-mode--on", state.mode !== "direct");
  }

  // The mode (or the custom count) changed: remember it and let the page
  // re-run its current search under the new mode.
  function commit() {
    titles = null;
    waiting = active;
    save();
    syncControls();
    renderNote();
    if (onChange) onChange();
  }

  function option(value, text) {
    const o = document.createElement("option");
    o.value = value;
    o.textContent = text;
    return o;
  }

  // host: an empty element the controls are built into. options.noteEl: the
  // element that shows the note. options.onChange(): called after the person
  // picked another mode or count.
  function mount(host, options = {}) {
    hostEl = host;
    noteEl = options.noteEl || null;
    onChange = typeof options.onChange === "function" ? options.onChange : null;

    host.textContent = "";
    host.classList.add("title-mode");

    const label = document.createElement("label");
    label.className = "title-mode-label";
    const caption = document.createElement("span");
    caption.className = "title-mode-caption";
    caption.textContent = "Titles";

    selectEl = document.createElement("select");
    selectEl.id = "title-mode-select";
    selectEl.className = "title-mode-select";
    selectEl.title = HELP;
    selectEl.append(option("direct", "Typed"), option("alt", "+ Alt"), option("custom", "Custom"));
    label.append(caption, selectEl);

    countEl = document.createElement("input");
    countEl.id = "title-mode-count";
    countEl.className = "title-mode-count";
    countEl.type = "number";
    countEl.min = String(COUNT_MIN);
    countEl.max = String(COUNT_MAX);
    countEl.step = "1";
    countEl.inputMode = "numeric";
    countEl.setAttribute("aria-label", `How many titles to search, the typed one included (${COUNT_MIN}-${COUNT_MAX})`);
    countEl.title = `How many titles to search, the typed one included (${COUNT_MIN}-${COUNT_MAX})`;

    host.append(label, countEl);

    selectEl.addEventListener("change", () => {
      state.mode = MODES.includes(selectEl.value) ? selectEl.value : "direct";
      commit();
    });

    countEl.addEventListener("change", () => {
      state.count = clampCount(countEl.value);
      countEl.value = String(state.count);
      if (state.mode === "custom") {
        commit();
      } else {
        save();
      }
    });

    // Enter in the count box applies it (via the change event on blur)
    // instead of submitting the whole search form.
    countEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        countEl.blur();
      }
    });

    syncControls();
    renderNote();
  }

  window.TitleMode = {
    mount,
    key,
    params,
    resetTitles,
    idle,
    setTitles,
    finish,
    rowNote,
  };
})();
