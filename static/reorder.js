/*
 * Hold-and-drag reordering for a grid or list, like moving icons on a phone home screen.
 *
 *   enableReorder({
 *     container,            // element holding the items
 *     itemSelector,         // CSS selector of one item (direct or nested child of container)
 *     enabled: () => bool,  // optional: return false to switch dragging off (e.g. in edit mode)
 *     onDrop: ({item, from, to}) => void,   // called once, after a drop that changed the position
 *   });
 *
 * Press and hold an item (about 0.4 s, finger or mouse): it lifts, a copy follows the pointer and the other items
 * move out of the way. Letting go drops it there. Moving before the hold is over cancels it, so scrolling and clicking
 * work as usual. Esc cancels a drag in progress. Anything inside an item marked data-no-drag never starts a drag.
 * One file for every platform: the same pointer events work with a mouse, a touch screen and the Android app.
 */
(function () {
  "use strict";

  const HOLD_MS = 380;
  const MOVE_TOLERANCE = 8;

  window.enableReorder = function enableReorder(opts) {
    const container = opts.container;
    const itemSelector = opts.itemSelector;
    const enabled = opts.enabled || (() => true);
    const onDrop = opts.onDrop || (() => {});
    const holdMs = opts.holdMs || HOLD_MS;

    let press = null;   // finger/button is down, hold timer running
    let drag = null;    // an item has been picked up
    let suppressClickUntil = 0;

    const items = () => Array.from(container.querySelectorAll(itemSelector));

    container.addEventListener("pointerdown", (e) => {
      if (press || drag || !enabled()) return;
      if (e.pointerType === "mouse" && e.button !== 0) return;
      if (e.target.closest("[data-no-drag]")) return;
      const item = e.target.closest(itemSelector);
      if (!item || !container.contains(item)) return;
      press = {
        item,
        pointerId: e.pointerId,
        x: e.clientX,
        y: e.clientY,
        timer: setTimeout(pickUp, holdMs),
      };
      item.classList.add("reorder-pressing");
    });

    container.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp, true);
    document.addEventListener("pointercancel", onCancel, true);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drag) cancelDrag(); });

    // A finger that has been held long enough must not scroll the page any more.
    document.addEventListener("touchmove", (e) => { if (drag) e.preventDefault(); }, { passive: false });
    // No browser context menu / native link drag while pressing or dragging.
    container.addEventListener("contextmenu", (e) => { if (press || drag) e.preventDefault(); });
    container.addEventListener("dragstart", (e) => e.preventDefault());
    // The click that ends a drag must not open the item underneath.
    container.addEventListener("click", (e) => {
      if (Date.now() < suppressClickUntil) { e.preventDefault(); e.stopPropagation(); }
    }, true);

    function clearPress() {
      if (!press) return;
      clearTimeout(press.timer);
      press.item.classList.remove("reorder-pressing");
      press = null;
    }

    function pickUp() {
      if (!press) return;
      const item = press.item;
      const rect = item.getBoundingClientRect();
      const ghost = item.cloneNode(true);
      ghost.classList.remove("reorder-pressing");
      ghost.classList.add("reorder-ghost");
      ghost.removeAttribute("id");
      ghost.style.width = rect.width + "px";
      ghost.style.height = rect.height + "px";
      ghost.style.left = rect.left + "px";
      ghost.style.top = rect.top + "px";
      document.body.appendChild(ghost);

      drag = {
        item,
        ghost,
        pointerId: press.pointerId,
        from: items().indexOf(item),
        origNext: item.nextElementSibling,
        offX: press.x - rect.left,
        offY: press.y - rect.top,
        x: press.x,
        y: press.y,
        raf: 0,
      };
      clearPress();
      item.classList.add("reorder-origin");
      container.classList.add("reordering");
      document.body.classList.add("is-reordering");
      try { container.setPointerCapture(drag.pointerId); } catch (err) { /* not capturable: document listeners still work */ }
      try { if (navigator.vibrate) navigator.vibrate(18); } catch (err) { /* no haptics */ }
      tick();
    }

    function onMove(e) {
      if (press && !drag) {
        if (e.pointerId !== press.pointerId) return;
        if (Math.hypot(e.clientX - press.x, e.clientY - press.y) > MOVE_TOLERANCE) clearPress();
        return;
      }
      if (!drag || e.pointerId !== drag.pointerId) return;
      drag.x = e.clientX;
      drag.y = e.clientY;
      placeGhost();
      reposition();
    }

    function placeGhost() {
      drag.ghost.style.left = drag.x - drag.offX + "px";
      drag.ghost.style.top = drag.y - drag.offY + "px";
    }

    // Move the dragged item's place in the DOM to where the pointer is; the others slide aside (FLIP animation).
    function reposition() {
      const under = document.elementFromPoint(drag.x, drag.y);
      const target = under && under.closest(itemSelector);
      if (!target || target === drag.item || !container.contains(target) || target.classList.contains("reorder-ghost")) return;
      const first = new Map(items().map((el) => [el, el.getBoundingClientRect()]));
      const after = drag.item.compareDocumentPosition(target) & Node.DOCUMENT_POSITION_FOLLOWING;
      if (after) target.after(drag.item); else target.before(drag.item);
      first.forEach((a, el) => {
        if (el === drag.item) return;
        const b = el.getBoundingClientRect();
        const dx = a.left - b.left;
        const dy = a.top - b.top;
        if (!dx && !dy) return;
        el.style.transition = "none";
        el.style.transform = `translate(${dx}px, ${dy}px)`;
        void el.offsetWidth;
        el.style.transition = "transform 170ms ease";
        el.style.transform = "";
      });
    }

    // Scroll the page while the pointer sits near the top or bottom edge.
    function tick() {
      if (!drag) return;
      const edge = 90;
      let dy = 0;
      if (drag.y < edge) dy = -Math.ceil((edge - drag.y) / 6);
      else if (drag.y > window.innerHeight - edge) dy = Math.ceil((drag.y - (window.innerHeight - edge)) / 6);
      if (dy) {
        window.scrollBy(0, dy);
        reposition();
      }
      drag.raf = requestAnimationFrame(tick);
    }

    function finish() {
      const d = drag;
      drag = null;
      cancelAnimationFrame(d.raf);
      try { container.releasePointerCapture(d.pointerId); } catch (err) { /* already released */ }
      container.classList.remove("reordering");
      document.body.classList.remove("is-reordering");
      d.item.classList.remove("reorder-origin");
      suppressClickUntil = Date.now() + 450;
      // The copy settles into the slot, then goes away.
      const r = d.item.getBoundingClientRect();
      d.ghost.style.transition = "left 140ms ease, top 140ms ease, transform 140ms ease, opacity 140ms ease";
      d.ghost.style.left = r.left + "px";
      d.ghost.style.top = r.top + "px";
      d.ghost.style.transform = "none";
      setTimeout(() => d.ghost.remove(), 150);
      return d;
    }

    function onUp(e) {
      if (press && e.pointerId === press.pointerId) clearPress();
      if (!drag || e.pointerId !== drag.pointerId) return;
      const d = finish();
      const to = items().indexOf(d.item);
      if (to !== d.from) onDrop({ item: d.item, from: d.from, to });
    }

    function onCancel(e) {
      if (press && e.pointerId === press.pointerId) clearPress();
      if (drag && e.pointerId === drag.pointerId) cancelDrag();
    }

    function cancelDrag() {
      const d = finish();
      container.insertBefore(d.item, d.origNext);   // back where it was
    }
  };
})();
