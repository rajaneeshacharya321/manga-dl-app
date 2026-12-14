/*
 * The /manga-local page -- the counterpart to /manga for a folder this
 * app never downloaded itself (a Kotatsu import, or anything else copied
 * in by hand). Everything here comes from `slug` alone: no site, no
 * manga_url, no network call ever made. See /api/local-manga and
 * /api/local-read-chapter.
 */

const params = new URLSearchParams(location.search);
const slug = params.get("slug") || "";
const mangaTitle = params.get("title") || "(untitled)";
let localChapters = [];   // oldest -> newest, as /api/local-manga returned them; the reader gets a copy

const titleEl = document.getElementById("manga-title");
const infoChaptersEl = document.getElementById("manga-info-chapters");
const infoReadRow = document.getElementById("manga-info-read-row");
const infoReadEl = document.getElementById("manga-info-read");
const coverEl = document.getElementById("manga-cover");
const coverTitleEl = document.getElementById("manga-cover-title");
const statusEl = document.getElementById("chapters-status");
const listEl = document.getElementById("chapter-list");
const rowTemplate = document.getElementById("chapter-row-template").firstElementChild;
const openFolderBtn = document.getElementById("open-folder-btn");
const openKotatsuBtn = document.getElementById("open-kotatsu-btn");

// See the matching comment in manga.js -- same real-app-launch, same
// reason window.openKotatsuApp (defined in site.js, loaded after this
// file) is resolved lazily inside the click handler rather than here.
if (/Android/i.test(navigator.userAgent || "")) {
  openKotatsuBtn.hidden = false;
  openKotatsuBtn.addEventListener("click", () => window.openKotatsuApp && window.openKotatsuApp());
}

titleEl.textContent = mangaTitle;
document.title = `${mangaTitle} - manga_dl`;
coverTitleEl.textContent = mangaTitle;

if (!slug) {
  statusEl.textContent = "Missing folder reference -- go back to Downloads and pick a title.";
} else {
  setCoverFromCache();
  openFolderBtn.addEventListener("click", openFolder);
  loadLocalManga();
}

function setCoverFromCache() {
  const img = document.createElement("img");
  img.alt = "";
  img.loading = "lazy";
  img.src = `/api/cover-by-slug?slug=${encodeURIComponent(slug)}`;
  img.onerror = () => img.remove();
  coverEl.textContent = "";
  coverEl.appendChild(img);
}

async function openFolder() {
  const original = openFolderBtn.textContent;
  openFolderBtn.title = "Opening...";
  try {
    const res = await fetch(`/api/open-folder?slug=${encodeURIComponent(slug)}`);
    const data = await res.json();
    openFolderBtn.title = data.error ? "Couldn't open it" : "Show file location";
  } catch (err) {
    openFolderBtn.title = "Couldn't open it";
  }
}

document.getElementById("back-btn").addEventListener("click", () => {
  if (document.referrer && new URL(document.referrer).origin === location.origin) {
    history.back();
  } else {
    location.href = "/downloads";
  }
});

async function loadLocalManga() {
  let data;
  try {
    const res = await fetch(`/api/local-manga?slug=${encodeURIComponent(slug)}`);
    data = await res.json();
  } catch (err) {
    statusEl.textContent = `Couldn't reach the server: ${err}`;
    return;
  }

  if (data.error) {
    statusEl.textContent = `Couldn't load this manga: ${data.error}`;
    return;
  }

  if (data.manga_title) {
    titleEl.textContent = data.manga_title;
    coverTitleEl.textContent = data.manga_title;
    document.title = `${data.manga_title} - manga_dl`;
  }

  const chapters = data.chapters || [];
  localChapters = chapters;
  if (chapters.length === 0) {
    statusEl.textContent = "No .cbz chapters found in this folder.";
    infoChaptersEl.textContent = "0";
    return;
  }

  infoChaptersEl.textContent = `${chapters.length}`;
  if (data.read_count) {
    infoReadRow.hidden = false;
    infoReadEl.textContent = `${data.read_count} of ${chapters.length}`;
  }

  statusEl.textContent = `${chapters.length} chapter${chapters.length === 1 ? "" : "s"}` +
    (params.get("offline") ? " \u00b7 source unavailable, showing downloaded chapters" : "");

  const ordered = chapters.slice().reverse(); // newest first, same as /manga
  listEl.innerHTML = "";
  for (const ch of ordered) {
    listEl.appendChild(buildChapterRow(ch));
  }
}

function buildChapterRow(chapter) {
  const row = rowTemplate.cloneNode(true);
  row.hidden = false;
  row.id = `chapter-row-${chapter.position}`;
  row.querySelector(".chapter-row-num").textContent = `#${chapter.position}`;
  row.querySelector(".chapter-row-title").textContent = chapter.title;

  const readBtn = row.querySelector(".chapter-read-btn");
  const readStateBtn = row.querySelector(".chapter-readstate-btn");
  const readBadge = row.querySelector(".chapter-row-badge--read");
  if (chapter.read) {
    readBadge.hidden = false;
    readStateBtn.textContent = "Mark unread";
  }

  readBtn.addEventListener("click", () => openChapter(chapter, readBtn, readBadge, readStateBtn));
  readStateBtn.addEventListener("click", () => toggleRead(chapter, readStateBtn, readBadge));
  // theme.css hides the Read button, so tapping the row has to open the reader (same as manga.js).
  row.addEventListener("click", (e) => { if (!e.target.closest("button, a")) readBtn.click(); });

  return row;
}

// "Read" -- opens the built-in reader on this chapter's .cbz. The reader marks the chapter read itself when its last
// page is reached (never un-marks), so nothing is marked here.
function openChapter(chapter) {
  try {
    localStorage.setItem(
      "manga_dl:reader:ctx:slug:" + slug,
      JSON.stringify({
        chapters: localChapters.map((c) => ({
          position: c.position, title: c.title, filename: c.filename, read: !!c.read,
        })),
      })
    );
  } catch (e) { /* storage blocked: the reader fetches the list itself */ }
  const p = new URLSearchParams({
    slug: slug, title: titleEl.textContent || mangaTitle, file: chapter.filename,
  });
  location.href = "/reader?" + p;
}
// "Mark read" / "Mark unread" -- status only, never opens anything.
async function toggleRead(chapter, btn, badge) {
  btn.disabled = true;
  try {
    const res = await fetch("/api/local-toggle-read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ slug: slug, filename: chapter.filename }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `server returned ${res.status}`);
    chapter.read = data.read;
    badge.hidden = !data.read;
    btn.textContent = data.read ? "Mark unread" : "Mark read";
    if (typeof data.read_count === "number") {
      infoReadRow.hidden = false;
      const total = listEl.querySelectorAll(".chapter-row").length;
      infoReadEl.textContent = `${data.read_count} of ${total}`;
    }
  } catch (err) {
    btn.title = `Couldn't update read status: ${err.message || err}`;
  } finally {
    btn.disabled = false;
  }
}
