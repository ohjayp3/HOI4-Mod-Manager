/* ---------- start ---------- */
async function start() {
  for (const b of document.querySelectorAll("[data-browse]")) b.addEventListener("click", () => browse(b.dataset.browse));
  $("check").addEventListener("click", check);
  $("check-settings").addEventListener("click", () => { showTab(state.lastList); check(); });
  $("launcher-notice").addEventListener("click", () => { showTab("settings"); $("health-check").scrollIntoView({ block: "center" }); $("health-check").focus(); });
  window.addEventListener("resize", () => fitTitleSelect($("playset-select")));
  document.addEventListener("keydown", (e) => {  // "/" jumps to the search box (like many apps)
    const typing = e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
    if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey && onListTab() && state.check && !$("scrim").classList.contains("show")) {
      e.preventDefault(); $("search").focus();
    }
  });
  $("mods").addEventListener("keydown", (e) => {  // arrow keys, Home and End move between the mods (and the open details follow)
    const button = e.target.closest ? e.target.closest("li.mod > button") : null;
    if (!button || !["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key) || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
    const rows = [...$("mods").querySelectorAll("li.mod > button")];
    const at = rows.indexOf(button);
    const to = Math.max(0, Math.min(rows.length - 1, e.key === "ArrowDown" ? at + 1 : e.key === "ArrowUp" ? at - 1 : e.key === "Home" ? 0 : rows.length - 1));
    e.preventDefault();
    if (to === at) return;
    const key = rows[to].parentNode.dataset.key;
    if (state.selected) {  // a panel is open: it shows the mod you move to (only the marked row and the panel change: quick even for long lists)
      state.selected = key;
      for (const li of document.querySelectorAll("li.mod")) {
        const on = li.dataset.key === key;
        li.classList.toggle("sel", on);
        li.querySelector(":scope > button").setAttribute("aria-expanded", String(on));
      }
      renderPanel();
    }
    rows[to].focus();
  });
  document.addEventListener("keydown", (e) => {  // Esc closes the details panel (but a dialog's own Esc comes first)
    const typing = e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName);
    if (e.key === "Escape" && onListTab() && state.selected && !typing && !$("scrim").classList.contains("show")) closePanel(true);
  });
  document.body.dataset.tab = state.tab; document.body.dataset.list = "1";
  if (window.ResizeObserver) new ResizeObserver(() => document.documentElement.style.setProperty("--bar-h", $("summary").offsetHeight + "px")).observe($("summary"));
  $("later").addEventListener("click", () => { state.barLater = true; renderSummary(); $("bar-restore").focus(); });
  $("bar-restore").addEventListener("click", () => { state.barLater = false; renderSummary(); $("later").focus(); });
  $("show-problems").addEventListener("click", () => { state.filter = "attention"; renderList(); });
  $("outside-note").addEventListener("click", () => { showTab("mods"); state.filter = "attention"; renderList(); });
  $("health-check").addEventListener("click", () => loadLauncherHealth(false));
  $("health-copy").addEventListener("click", copyHealth);
  $("go-settings").addEventListener("click", () => { showTab("settings"); $("workshop").focus(); });
  $("sort").addEventListener("change", (e) => { state.sort = e.target.value; state.sorts[state.tab] = state.sort; renderList(); });
  $("sort").value = state.sort;
  $("playset-select").addEventListener("change", (e) => { state.view = e.target.value; state.viewIsAuto = false; state.filter = "all"; renderList(); });
  const tabs = [...document.querySelectorAll(".tab")];
  for (const t of tabs) {
    t.addEventListener("click", () => showTab(t.dataset.tab));
    t.addEventListener("keydown", (e) => {  // arrow keys, Home and End move between tabs
      const i = tabs.indexOf(t);
      const to = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i - 1 + tabs.length) % tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      showTab(tabs[to].dataset.tab); tabs[to].focus();
    });
  }
  $("fix").addEventListener("click", () => apply(false));
  $("prune").addEventListener("click", () => apply(true));
  $("open").addEventListener("click", openFolder);
  for (const id of ["workshop", "moddir", "gamedir"]) {
    $(id).addEventListener("input", invalidate);
    $(id).addEventListener("keydown", (e) => { if (e.key === "Enter") { showTab(state.lastList); check(); } });
    $(id).addEventListener("blur", showPathEnds);
  }
  $("keepgog").addEventListener("change", (e) => setKeepGog(e.target.checked));
  $("mod-updates").addEventListener("change", (e) => setOnline("modUpdates", e.target.checked));
  $("app-updates").addEventListener("change", (e) => setOnline("appUpdates", e.target.checked));
  $("search").addEventListener("input", (e) => { state.query = e.target.value; renderList(); });
  render();
  try {
    const s = await api("/api/state");
    $("workshop").value = s.workshopDirs.join(" | ");
    $("moddir").value = s.modDir;
    $("gamedir").value = s.gameDir || "";
    showLauncher(s.launcher, true);
    showOnline(s.online);
    checkAppUpdate();
    if (s.remembered) {
      log("Using the folders you chose last time.");
      $("folders-lead").textContent = "Remembered from last time. Change them if they look wrong.";
    }
    showPathEnds();
    if (s.unreachable.length) {
      const box = $("unreachable");
      box.replaceChildren(svg("warn"), el("div", {}, el("b", { text: "A Steam library can't be reached right now: " }),
        s.unreachable.join(", "), ". Its drive may be disconnected. Mods there are left alone."));
      box.querySelector("svg").style.cssText = "width:18px;height:18px;flex:none;margin-top:2px;color:var(--fix)";
      box.hidden = false;
    }
    if (s.workshopDirs.length) { log(`Found workshop folder: ${s.workshopDirs.join(" | ")}`); $("check").focus(); }
    else { state.noWorkshop = true; log("Could not find the workshop folder automatically."); render(); }
    stayConnected();
    // Checking only reads files, so it starts by itself when the folders are known. Updating still waits for you.
    if (s.workshopDirs.length && s.modDir) check();
    return;
  } catch (err) { await errorSheet(err); }
  stayConnected();
}

/* One request stays open while this window is open. The app stops a few
   seconds after the window closes. Unlike timers, an open connection is not
   slowed down when the window is minimised or hidden. */
async function stayConnected() {
  for (;;) {
    try {
      const res = await fetch("/api/presence", { method: "POST", headers: { "Content-Type": "application/json", "X-HOI4-Checker": "1" }, body: "{}" });
      if (!res.ok) throw new Error(String(res.status));
      const data = await res.json();
      if (data.bye) throw new Error("stopped");
    } catch (e) {
      showClosed();
      return;
    }
  }
}
function showClosed() {
  if (state.closed) return;
  state.closed = true;
  renderSummary();
  sheet({ title: "The app has stopped", icon: "info", tone: "other",
    body: el("p", { text: "This window is no longer connected. Close it and start the HOI4 Mod Manager again." }),
    buttons: [{ text: "Close window", kind: "primary", value: true }] }).then(() => window.close());
}
start();
