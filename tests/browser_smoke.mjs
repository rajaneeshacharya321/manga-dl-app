#!/usr/bin/env node
/*
 * Browser smoke test for the "Titles" selector (static/titles.js) on the Search
 * page (/search) and the per-source page (/source?site=<id>).
 *
 *   node tests/browser_smoke.mjs            (CHROME_PATH=<browser exe> to pick the browser)
 *
 * It starts a fake of the server's API on a random local port -- the response
 * shapes of server.py (/api/sites, /api/search/<id>, /api/source/<id>/home|search,
 * /api/thumbnail); no real site is contacted -- that also serves static/. Then it
 * launches headless Chrome (or Edge) with a throw-away profile, drives it over the
 * DevTools protocol and checks what the person would see: the selector, the note
 * under the search bar, the status line of each row, a search re-running when the
 * mode changes, results cached per mode, late answers of an old search being
 * dropped, and the narrow-screen layout.
 *
 * Needs only Node 22+ (global fetch / WebSocket) and an installed Chrome or Edge;
 * nothing is installed. Exit code 0 = everything passed.
 */
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const STATIC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'static');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const show = (value) => JSON.stringify(value).replace(/[^\x20-\x7e]/g, (c) => `\\u${c.charCodeAt(0).toString(16).padStart(4, '0')}`);
const DOT = ' \u00b7 ';

// ======================================================================= the fake API

const SLOW_DIRECT = 1400; // query "slowmode": gamma (or the scoped site) answers this late when searched as typed...
const SLOW_LOOKUP = 2200; // ...and every site answers this late when other titles are looked up first
const PIXEL = 'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7';

const SITES = [
  { id: 'alpha', name: 'Alpha Scans', auto: true, count: 12 }, // more than one batch of cards
  { id: 'beta', name: 'Beta Reader', auto: true, count: 3 },
  { id: 'gamma', name: 'Gamma Comics', auto: true, count: 0 }, // no matches: its row collapses
  { id: 'delta', name: 'Delta Manga', auto: true, error: 'boom' }, // fails: its row collapses
  { id: 'epsilon', name: 'Epsilon Toon', auto: true, count: 2 }, // 5th auto site: the one-at-a-time phase
  { id: 'zeta', name: 'Zeta Hub', auto: false, count: 1 }, // only behind "Search 1 more site"
];

const calls = []; // every /api request the page made: { path, q, at }
const unmodelled = new Set();

function policyOf(params) {
  const asked = params.get('titles');
  const mode = ['direct', 'alt', 'custom'].includes(asked) ? asked : 'direct';
  let n = parseInt(params.get('n'), 10);
  if (Number.isNaN(n)) n = 5;
  return { mode, n: Math.max(2, Math.min(12, n)) };
}

function titlesFor(q, mode, n) {
  if (mode === 'alt') return [q, `${q} (english)`, `${q} (romaji)`];
  if (mode === 'custom') return Array.from({ length: n }, (_, i) => (i === 0 ? q : `${q} alt ${i + 1}`));
  return [q];
}

function delayFor(siteId, q, mode, scoped) {
  if (q !== 'slowmode') return 15;
  if (mode !== 'direct') return SLOW_LOOKUP;
  return scoped || siteId === 'gamma' ? SLOW_DIRECT : 15;
}

function resultsFor(site, q, count = site.count || 0) {
  return Array.from({ length: count }, (_, i) => ({
    title: `${site.name}: ${q} ${i + 1}`,
    url: `https://${site.id}.example/${i + 1}`,
    thumbnail: i % 3 === 0 ? null : PIXEL,
  }));
}

async function handleApi(url, res) {
  const json = (body, status = 200) => {
    res.writeHead(status, { 'content-type': 'application/json' });
    res.end(JSON.stringify(body));
  };
  const p = url.pathname;
  const q = (url.searchParams.get('q') || '').trim();
  const { mode, n } = policyOf(url.searchParams);
  let m;

  if (p === '/api/sites') {
    return json(SITES.map((s) => ({ id: s.id, name: s.name, color: '#4a4460', domain: `${s.id}.example`, auto: s.auto, pinned: false })));
  }
  if ((m = p.match(/^\/api\/search\/([^/]+)$/)) || (m = p.match(/^\/api\/source\/([^/]+)\/search$/))) {
    const site = SITES.find((s) => s.id === m[1]);
    if (!site) return json({ error: 'unknown site' }, 404);
    if (!q) return json({ error: 'missing q param' }, 400);
    await sleep(delayFor(site.id, q, mode, p.startsWith('/api/source/')));
    if (site.error) return json({ site_id: site.id, results: [], error: site.error });
    return json({ site_id: site.id, results: resultsFor(site, q), titles: q === 'notitles' ? [] : titlesFor(q, mode, n) });
  }
  if ((m = p.match(/^\/api\/source\/([^/]+)\/home$/))) {
    const site = SITES.find((s) => s.id === m[1]);
    if (!site) return json({ error: 'unknown site' }, 404);
    const page = parseInt(url.searchParams.get('page') || '1', 10);
    return json({ supported: true, results: page === 1 ? resultsFor(site, 'latest', 6) : [] });
  }
  if (p === '/api/thumbnail') return json({ thumbnail: null });
  unmodelled.add(p);
  return json({});
}

const PAGES = { '/search': 'index.html', '/source': 'source.html' };
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.json': 'application/json',
};

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1');
  try {
    if (url.pathname.startsWith('/api/')) {
      calls.push({ path: url.pathname, q: Object.fromEntries(url.searchParams), at: Date.now() });
      return await handleApi(url, res);
    }
    const rel = PAGES[url.pathname] || decodeURIComponent(url.pathname.slice(1));
    const file = path.resolve(STATIC, rel);
    if (!file.startsWith(STATIC + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
      res.writeHead(rel.startsWith('favicon') ? 204 : 404);
      return res.end();
    }
    res.writeHead(200, { 'content-type': MIME[path.extname(file)] || 'application/octet-stream', 'cache-control': 'no-store' });
    fs.createReadStream(file).pipe(res);
  } catch (err) {
    res.writeHead(500);
    res.end(String(err));
  }
});
await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const BASE = `http://127.0.0.1:${server.address().port}`;

// ======================================================================= the browser

const CHROME = [
  process.env.CHROME_PATH,
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
].find((p) => p && fs.existsSync(p));
if (!CHROME) {
  console.error('No Chrome or Edge found - set CHROME_PATH to the browser executable.');
  process.exit(2);
}

const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'manga-dl-smoke-'));
const chrome = spawn(
  CHROME,
  [
    '--headless=new', '--remote-debugging-port=0', '--remote-allow-origins=*', `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-background-networking',
    '--disable-gpu', 'about:blank',
  ],
  { stdio: 'ignore' },
);

async function shutdown() {
  try {
    if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(chrome.pid), '/T', '/F'], { stdio: 'ignore' });
    else chrome.kill();
  } catch { /* already gone */ }
  server.close();
  await sleep(700);
  for (let i = 0; i < 6; i++) {
    try { fs.rmSync(profile, { recursive: true, force: true }); return; } catch { await sleep(500); }
  }
}

const watchdog = setTimeout(async () => {
  console.error('\nWatchdog: the smoke test ran for over 3 minutes - stopping.');
  await shutdown();
  process.exit(1);
}, 180000);

async function devtoolsPort() {
  const file = path.join(profile, 'DevToolsActivePort');
  for (let i = 0; i < 200; i++) {
    if (fs.existsSync(file)) {
      const port = parseInt(fs.readFileSync(file, 'utf8').split(/\r?\n/)[0], 10);
      if (port) return port;
    }
    await sleep(100);
  }
  throw new Error('Chrome never opened its DevTools port');
}

// --- a minimal DevTools-protocol client
let ws;
let nextId = 0;
const waiting = new Map();
const listeners = new Map();

function dispatch(event) {
  const msg = JSON.parse(event.data);
  if (msg.id) {
    const w = waiting.get(msg.id);
    if (!w) return;
    waiting.delete(msg.id);
    if (msg.error) w.reject(new Error(`${w.method}: ${msg.error.message}`));
    else w.resolve(msg.result);
  } else if (msg.method) {
    for (const fn of listeners.get(msg.method) || []) fn(msg.params);
  }
}

const cdp = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++nextId;
  const timer = setTimeout(() => { waiting.delete(id); reject(new Error(`${method}: no answer`)); }, 20000);
  waiting.set(id, {
    method,
    resolve: (v) => { clearTimeout(timer); resolve(v); },
    reject: (e) => { clearTimeout(timer); reject(e); },
  });
  ws.send(JSON.stringify({ id, method, params }));
});

function on(method, fn) {
  listeners.set(method, [...(listeners.get(method) || []), fn]);
}

function once(method, ms = 15000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`${method}: not seen within ${ms} ms`)), ms);
    const fn = (params) => {
      clearTimeout(timer);
      listeners.set(method, (listeners.get(method) || []).filter((f) => f !== fn));
      resolve(params);
    };
    on(method, fn);
  });
}

async function ev(expression) {
  const r = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text);
  return r.result.value;
}

async function waitFor(expression, what, ms = 12000) {
  const start = Date.now();
  let last = '';
  for (;;) {
    try { if (await ev(expression)) return; } catch (err) { last = err.message.split('\n')[0]; }
    if (Date.now() - start > ms) throw new Error(`timed out waiting for ${what}${last ? ` (last error: ${last})` : ''}`);
    await sleep(40);
  }
}

async function goto(pathAndQuery) {
  const loaded = once('Page.loadEventFired');
  const r = await cdp('Page.navigate', { url: BASE + pathAndQuery });
  if (r.errorText) throw new Error(`could not open ${pathAndQuery}: ${r.errorText}`);
  await loaded;
}

const viewport = (width, height, mobile = false) =>
  cdp('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: mobile ? 2 : 1, mobile });

// ======================================================================= test helpers

let passed = 0;
let failed = 0;
const pageErrors = [];

function check(name, ok, detail = '') {
  if (ok) {
    passed++;
    console.log(`  ok    ${name}`);
  } else {
    failed++;
    console.log(`  FAIL  ${name}${detail ? `\n          ${detail}` : ''}`);
  }
}

async function scenario(title, fn) {
  console.log(`\n${title}`);
  try {
    await fn();
    return true;
  } catch (err) {
    failed++;
    console.log(`  FAIL  ${err.message}`);
    return false;
  }
}

const mark = () => calls.length;
const searchCalls = (since) => calls.slice(since).filter((c) => c.path.startsWith('/api/search/'));
const scopedCalls = (since) => calls.slice(since).filter((c) => /^\/api\/source\/[^/]+\/search$/.test(c.path));

// A page with the Titles mode remembered as `mode` (null: nothing remembered) and an empty session cache.
async function fresh(pathAndQuery, mode = 'direct', count = 5) {
  await goto('/search'); // any page of ours: localStorage is per origin
  await ev(`localStorage.clear(); sessionStorage.clear();${mode ? ` localStorage.setItem('manga_dl:title-mode', JSON.stringify({ mode: ${show(mode)}, count: ${count} }));` : ''}`);
  await goto(pathAndQuery);
}

const noteOf = () => ev(`(() => {
  const n = document.getElementById('title-mode-note');
  return { hidden: n.hidden, text: n.textContent.trim(), warn: n.classList.contains('title-mode-note--warn') };
})()`);

const rowsOf = () => ev(`[...document.querySelectorAll('#rows .site-row')].map((r) => ({
  site: r.dataset.siteId,
  status: r.querySelector('.site-status').textContent,
  tip: r.querySelector('.site-status').title,
  cards: r.querySelectorAll('.card').length,
}))`);

const footerOf = () => ev(`({
  note: (document.querySelector('.search-footer-note') || {}).textContent || '',
  button: (document.querySelector('.search-footer button') || {}).textContent || '',
})`);

const searchDone = (gen) => waitFor(
  `searchGen > ${gen} && autoPhaseDone === true && !document.querySelector('#rows .skeleton-track')`,
  'the search to finish',
  20000,
);

async function submitSearch(q) {
  const gen = await ev('searchGen');
  await ev(`(() => { document.getElementById('search-input').value = ${show(q)}; document.getElementById('search-form').requestSubmit(); })()`);
  return gen;
}

async function search(q) {
  await searchDone(await submitSearch(q));
}

async function pickMode(mode) {
  const gen = await ev('searchGen');
  await ev(`(() => {
    const s = document.getElementById('title-mode-select');
    s.value = ${show(mode)};
    s.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  return gen;
}

async function pickCount(count) {
  const gen = await ev('searchGen');
  await ev(`(() => {
    const c = document.getElementById('title-mode-count');
    c.value = ${show(String(count))};
    c.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  return gen;
}

const scopedSearch = (q) => ev(`(() => {
  document.getElementById('source-search-input').value = ${show(q)};
  document.getElementById('source-search-form').requestSubmit();
})()`);

const geometry = () => ev(`(() => {
  const r = (sel) => { const e = document.querySelector(sel); if (!e) return null; const b = e.getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom }; };
  return {
    vw: window.innerWidth,
    scrollW: document.documentElement.scrollWidth,
    input: r('#search-input, #source-search-input'),
    mode: r('#title-mode'),
    select: r('#title-mode-select'),
    note: r('#title-mode-note'),
  };
})()`);

// ======================================================================= the scenarios

async function run() {
  const port = await devtoolsPort();
  const version = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  let target;
  for (let i = 0; i < 60 && !target; i++) {
    target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === 'page');
    if (!target) await sleep(100);
  }
  if (!target) throw new Error('Chrome has no page to drive');
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('DevTools WebSocket error')), { once: true });
  });
  ws.addEventListener('message', dispatch);

  on('Runtime.exceptionThrown', (p) => pageErrors.push(`exception: ${(p.exceptionDetails.exception && p.exceptionDetails.exception.description) || p.exceptionDetails.text}`));
  on('Runtime.consoleAPICalled', (p) => {
    if (p.type === 'error') pageErrors.push(`console.error: ${p.args.map((a) => (a.value !== undefined ? a.value : a.description)).join(' ')}`);
  });
  on('Log.entryAdded', (p) => {
    const url = p.entry.url || '';
    if (p.entry.level === 'error' && (!url || url.startsWith(BASE))) pageErrors.push(`log: ${p.entry.text} ${url}`);
  });
  await cdp('Page.enable');
  await cdp('Runtime.enable');
  await cdp('Log.enable');

  console.log(`Browser: ${version.Browser}   Fake server: ${BASE}`);
  await viewport(1280, 900);

  // ---------------------------------------------------------------- Search page
  const booted = await scenario('Search page: "As typed" (the default)', async () => {
    await fresh('/search', null);
    check('TitleMode is loaded and the selector is mounted', await ev(`typeof TitleMode === 'object' && !!document.getElementById('title-mode-select')`));
    check('it starts on "As typed"', (await ev(`document.getElementById('title-mode-select').value`)) === 'direct');
    check('the count box is hidden', await ev(`document.getElementById('title-mode-count').hidden`));

    const m = mark();
    await search('one piece');
    const sent = searchCalls(m);
    check('every automatic site is asked once, as typed', sent.length === 5 && sent.every((c) => c.q.titles === 'direct' && c.q.q === 'one piece'), show(sent.map((c) => [c.path, c.q])));
    check('no n and no old alt_titles flag is sent', sent.every((c) => !('n' in c.q) && !('alt_titles' in c.q)));
    check('the query is in the address bar', (await ev('location.search')) === '?q=one%20piece');
    const note = await noteOf();
    check('the note stays hidden', note.hidden && note.text === '', show(note));

    const rows = await rowsOf();
    const by = Object.fromEntries(rows.map((r) => [r.site, r]));
    check('rows show a plain result count', rows.map((r) => r.status).join('|') === '12 results|3 results|2 results', show(rows));
    check('rows with no matches or an error collapsed', rows.length === 3 && !by.gamma && !by.delta);
    // Cards come in batches of 9 and the next batch is revealed while the end of the row is near the edge of the
    // screen, so a wide window can already show all 12.
    check('the long row renders its cards in batches (at least the first 9)', by.alpha && by.alpha.cards >= 9 && by.alpha.cards <= 12, show(by.alpha));
    const footer = await footerOf();
    check('the footer counts the 2 collapsed sites and offers 1 more', footer.note === "2 sites had no matches or couldn't be reached." && footer.button === 'Search 1 more site', show(footer));
    const g = await geometry();
    check('desktop: the selector is visible and nothing sticks out sideways', g.mode && g.mode.right - g.mode.left > 50 && g.scrollW <= g.vw, show(g));
  });
  if (!booted) {
    console.log('\nThe first scenario did not run through - skipping the rest.');
    return;
  }

  await scenario('Search page: "+ Alt titles"', async () => {
    let m = mark();
    const gen = await pickMode('alt');
    await searchDone(gen);
    const sent = searchCalls(m);
    check('the search re-runs under "alt"', sent.length === 5 && sent.every((c) => c.q.titles === 'alt' && !('n' in c.q)), show(sent.map((c) => c.q)));
    const note = await noteOf();
    check('the note lists the 3 titles that were searched', !note.hidden && !note.warn && note.text === `Searched under 3 titles: one piece${DOT}one piece (english)${DOT}one piece (romaji)`, show(note));
    const rows = await rowsOf();
    check('each row says it searched 3 titles and lists them in the tooltip', rows.length === 3 && rows.every((r) => r.status.endsWith(`${DOT}3 titles`) && r.tip.startsWith('Searched as: one piece | ')), show(rows));
    check('the choice is remembered', JSON.parse(await ev(`localStorage.getItem('manga_dl:title-mode')`)).mode === 'alt');
    const g = await geometry();
    check('desktop: nothing sticks out sideways with the note showing', g.scrollW <= g.vw, show(g));

    m = mark();
    await ev(`document.querySelector('.search-footer button').click()`);
    await waitFor(`/result/.test((document.querySelector('#rows .site-row[data-site-id="zeta"] .site-status') || {}).textContent || '')`, 'the extra site to load');
    const more = searchCalls(m);
    check('"Search 1 more site" uses the same mode', more.length === 1 && more[0].path === '/api/search/zeta' && more[0].q.titles === 'alt', show(more));
    const zeta = (await rowsOf()).find((r) => r.site === 'zeta');
    check('and that row shows its titles too', zeta && zeta.status === `1 result${DOT}3 titles`, show(zeta));
  });

  await scenario('Search page: "Custom"', async () => {
    let m = mark();
    let gen = await pickMode('custom');
    await searchDone(gen);
    check('the count box appears with the default 5', (await ev(`(() => { const c = document.getElementById('title-mode-count'); return !c.hidden && c.value; })()`)) === '5');
    let sent = searchCalls(m);
    check('titles=custom&n=5 is sent', sent.length === 5 && sent.every((c) => c.q.titles === 'custom' && c.q.n === '5'), show(sent.map((c) => c.q)));
    check('the note lists 5 titles', (await noteOf()).text.startsWith('Searched under 5 titles: one piece'));

    m = mark();
    gen = await pickCount(4);
    await searchDone(gen);
    sent = searchCalls(m);
    check('another count re-runs the search with n=4', sent.length === 5 && sent.every((c) => c.q.n === '4'), show(sent.map((c) => c.q)));
    check('the note says 4 titles', (await noteOf()).text.startsWith('Searched under 4 titles: '));

    m = mark();
    gen = await pickCount(99);
    await searchDone(gen);
    check('a count above the maximum is clamped to 12', (await ev(`document.getElementById('title-mode-count').value`)) === '12' && searchCalls(m).every((c) => c.q.n === '12'));
  });

  await scenario('Search page: results are cached per mode', async () => {
    let m = mark();
    let gen = await pickMode('direct');
    await searchDone(gen);
    let sent = searchCalls(m);
    check('back to "As typed" comes from the cache (only the failed site is retried)', sent.length === 1 && sent[0].path === '/api/search/delta', show(sent.map((c) => c.path)));
    check('same rows as before', (await rowsOf()).map((r) => r.status).join('|') === '12 results|3 results|2 results', show(await rowsOf()));
    check('and no note', (await noteOf()).hidden);

    m = mark();
    gen = await pickMode('alt');
    await searchDone(gen);
    sent = searchCalls(m);
    check('"+ Alt titles" comes from the cache too', sent.length === 1 && sent[0].path === '/api/search/delta', show(sent.map((c) => c.path)));
    const note = await noteOf();
    check('and the note is rebuilt from the cached titles', note.text === `Searched under 3 titles: one piece${DOT}one piece (english)${DOT}one piece (romaji)`, show(note));

    const keys = await ev(`Object.keys(sessionStorage).filter((k) => k.startsWith('manga_dl:search-cache:'))`);
    check('every mode has its own cache entry', ['direct', 'alt', 'custom5', 'custom4', 'custom12'].every((k) => keys.includes(`manga_dl:search-cache:${k}:one piece`)), show(keys));
  });

  await scenario('Search page: a mode change drops the old search\'s late answers', async () => {
    await fresh('/search', 'direct');
    await submitSearch('slowmode'); // as typed: gamma answers after SLOW_DIRECT ms
    await sleep(300);
    const gen = await pickMode('alt'); // now every site answers after SLOW_LOOKUP ms
    await sleep(SLOW_DIRECT - 300 + 450); // the old gamma answer has arrived by now, the new ones have not
    const note = await noteOf();
    check('the note still says it is looking up (not the old search\'s "no other titles" warning)', !note.hidden && !note.warn && /looking up/i.test(note.text), show(note));
    const rows = await rowsOf();
    check('the new search\'s rows are still loading', rows.length === 4 && rows.every((r) => r.status === 'loading...'), show(rows));
    const footer = await footerOf();
    check('the footer is untouched', footer.note === '', show(footer));
    await searchDone(gen);
    const done = await rowsOf();
    check('one row per site in the end', done.map((r) => r.site).join(',') === 'alpha,beta,epsilon', show(done));
    check('the note lists the 3 titles', (await noteOf()).text === `Searched under 3 titles: slowmode${DOT}slowmode (english)${DOT}slowmode (romaji)`, show(await noteOf()));
    check('the footer counts 2 collapsed sites', (await footerOf()).note === "2 sites had no matches or couldn't be reached.", show(await footerOf()));
  });

  await scenario('Search page: switching mode and back mid-search', async () => {
    await fresh('/search', 'direct');
    const t0 = Date.now();
    await submitSearch('slowmode');
    await sleep(250);
    await pickMode('alt');
    await sleep(250);
    const gen = await pickMode('direct');
    // the first search's gamma answer lands at ~1430 ms, the restarted search's own one at ~1950 ms
    await sleep(Math.max(0, t0 + 1700 - Date.now()));
    const footer = await footerOf();
    check('the first search\'s late answer did not reach the footer', footer.note === "1 site had no matches or couldn't be reached.", show(footer));
    await searchDone(gen);
    const rows = await rowsOf();
    check('one row per site in the end', rows.map((r) => r.site).join(',') === 'alpha,beta,epsilon', show(rows));
    check('the footer counts the 2 collapsed sites', (await footerOf()).note === "2 sites had no matches or couldn't be reached.", show(await footerOf()));
    check('"As typed" is selected and no note shows', (await ev(`document.getElementById('title-mode-select').value`)) === 'direct' && (await noteOf()).hidden);
  });

  await scenario('Search page: no site reports its titles', async () => {
    await fresh('/search', 'alt');
    await search('notitles');
    check('the "looking up" note is gone once every site has answered', (await noteOf()).hidden, show(await noteOf()));
    check('and the rows carry no title count', (await rowsOf()).map((r) => r.status).join('|') === '12 results|3 results|2 results', show(await rowsOf()));
  });

  await scenario('Search page: a handed-over query uses the remembered mode', async () => {
    const m = mark();
    await fresh('/search?q=berserk', 'alt');
    await searchDone(0);
    const sent = searchCalls(m);
    check('the handed-over search runs under "alt"', sent.length === 5 && sent.every((c) => c.q.titles === 'alt' && c.q.q === 'berserk'), show(sent.map((c) => c.q)));
    check('the selector shows "+ Alt titles" and the box holds the query', (await ev(`document.getElementById('title-mode-select').value + '|' + document.getElementById('search-input').value`)) === 'alt|berserk');
    check('the note lists the titles', (await noteOf()).text.startsWith('Searched under 3 titles: berserk'), show(await noteOf()));
  });

  // ---------------------------------------------------------------- Source page
  await scenario('Source page: home feed, scoped search and mode changes', async () => {
    let m = mark();
    await fresh('/source?site=alpha', 'alt');
    await waitFor(`document.querySelectorAll('#source-grid .tile-card').length === 6`, 'the home feed');
    check('the home feed shows no note', (await noteOf()).hidden);
    check('and starts no search', scopedCalls(m).length === 0);

    await pickMode('direct');
    await sleep(400);
    check('picking a mode on the home feed does not search', scopedCalls(m).length === 0);

    m = mark();
    await scopedSearch('one piece');
    await waitFor(`document.querySelectorAll('#source-grid .tile-card').length === 12 && /12 titles/.test(document.getElementById('source-status').textContent)`, 'the scoped search');
    let sent = scopedCalls(m);
    check('the scoped search is sent as typed', sent.length === 1 && sent[0].path === '/api/source/alpha/search' && sent[0].q.titles === 'direct' && sent[0].q.q === 'one piece', show(sent));
    check('no note in "As typed"', (await noteOf()).hidden);

    m = mark();
    await pickMode('alt');
    await waitFor(`/Searched under 3 titles/.test(document.getElementById('title-mode-note').textContent)`, 'the note');
    sent = scopedCalls(m);
    check('another mode re-runs the scoped search', sent.length === 1 && sent[0].q.titles === 'alt' && sent[0].q.q === 'one piece', show(sent));
    check('the note lists the titles', (await noteOf()).text === `Searched under 3 titles: one piece${DOT}one piece (english)${DOT}one piece (romaji)`, show(await noteOf()));

    m = mark();
    await pickMode('custom');
    await waitFor(`/Searched under 5 titles/.test(document.getElementById('title-mode-note').textContent)`, 'the custom note');
    sent = scopedCalls(m);
    check('"Custom" sends n', sent.length === 1 && sent[0].q.titles === 'custom' && sent[0].q.n === '5', show(sent));
  });

  await scenario('Source page: a mode change drops the old search\'s late answer', async () => {
    await fresh('/source?site=alpha', 'direct');
    await waitFor(`document.querySelectorAll('#source-grid .tile-card').length === 6`, 'the home feed');
    await scopedSearch('slowmode'); // as typed: answers after SLOW_DIRECT ms
    await sleep(300);
    await pickMode('alt'); // answers after SLOW_LOOKUP ms
    await sleep(SLOW_DIRECT - 300 + 450);
    const tiles = await ev(`document.querySelectorAll('#source-grid .tile-card').length`);
    check('the old answer drew nothing', tiles === 0, `tiles: ${tiles}`);
    const note = await noteOf();
    check('the note says it is looking up', !note.hidden && !note.warn && /looking up/i.test(note.text), show(note));
    await waitFor(`document.querySelectorAll('#source-grid .tile-card').length === 12`, 'the new answer', 8000);
    check('the new answer\'s note lists the titles', (await noteOf()).text === `Searched under 3 titles: slowmode${DOT}slowmode (english)${DOT}slowmode (romaji)`, show(await noteOf()));
  });

  // ---------------------------------------------------------------- Narrow screen
  await scenario('Narrow screen (390 px wide)', async () => {
    await viewport(390, 844, true);
    for (const [name, url, ready] of [
      ['Search page', '/search?q=one%20piece', `/Searched under/.test(document.getElementById('title-mode-note').textContent)`],
      ['Source page', '/source?site=alpha&q=one%20piece', `/Searched under/.test(document.getElementById('title-mode-note').textContent)`],
    ]) {
      await fresh(url, 'alt');
      await waitFor(ready, `${name}'s note`);
      const g = await geometry();
      check(`${name}: nothing sticks out sideways`, g.scrollW <= g.vw, show(g));
      check(`${name}: the selector sits below the search box`, g.mode && g.input && g.mode.top >= g.input.bottom - 1, show(g));
      check(`${name}: selector and note fit the screen`, g.select.right <= g.vw && g.select.left >= 0 && g.note.right <= g.vw && g.note.left >= 0, show(g));
    }
    await cdp('Emulation.clearDeviceMetricsOverride');
  });

  check('no script errors or console errors on any page', pageErrors.length === 0, pageErrors.join('\n          '));
  if (unmodelled.size) console.log(`\nNote: the pages also asked for ${[...unmodelled].join(', ')} (not modelled by the fake API).`);
}

let exitCode = 1;
try {
  await run();
  console.log(`\n${passed} checks passed, ${failed} failed`);
  exitCode = failed === 0 && passed > 0 ? 0 : 1;
} catch (err) {
  console.error(`\nThe smoke test could not run: ${err.stack || err}`);
} finally {
  clearTimeout(watchdog);
  await shutdown();
}
process.exit(exitCode);
