/* ---------- launcher health (Settings) ---------- */
async function loadLauncherHealth(quiet) {
  const button = $("health-check"), mine = state.healthGen = (state.healthGen || 0) + 1;
  if (!quiet) { button.disabled = true; }
  try {
    const res = await api("/api/launcher-health", { modDir: modDir() });
    if (mine !== state.healthGen) return;  // a newer check was started meanwhile
    state.health = res;
    const list = $("health-list"), words = { ok: "OK", warn: "Needs a look", info: "Note" };
    list.replaceChildren(...res.items.map((i) => el("li", {},
      el("span", { class: "dot", role: "img", "aria-label": words[i.status] || i.status, title: words[i.status] || i.status,
        "data-s": i.status === "ok" ? "ok" : i.status === "warn" ? "fix" : "all" }),
      el("div", {}, el("b", { text: i.label + ": " }), i.detail))));
    $("health-copy").hidden = false;
    $("launcher-notice").hidden = !res.updateProblem;
    $("launcher-notice-live").textContent = res.updateProblem ? "The Paradox launcher couldn't update itself the last time it tried." : "";
    $("launcher-notice").title = res.updateProblem
      ? "The Paradox launcher couldn't update itself the last time it tried. It's usually a changed file in the launcher's own folder, such as a custom steam_api64.dll. Click for details." : "";
    if (!quiet) log("Launcher setup checked.");
  } catch (err) {
    if (!quiet) await errorSheet(err);
  } finally { if (!quiet) button.disabled = false; }
}
async function copyHealth() {
  if (!state.health) return;
  const text = state.health.text;
  try { await navigator.clipboard.writeText(text); toast("Copied. You can paste it into a message.", "ok"); }
  catch (err) {
    await sheet({ title: "Copy these details", icon: "info", tone: "all", body: el("textarea", { class: "input copybox", readonly: "readonly", rows: "10", text }),
      buttons: [{ text: "Close", kind: "primary", value: true }] });
  }
}

