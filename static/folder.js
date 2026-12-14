// Kotatsu-style "Downloads folder" picker.
(() => {
  const $ = (id) => document.getElementById(id);
  async function choose(action, path) {
    const res = await fetch("/api/settings/locations", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, path, prefer: true }) });
    const out = await res.json();
    if (out.error) $("folder-error").textContent = out.error;
    else location.reload();
  }
  $("folder-btn").addEventListener("click", async () => {
    const data = await (await fetch("/api/settings")).json();
    $("folder-options").replaceChildren(...(data.locations || []).map((l) => {
      const row = document.createElement("label");
      row.style.cssText = "display:flex;gap:14px;padding:10px 0;word-break:break-all";
      const radio = Object.assign(document.createElement("input"), { type: "radio", name: "folder", checked: l.preferred });
      radio.addEventListener("change", () => choose("prefer", l.path));
      const text = document.createElement("span"), name = document.createElement("strong"), path = document.createElement("small");
      name.textContent = l.path.split(/[\\/]/).filter(Boolean).pop() || l.path;
      path.textContent = l.path;
      text.append(name, document.createElement("br"), path);
      row.append(radio, text);
      return row;
    }));
    $("folder-dialog").showModal();
  });
  $("folder-custom").addEventListener("change", () => { $("folder-custom-row").hidden = false; $("folder-path").focus(); });
  $("folder-use").addEventListener("click", () => choose("add", $("folder-path").value.trim()));
  $("folder-cancel").addEventListener("click", () => $("folder-dialog").close());
})();
