// Downloads = the live download queue (tiles with expandable chapter lists) plus manga already downloaded from a site.
(() => {
  const $ = (id) => document.getElementById(id);
  const esc = (t) => String(t || "").replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  const get = async (u) => (await fetch(u)).json();
  const post = (u) => fetch(u, { method: "POST" }).catch(() => {});
  const CHEV = '<svg class="q-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M6 15l6-6 6 6"/></svg>';
  const open = new Set();
  let lastSig = "";

  function stateIcon(s) {
    if (s === "done") return "&#10003;";
    if (s === "failed") return "&#10007;";
    if (s === "downloading") return "&#8230;";
    return "";
  }

  function tile(j) {
    const pct = j.total ? Math.round((j.done / j.total) * 1000) / 10 : 0;
    const sub = j.state === "paused" ? "Paused" : j.state === "cancelled" ? "Cancelled"
      : j.state === "done" ? (j.failed ? `Finished, ${j.failed} failed` : "Finished")
      : "Downloading\u2026";
    const cur = j.chapters.find((c) => c.status === "downloading");
    const line2 = cur ? esc(cur.title) : `${j.done} of ${j.total} chapters`;
    const cover = j.slug ? "/api/cover-by-slug?slug=" + encodeURIComponent(j.slug) : "";
    const live = j.state === "running" || j.state === "paused";
    return `<div class="q-card${open.has(j.id) ? " open" : ""}" data-id="${j.id}">
      <div class="q-head">
        ${cover ? `<img src="${cover}" alt="" onerror="this.outerHTML='<div class=q-ph></div>'">` : '<div class="q-ph"></div>'}
        <div class="q-mid"><div class="q-title">${esc(j.manga_title)}</div>
          <div class="q-sub">${sub}</div><div class="q-sub">${line2}</div></div>
        <div class="q-pct">${pct.toFixed(1)}%</div>${CHEV}
      </div>
      <div class="q-bar"><i style="width:${pct}%"></i></div>
      <ul class="q-list">${j.chapters.map((c) => `<li class="${c.status}">
        <span class="q-num">${c.position}</span><span class="q-name">${esc(c.title)}</span>
        <span class="q-st">${stateIcon(c.status)}</span></li>`).join("")}</ul>
      ${live ? `<div class="q-actions">
        <button class="q-btn" data-act="${j.state === "paused" ? "resume" : "pause"}">${j.state === "paused" ? "Resume" : "Pause"}</button>
        <button class="q-btn" data-act="cancel">Cancel</button></div>` : ""}
    </div>`;
  }

  async function active() {
    try {
      const jobs = (await get("/api/queue")).jobs || [];
      const sig = JSON.stringify(jobs) + [...open].join(",");
      if (sig === lastSig) return;
      lastSig = sig;
      const live = jobs.filter((j) => j.state === "running" || j.state === "paused").reverse();
      const fin = jobs.filter((j) => j.state !== "running" && j.state !== "paused").reverse();
      $("active").innerHTML =
        (live.length ? `<div class="dl-section">In progress</div>` + live.map(tile).join("") : "") +
        (fin.length ? `<div class="dl-section">Completed</div>` + fin.map(tile).join("") : "");
      return jobs;
    } catch (e) {}
  }

  $("active").addEventListener("click", async (ev) => {
    const card = ev.target.closest(".q-card");
    if (!card) return;
    const id = card.dataset.id;
    const btn = ev.target.closest("[data-act]");
    if (btn) { await post(`/api/queue/${id}/${btn.dataset.act}`); lastSig = ""; return active(); }
    // Anywhere on the card toggles it (not just the header row), except the chapter list and the buttons.
    if (!ev.target.closest(".q-list, .q-actions")) {
      open.has(id) ? open.delete(id) : open.add(id);
      card.classList.toggle("open");
      lastSig = JSON.stringify([]) + "x"; // force a refresh on the next poll
    }
  });

  $("dl-back").onclick = () => (window.__appBack ? window.__appBack() : history.length > 1 ? history.back() : (location.href = "/explore"));
  $("dl-pause-all").onclick = async () => { await post("/api/queue/all/pause"); lastSig = ""; active(); };
  $("dl-resume-all").onclick = async () => { await post("/api/queue/all/resume"); $("dl-menu").hidden = true; lastSig = ""; active(); };
  $("dl-cancel-all").onclick = async () => { await post("/api/queue/all/cancel"); $("dl-menu").hidden = true; lastSig = ""; active(); };
  $("dl-clear").onclick = async () => { await post("/api/queue/all/clear"); $("dl-menu").hidden = true; lastSig = ""; active(); };
  $("dl-more").onclick = (e) => { e.stopPropagation(); $("dl-menu").hidden = !$("dl-menu").hidden; };
  document.addEventListener("click", () => { $("dl-menu").hidden = true; });

  const PIN_SCOPE = "downloads-queue";
  let pinsAttached = false;

  async function done() {
    let queued = new Set();
    try { queued = new Set(((await get("/api/queue")).jobs || []).map((j) => j.slug).filter(Boolean)); } catch (e) {}
    let entries = ((await get("/api/downloads")).entries || []).filter((e) => e.manga_url && !queued.has(e.slug));
    // Hold + drag: pinned titles first, in the order you set (pins.js, reorder.js).
    if (window.PinList) {
      await PinList.load(PIN_SCOPE);
      entries = PinList.sort(PIN_SCOPE, entries, (e) => e.slug);
      if (!pinsAttached) {
        pinsAttached = true;
        PinList.attach({ scope: PIN_SCOPE, container: $("done"), itemSelector: ".pin-item", keyOf: (el) => el.dataset.key, onChange: done });
      }
    }
    $("done").innerHTML = "";
    $("q-status").textContent = entries.length ? "" : "Nothing downloaded from a site yet.";
    for (const e of entries) {
      const card = document.createElement("div");
      card.className = "q-card pin-item";
      card.dataset.key = e.slug;
      const cover = "/api/cover-by-slug?slug=" + encodeURIComponent(e.slug);
      card.innerHTML = `<div class="q-head"><img src="${cover}" alt=""><div class="q-mid"><div class="q-title">${esc(e.title || e.slug)}</div>
        <div class="q-sub">Downloaded</div><div class="q-sub">${e.downloaded_count} chapters</div></div>${CHEV}</div><ul class="q-list"></ul>`;
      const pinBadge = window.PinList ? PinList.badge(PIN_SCOPE, e.slug, done) : null;
      if (pinBadge) card.appendChild(pinBadge);
      card.addEventListener("click", async (ev) => {
        if (ev.target.closest(".q-list, .list-pin")) return;
        card.classList.toggle("open");
        if (!card.classList.contains("open") || card.dataset.loaded) return;
        card.dataset.loaded = "1";
        const m = await get("/api/local-manga?slug=" + encodeURIComponent(e.slug));
        card.querySelector(".q-list").innerHTML = (m.chapters || []).map((c, i) =>
          `<li class="done"><span class="q-num">${i + 1}</span><span class="q-name">${esc(c.title || c.filename)}</span><span class="q-st">&#10003;</span></li>`).join("");
      });
      $("done").append(card);
    }
  }
  active(); done();
  setInterval(active, 2000);
})();
