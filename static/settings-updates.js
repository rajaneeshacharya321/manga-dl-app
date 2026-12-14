(() => {
  const $ = (id) => document.getElementById(id);
  let st = null, timer = null;

  async function api(path, body) {
    const res = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok && !data.error) data.error = "Server returned " + res.status;
    return { ok: res.ok, status: res.status, data };
  }

  function ago(t) {
    if (!t) return "Never checked";
    const m = Math.round((Date.now() / 1000 - t) / 60);
    if (m < 1) return "Checked just now";
    if (m < 60) return "Checked " + m + " min ago";
    const h = Math.round(m / 60);
    return h < 48 ? "Checked " + h + " h ago" : "Checked " + Math.round(h / 24) + " days ago";
  }

  function render(s) {
    st = s;
    const latest = s.latest;
    $("u-version").textContent = "Version " + s.running + (s.running === s.bundled ? "" : " (app ships " + s.bundled + ")");
    let line = "Up to date";
    if (s.busy === "install") line = "Downloading the update...";
    else if (s.busy === "apk") line = "Downloading the app...";
    else if (s.restart_needed) line = s.staged ? "Version " + s.staged + " is ready. Restart to use it." : "Rollback ready. Restart to apply it.";
    else if (latest && latest.web_available) line = "Version " + latest.version + " is available";
    else if (latest && latest.apk_available) line = "A new app version is available";
    else if (!latest) line = "Not checked yet";
    $("u-status").textContent = line;

    $("u-bar").hidden = !s.busy;
    $("u-bar-i").style.width = Math.round((s.progress || 0) * 100) + "%";
    $("u-error").hidden = !s.error;
    $("u-error").textContent = s.error || "";
    const notes = latest && (latest.web_available || latest.apk_available) ? latest.notes : "";
    $("u-notes").hidden = !notes;
    $("u-notes").textContent = notes || "";

    $("u-lastcheck").textContent = ago(s.last_check);
    $("u-check").disabled = !!s.busy;
    const canInstall = !!(latest && latest.web_available) && !s.busy && !s.restart_needed && s.ask_before_install;
    $("u-install").hidden = !canInstall;
    if (latest) $("u-install-sum").textContent = "Version " + latest.version;
    $("u-restart").hidden = !s.restart_needed || !!s.busy;
    $("u-apk").hidden = !(s.android && latest && latest.apk_available) && !s.apk_ready;
    $("u-apk-sum").textContent = s.apk_ready ? "Downloaded. Tap to install." : "Android will ask you to confirm the install";
    $("u-ask-sw").classList.toggle("on", s.ask_before_install);
    $("u-ask").setAttribute("aria-checked", String(s.ask_before_install));
    $("u-rollback").hidden = !s.can_rollback || s.restart_needed;
    $("u-repo-sum").textContent = s.repo || "Not set";
    $("u-token-sum").textContent = s.has_token ? "Token saved" : "Only needed if the repository is private";

    clearTimeout(timer);
    if (s.busy) timer = setTimeout(refresh, 700);
  }

  async function refresh() {
    try { render((await api("/api/update/status")).data); } catch (e) { /* server restarting */ timer = setTimeout(refresh, 1500); }
  }

  async function act(path, body) {
    const r = await api(path, body || {});
    if (r.data && r.data.error && r.status !== 409) KT.toast(r.data.error);
    if (r.data && r.data.running) render(r.data); else refresh();
    return r;
  }

  async function ask(title, value, hint) {
    const v = await KT.promptPath(title);   // typed-text dialog from kt-common
    return v;
  }

  $("u-check").onclick = async () => { KT.toast("Checking..."); await act("/api/update/check"); };
  $("u-install").onclick = () => act("/api/update/install");
  $("u-ask").onclick = () => act("/api/update/settings", { ask_before_install: !st.ask_before_install });
  $("u-rollback").onclick = async () => {
    if (!confirm("Go back to the previous version? It takes effect after a restart.")) return;
    await act("/api/update/rollback");
  };
  $("u-repo").onclick = async () => {
    const v = await ask("GitHub repository (owner/name)");
    if (v) act("/api/update/settings", { repo: v });
  };
  $("u-token").onclick = async () => {
    const v = await ask("GitHub access token (leave empty to remove)");
    act("/api/update/settings", { token: v || "" });
  };
  $("u-restart").onclick = async () => {
    if (window.MangaDLNative && window.MangaDLNative.restartApp) { window.MangaDLNative.restartApp(); return; }
    let r = await api("/api/update/restart", {});
    if (r.status === 409 && confirm(r.data.message || "Downloads are running. Restart anyway?")) r = await api("/api/update/restart", { force: true });
    if (r.data && r.data.native && window.MangaDLNative && window.MangaDLNative.restartApp) { window.MangaDLNative.restartApp(); return; }
    if (r.data && r.data.ok) {
      KT.toast("Restarting...");
      setTimeout(function wait() {
        fetch("/api/update/status").then((x) => x.ok ? location.reload() : setTimeout(wait, 1000)).catch(() => setTimeout(wait, 1000));
      }, 2500);
    }
  };
  $("u-apk").onclick = async () => {
    if (st && st.apk_ready && window.MangaDLNative && window.MangaDLNative.installApk) {
      const p = (await api("/api/update/apk/path")).data.path;
      if (p) window.MangaDLNative.installApk(p);
      return;
    }
    act("/api/update/apk/download");
  };

  refresh();
})();
