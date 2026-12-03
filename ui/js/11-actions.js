/* ---------- actions ---------- */
async function check() {
  if (state.busy || state.browsing || state.closed) return;
  const gen = state.gen;
  state.barLater = false;  // a new check brings the bar back
  state.busy = true; state.checking = true; renderSummary();
  setLoading($("check"), true, "Checking…");
  if (state.check) $("mods").replaceChildren(el("li", { class: "group" },
    el("ul", { class: "group-list" }, Array.from({ length: 6 }, () => el("li", { class: "skeleton" })))));
  $("empty").hidden = true;
  try {
    const result = await api("/api/check", { workshopDirs: workshopDirs(), modDir: modDir(), gameDir: gameDir() });
    if (gen !== state.gen) return;  // folders changed while checking: this answer is out of date
    state.check = result; state.selected = ""; state.details = null; loadDetails(); loadUpdates(); loadPlayset(); loadLauncherHealth(true);
    if (result.launcher !== undefined) showLauncher(result.launcher, true);
    const c = result.counts;
    log(`Checked ${result.mods.length} mods: ` + Object.keys(c).sort((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b))
      .map((k) => `${STATUS_TEXT[k] || k}: ${c[k]}`).join(", "));
    if (!result.modDirExists) toast("Your HOI4 mod folder doesn't exist yet. It can be created when you update the launcher files.", "fix");
  } catch (err) {
    if (gen !== state.gen) return;
    state.check = null;
    await errorSheet(err);
  } finally {
    if (gen === state.gen) {  // a check started after the folders changed isn't this one's to end
      state.busy = false; state.checking = false;
      setLoading($("check"), false, state.check ? "Check again" : "Check mods");
      render();
      if (allWell() && state.hasChecked) toast("All good: every downloaded mod has an up-to-date launcher file.", "ok");  // (not on the first check after opening)
      if (state.check) state.hasChecked = true;
    }
  }
}

async function apply(prune) {
  if (state.busy || state.closed || !state.check) return;
  const c = state.check.counts;
  const orphans = state.check.mods.filter((m) => m.status === "orphan");
  if (prune) {
    const ok = await sheet({
      title: `Remove ${orphans.length} orphaned file${orphans.length === 1 ? "" : "s"}?`, icon: "trash", tone: "orphan",
      body: [el("p", { text: "These mods' folders no longer exist, usually because you unsubscribed. Their ugc files will be moved to a backup folder, so you can undo this." }),
        el("ul", {}, orphans.map((m) => el("li", { text: m.name }))),
        ((c.missing || 0) + (c.outdated || 0)) ? el("p", { text: "Missing and out-of-date launcher files will be updated at the same time." }) : null],
      buttons: [{ text: "Cancel", value: false }, { text: "Remove", kind: "primary", value: true }] });
    if (!ok) return;
  }
  const body = { checkId: state.check.checkId, workshopDirs: workshopDirs(), modDir: modDir(), gameDir: gameDir(), prune };
  state.busy = true; renderSummary();
  const button = prune ? $("prune") : $("fix");
  if (!prune) setLoading(button, true, "Working…");
  try {
    let result;
    try {
      result = await api("/api/apply", body);
    } catch (err) {
      if (err.code !== "needModDir") throw err;
      const create = await sheet({ title: "Create your mod folder?", icon: "folder", tone: "fix",
        body: [el("p", { text: err.message }), el("p", { text: "Usually that means the HOI4 launcher has never been started on this PC, or the folder above is wrong." })],
        buttons: [{ text: "Cancel", value: false }, { text: "Create it", kind: "primary", value: true }] });
      if (!create) return;
      result = await api("/api/apply", { ...body, createModDir: true });
    }
    state.check = result; state.selected = ""; state.details = null; loadDetails(); loadUpdates(); loadPlayset(); loadLauncherHealth(true);
    log(result.log);
    state.busy = false;
    setLoading($("fix"), false);
    render();  // show the new state behind the result sheet
    loadHistory();
    await showOutcome(result);
  } catch (err) {
    if (err.code === "stale") { state.check = null; toast(err.message, "fix"); }
    else await errorSheet(err);
  } finally {
    state.busy = false;
    setLoading($("fix"), false);
    render();
  }
}

function showOutcome(result) {
  const lines = (result.log || "").split("\n");
  const n = (word) => lines.filter((l) => l.trim().startsWith(word + " ")).length;
  const created = n("create"), updated = n("update"), removed = n("remove");
  const failed = result.failures || 0;
  const skipped = result.skipped || [];
  const backupLine = lines.findIndex((l) => l.startsWith("Previous versions"));
  const backupDir = backupLine >= 0 ? (lines[backupLine + 1] || "").trim() : "";
  const chips = el("div", { class: "stats" },
    created ? el("span", { "data-s": "ok", text: `${created} created` }) : null,
    updated ? el("span", { "data-s": "ok", text: `${updated} updated` }) : null,
    removed ? el("span", { "data-s": "orphan", text: `${removed} removed` }) : null,
    failed ? el("span", { "data-s": "error", text: `${failed} failed` }) : null,
    skipped.length ? el("span", { "data-s": "fix", text: `${skipped.length} skipped` }) : null);
  const body = [chips];
  if (failed) body.push(el("p", { text: "Some files could not be changed. The Activity log in the History tab has the details." }));
  if (skipped.length) body.push(el("p", { text: "These changed after you pressed Check mods, so they were left untouched. Review them and update again if needed: " + skipped.join(", ") }));
  if (backupDir) body.push(el("p", {}, "Previous versions were saved in ", el("code", { text: backupDir })));
  if (!failed && !skipped.length) body.push(el("p", { text: "Open the Paradox launcher to see your mods." }));
  const good = !failed && !skipped.length;
  return sheet({ title: good ? "All done" : "Done, with a few exceptions", icon: good ? "check" : "warn", tone: good ? "ok" : "fix",
    body, buttons: [{ text: "Open mod folder", value: "open" }, { text: "Close", kind: "primary", value: false }] })
    .then((v) => { if (v === "open") openFolder(); });
}

async function browse(kind) {
  if ((state.busy && !state.checking) || state.browsing || state.closed) return;
  const input = { workshop: $("workshop"), moddir: $("moddir"), game: $("gamedir") }[kind];
  state.browsing = true; renderSummary();
  const hint = setTimeout(() => toast("A folder window is open. If you can't see it, look behind this window or on the taskbar."), 1500);
  try {
    const current = input.value.split("|")[0].trim() || (kind === "game" && state.check && state.check.game ? state.check.game.folder : "");
    const res = await api("/api/browse", { kind, current });
    if (res.path) { input.value = res.path; invalidate(); showPathEnds(); }
  } catch (err) { await errorSheet(err); }
  finally { clearTimeout(hint); state.browsing = false; renderSummary(); }
}
