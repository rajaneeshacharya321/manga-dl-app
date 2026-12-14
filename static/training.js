/*
 * Settings page's "Train site ranking" card. Paste (or load from a .txt
 * file) a newline-separated keyword list, POST it to /api/training/start,
 * then poll /api/training/status every POLL_MS until it's done. The ranking
 * logic lives server-side (training.py / site_health.py).
 */

const POLL_MS = 1000;

const keywordsInput = document.getElementById("training-keywords-input");
const fileInput = document.getElementById("training-file-input");
const loadFileBtn = document.getElementById("training-load-file-btn");
const startBtn = document.getElementById("training-start-btn");
const stopBtn = document.getElementById("training-stop-btn");
const progressWrap = document.getElementById("training-progress-wrap");
const progressFill = document.getElementById("training-progress-fill");
const progressPct = document.getElementById("training-progress-pct");
const progressDetail = document.getElementById("training-progress-detail");
const statusEl = document.getElementById("training-status");
const promotedListEl = document.getElementById("training-promoted-list");

let pollTimer = null;

loadFileBtn.addEventListener("click", () => fileInput.click());

fileInput.addEventListener("change", async () => {
  const file = fileInput.files[0];
  if (!file) return;
  try {
    const text = await file.text();
    keywordsInput.value = text;
    statusEl.textContent = `Loaded ${countKeywords(text)} keyword(s) from ${file.name}.`;
  } catch (err) {
    statusEl.textContent = `Couldn't read that file: ${err.message || err}`;
  } finally {
    fileInput.value = "";
  }
});

startBtn.addEventListener("click", startTraining);
stopBtn.addEventListener("click", stopTraining);

function countKeywords(text) {
  return text.split("\n").map((s) => s.trim()).filter(Boolean).length;
}

async function startTraining() {
  const keywords = keywordsInput.value
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);

  if (keywords.length === 0) {
    statusEl.textContent = "Paste at least one keyword first (one per line).";
    return;
  }

  startBtn.disabled = true;
  statusEl.textContent = `Starting training on ${keywords.length} keyword(s)...`;

  try {
    const res = await fetch("/api/training/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keywords }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);
    promotedListEl.innerHTML = "";
    enterRunningState();
    renderState(data);
    schedulePoll();
  } catch (err) {
    statusEl.textContent = `Couldn't start training: ${err.message || err}`;
    startBtn.disabled = false;
  }
}

async function stopTraining() {
  stopBtn.disabled = true;
  try {
    await fetch("/api/training/stop", { method: "POST" });
    statusEl.textContent = "Stopping after the current site finishes...";
  } catch (err) {
    statusEl.textContent = `Couldn't send stop request: ${err.message || err}`;
  } finally {
    stopBtn.disabled = false;
  }
}

function enterRunningState() {
  startBtn.hidden = true;
  stopBtn.hidden = false;
  progressWrap.hidden = false;
}

function exitRunningState() {
  startBtn.hidden = false;
  startBtn.disabled = false;
  stopBtn.hidden = true;
}

function schedulePoll() {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(pollStatus, POLL_MS);
}

async function pollStatus() {
  try {
    const res = await fetch("/api/training/status");
    const data = await res.json();
    renderState(data);
    if (data.running) {
      schedulePoll();
    } else {
      exitRunningState();
    }
  } catch (err) {
    statusEl.textContent = `Lost contact with the server: ${err.message || err} -- still trying...`;
    schedulePoll();
  }
}

function formatDuration(seconds) {
  seconds = Math.max(0, Math.round(seconds));
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

function renderState(data) {
  const totalSteps = (data.total_keywords || 0) * (data.total_sites || 0);
  const doneSteps = (data.keyword_index || 0) * (data.total_sites || 0) + (data.site_index || 0);
  // One decimal place, not a whole number: on a big run a rounded percent can
  // sit at "0%" for many minutes even though progress is happening.
  const pctNum = totalSteps > 0 ? Math.min(100, (doneSteps / totalSteps) * 100) : 0;
  const pct = pctNum.toFixed(pctNum < 10 ? 2 : 1);

  progressFill.style.width = `${pct}%`;
  progressPct.textContent = `${pct}%`;

  const elapsedSeconds = data.started_at ? Date.now() / 1000 - data.started_at : 0;
  const skipped = data.skipped_already_ok || 0;

  if (data.running) {
    const rate = doneSteps > 0 && elapsedSeconds > 0 ? doneSteps / elapsedSeconds : null;
    const etaSeconds = rate ? (totalSteps - doneSteps) / rate : null;

    progressDetail.textContent =
      `${doneSteps.toLocaleString()}/${totalSteps.toLocaleString()} trials -- ` +
      `keyword ${Math.min((data.keyword_index || 0) + 1, data.total_keywords)}/${data.total_keywords} ` +
      `("${data.current_keyword ?? ""}") -- site ${Math.min((data.site_index || 0) + 1, data.total_sites)}/${data.total_sites}` +
      (data.current_site_id ? ` (${data.current_site_id})` : "") +
      ` -- ${skipped.toLocaleString()} skipped (already ok)`;

    statusEl.textContent =
      `Running for ${formatDuration(elapsedSeconds)}` +
      (etaSeconds != null ? ` -- roughly ${formatDuration(etaSeconds)} left` : " -- estimating time left...");
  } else if (data.error) {
    progressDetail.textContent = "";
    statusEl.textContent = `Training stopped early due to an error: ${data.error}`;
  } else if (data.finished_at) {
    progressDetail.textContent = "";
    const tally = data.tally || {};
    const took = data.started_at ? formatDuration(data.finished_at - data.started_at) : "";
    const summary = `ok: ${tally.ok || 0}, empty: ${tally.empty || 0}, broken: ${tally.broken || 0}, skipped (already ok): ${skipped}`;
    statusEl.textContent = data.stopped_early
      ? `Stopped early after ${took}. Results so far -- ${summary}.`
      : `Done in ${took}. Results -- ${summary}.`;
  }

  renderPromotedList(data.promoted || []);
}

function renderPromotedList(promoted) {
  promotedListEl.innerHTML = "";
  if (promoted.length === 0) return;

  // Only each site's latest promotion this run, most recent first.
  const latestBySite = new Map();
  for (const p of promoted) latestBySite.set(p.site_id, p);

  const items = Array.from(latestBySite.values()).reverse();
  for (const p of items) {
    const li = document.createElement("li");
    li.className = "training-promoted-item";
    li.textContent = `${p.site_id}: ${p.from} \u2192 ${p.to} (via "${p.keyword}")`;
    promotedListEl.appendChild(li);
  }
}

// If a run is already in progress (e.g. the page was reloaded mid-run),
// resume polling instead of showing a blank "Start training" state.
(async function resumeIfRunning() {
  try {
    const res = await fetch("/api/training/status");
    const data = await res.json();
    if (data.running) {
      enterRunningState();
      renderState(data);
      schedulePoll();
    }
  } catch {
    // Server not reachable yet; the rest of the page already surfaces that.
  }
})();
