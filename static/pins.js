/*
 * Pinned order for list pages (Local storage, Downloads), on top of reorder.js.
 *
 *   await PinList.load(scope)                       // before the first render
 *   PinList.sort(scope, items, keyOf)               // pinned items first, in pinned order
 *   PinList.badge(scope, key, onChange)             // small pin icon element for a pinned item (tap = unpin), or null
 *   PinList.attach({ scope, container, itemSelector, keyOf, onChange })   // hold + drag
 *
 * Hold an item, drag it to the top of the list and let go: it is pinned there. Drag a pinned item among the pinned
 * ones to reorder them; drag it below them to unpin. Pins are saved on the server (/api/pins/<scope>).
 */
(function () {
  "use strict";
  const cache = {};
  const keysOf = (scope) => cache[scope] || [];

  async function load(scope) {
    try {
      const r = await fetch(`/api/pins/${scope}`);
      cache[scope] = ((await r.json()).keys || []).map(String);
    } catch (err) { cache[scope] = cache[scope] || []; }
    return cache[scope];
  }

  async function save(scope, keys) {
    cache[scope] = keys;
    try {
      await fetch(`/api/pins/${scope}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ keys }) });
    } catch (err) { /* kept in memory for this page view */ }
  }

  function sort(scope, items, keyOf) {
    const ks = keysOf(scope);
    const rank = (it) => { const i = ks.indexOf(String(keyOf(it))); return i < 0 ? 1e9 : i; };
    return items.map((it, i) => [it, i]).sort((a, b) => (rank(a[0]) - rank(b[0])) || (a[1] - b[1])).map((p) => p[0]);
  }

  function badge(scope, key, onChange) {
    if (!keysOf(scope).includes(String(key))) return null;
    const pin = document.createElement("span");
    pin.className = "source-tile-pin list-pin";
    pin.setAttribute("role", "button");
    pin.setAttribute("data-no-drag", "");
    pin.tabIndex = 0;
    pin.title = "Pinned. Tap to unpin";
    pin.setAttribute("aria-label", "Unpin");
    pin.innerHTML = '<svg viewBox="0 0 24 24" width="13" height="13" fill="currentColor" aria-hidden="true"><path d="M16 3l5 5-2 1-3 3 .5 4-1.5 1.5L11 12l-6 6-1-1 6-6-4.5-4.5L7 5l4 .5 3-3z"/></svg>';
    const unpin = async (ev) => {
      ev.preventDefault(); ev.stopPropagation();
      await save(scope, keysOf(scope).filter((k) => k !== String(key)));
      if (onChange) onChange();
    };
    pin.addEventListener("click", unpin);
    pin.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") unpin(ev); });
    return pin;
  }

  function attach(o) {
    if (!window.enableReorder) return;
    enableReorder({
      container: o.container,
      itemSelector: o.itemSelector,
      holdMs: 450,
      enabled: o.enabled || (() => true),
      onDrop: async ({ item, to }) => {
        const items = Array.from(o.container.querySelectorAll(o.itemSelector)).filter((el) => !el.classList.contains("reorder-ghost"));
        const dom = items.map((el) => String(o.keyOf(el)));
        const key = String(o.keyOf(item));
        const old = keysOf(o.scope);
        const p = old.filter((k) => dom.includes(k)).length;      // pinned items on this page right now
        const was = old.includes(key);
        let next = null;
        if (was) {
          next = to < p ? dom.slice(0, p) : old.filter((k) => k !== key);   // reorder among pins, or dropped below them = unpin
        } else if (to <= p) {
          next = dom.slice(0, p + 1);                                       // dropped at the top = pin there
        }
        if (next) {
          const kept = old.filter((k) => !dom.includes(k));                 // pins of items not shown right now stay
          await save(o.scope, next.concat(kept));
        }
        if (o.onChange) o.onChange();
      },
    });
  }

  window.PinList = { load, sort, badge, attach, isPinned: (s, k) => keysOf(s).includes(String(k)) };
})();
