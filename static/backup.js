// Backup / restore card on the Settings page. Reader settings and progress live in this browser's localStorage.
(() => {
  const $ = (id) => document.getElementById(id);
  const PREFIX = "manga_dl:reader:";
  const say = (t) => { $("backup-status").textContent = t; };

  $("backup-btn").addEventListener("click", async () => {
    try {
      const res = await fetch("/api/backup");
      if (!res.ok) throw new Error(`server returned ${res.status}`);
      const data = await res.json();
      data.reader = {};
      for (let i = 0; i < localStorage.length; i++) {
        const k = localStorage.key(i);
        if (k.startsWith(PREFIX)) data.reader[k] = localStorage.getItem(k);
      }
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: "application/json" }));
      a.download = `manga_dl_backup_${new Date().toISOString().slice(0, 10)}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      say(`Backup made: ${data.history.length} Home titles, ${data.favorites.length} favorites.`);
    } catch (e) {
      say(`Backup failed: ${e.message}`);
    }
  });

  $("restore-btn").addEventListener("click", () => $("restore-file").click());
  $("restore-file").addEventListener("change", async (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    try {
      const data = JSON.parse(await file.text());
      const res = await fetch("/api/restore", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data),
      });
      const out = await res.json();
      if (!res.ok) throw new Error(out.error || `server returned ${res.status}`);
      for (const [k, v] of Object.entries(data.reader || {})) {
        if (k.startsWith(PREFIX) && localStorage.getItem(k) === null) localStorage.setItem(k, v);
      }
      say(`Restored: ${out.added.history} Home titles and ${out.added.favorites} favorites added.`);
    } catch (e) {
      say(`Restore failed: ${e.message}`);
    }
    ev.target.value = "";
  });
})();

