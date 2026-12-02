/* ---------- history & undo ---------- */
const DID = { create: "created", update: "updated", remove: "removed", changed: "previous version saved" };
const UNDO_EFFECT = {
  create: "will be removed (it's moved to a backup, not deleted)",
  update: "will get its previous version back",
  changed: "will get its saved previous version back",
  remove: "will be put back",
};
function runIso(id) {
  const m = /^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})/.exec(id || "");
  return m ? `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}` : id;
}
function fmtTime(iso) {
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
}
let historyLoads = 0, historyTimer = 0;
function loadHistorySoon() {  // typing a path: one load once the typing pauses, not one per key
  clearTimeout(historyTimer);
  if (state.tab !== "history" || state.closed) return;
  state.historyFolder = null;
  for (const b of document.querySelectorAll("#history-list .btn")) b.disabled = true;
  historyTimer = setTimeout(loadHistory, 300);
}
async function loadHistory() {
  clearTimeout(historyTimer);
  if (state.tab !== "history" || state.closed) return;
  const box = $("history-list");
  const folder = modDir();
  const load = ++historyLoads;  // only the newest load may draw the list
  state.historyFolder = null;
  for (const b of box.querySelectorAll(".btn")) b.disabled = true;  // the old list can't be used meanwhile
  if (!folder) { box.replaceChildren(el("p", { class: "history-empty", text: "Choose your HOI4 mod folder to see its history." })); return; }
  try {
    const h = await api("/api/history", { modDir: folder });
    if (load !== historyLoads || folder !== modDir()) return;  // a newer load follows
    state.historyFolder = folder;  // undo always acts on the folder this list belongs to
    renderHistory(h);
  } catch (err) {
    if (load !== historyLoads || folder !== modDir()) return;
    box.replaceChildren(el("p", { class: "history-empty", text: err.message }));
  }
}
function renderHistory(h) {
  const box = $("history-list");
  const parts = [];
  if (!h.runs.length && !(h.playsets && h.playsets.length)) {
    parts.push(el("p", { class: "history-empty", text: "Nothing yet. Changes the app makes will be listed here." }));
  }
  for (const run of h.runs) {
    const counts = {};
    for (const c of run.changes) counts[c.action] = (counts[c.action] || 0) + 1;
    const summary = Object.keys(counts).map((a) => `${counts[a]} ${DID[a]}`).join(" · ");
    const note = run.restoreOf ? `Undo of the changes from ${fmtTime(runIso(run.restoreOf))}`
      : run.legacy ? "Made by an older version: only the previous versions of files were saved" : null;
    parts.push(el("div", { class: "run" },
      el("div", { class: "run-head" },
        el("span", { class: "when", text: fmtTime(run.time) }),
        el("span", { class: "what" }, summary, note ? el("span", { class: "note", text: note }) : null),
        el("button", { class: "btn", type: "button", text: "Undo this run…", disabled: state.busy || null,
          onclick: () => undo(run, run.changes) })),
      el("ul", {}, run.changes.map((c) => el("li", {},
        el("span", { class: "n", title: c.file, text: c.name === c.file ? c.file : `${c.name} (${c.file})` }),
        el("span", { class: "a", text: DID[c.action] }),
        el("button", { class: "btn ghost", type: "button", text: "Undo", disabled: state.busy || null,
          onclick: () => undo(run, [c]) }))))));
  }
  if (h.playsets && h.playsets.length) {
    parts.push(el("h3", { class: "history-head", text: "Playset changes" }));
    for (const r of h.playsets) {
      const what = r.changes.map((c) => `${c.name}: turned ${c.after ? "on" : "off"}`).join(" · ");
      parts.push(el("div", { class: "pset" },
        el("div", { class: "run-head" },
          el("span", { class: "when", text: fmtTime(r.time) }),
          el("span", { class: "what", title: r.database ? `Changed in the launcher database ${r.database}` : null },
            `In "${r.playset}"${r.database && r.database !== "launcher-v2.sqlite" ? " (" + r.database.replace(/^launcher-v2_?|\.sqlite$/g, "") + " launcher)" : ""}: ${what}`,
            r.undoOf ? el("span", { class: "note", text: "Undo of an earlier change" }) : null),
          el("button", { class: "btn", type: "button", text: "Undo…", disabled: state.busy || null,
            "data-playset-undo": r.id, onclick: () => undoPlayset(r) }))));
    }
  }
  if (h.launcher.length) {
    parts.push(el("p", { class: "history-empty", text: "Launcher setting put back to \"gog\" (the original file was backed up):" }),
      el("ul", { class: "launcher-history" }, h.launcher.map((l) => el("li", { title: l.backup, text: fmtTime(l.time) }))));
  }
  box.replaceChildren(...parts);
}
async function undo(run, changes) {
  if (state.closed) return;
  if (state.busy) { toast("Please wait for the current check or update to finish.", "fix"); return; }
  const folder = state.historyFolder;
  if (!folder) { toast("The history is still loading. Try again in a moment.", "fix"); return; }
  const all = changes.length === run.changes.length;
  const ok = await sheet({
    title: all ? `Undo the changes from ${fmtTime(run.time)}?` : `Undo this change to ${changes[0].name}?`,
    icon: "info", tone: "fix",
    body: [el("ul", {}, changes.map((c) => el("li", { text: `${c.name === c.file ? c.file : c.name}: ${UNDO_EFFECT[c.action]}` }))),
      el("p", { text: "The files as they are now are backed up first, so you can undo this too." })],
    buttons: [{ text: "Cancel", value: false }, { text: "Undo", kind: "primary", value: true }] });
  if (!ok) return;
  state.busy = true; renderSummary();
  try {
    const res = await api("/api/restore", { modDir: folder, runId: run.id, files: all ? null : changes.map((c) => c.file) });
    log(res.log);
    if (res.failures) toast(`${res.failures} file(s) couldn't be restored. See the Activity log below for details.`, "error");
    else if (!res.restored.length) toast("Nothing to undo: these files are already as they were.", "all");
    else toast(`Undone: ${res.restored.length} file${res.restored.length === 1 ? "" : "s"} restored.`, "ok");
  } catch (err) {
    await errorSheet(err);
  } finally {
    state.busy = false;
    renderSummary();
  }
  await loadHistory();
  // Focus would otherwise be lost (the button that opened the sheet was replaced).
  const next = document.querySelector("#history-list .btn") || $("tab-history");
  if (next) next.focus();
  if (state.check && folder === modDir()) { state.check = null; render(); check(); }  // show the files as they are now (in the Mods tab)
}

async function undoPlayset(r) {
  if (state.closed) return;
  if (state.busy) { toast("Please wait for the current check or update to finish.", "fix"); return; }
  const folder = state.historyFolder;
  if (!folder) { toast("The history is still loading. Try again in a moment.", "fix"); return; }
  const ok = await sheet({ title: "Undo this playset change?", icon: "info", tone: "fix",
    body: [el("ul", {}, r.changes.map((c) => el("li", { text: `${c.name}: turned ${c.after ? "off" : "on"} again` }))),
      el("p", { text: "The Paradox launcher needs to be closed. Mods you've changed again since are left as they are. It applies the next time you start the game from the launcher, if that playset is the active one." })],
    buttons: [{ text: "Cancel", value: false }, { text: "Undo", kind: "primary", value: true }] });
  if (!ok) return;
  state.busy = true; renderSummary();
  try {
    const res = await api("/api/playset/undo", { modDir: folder, id: r.id });
    const left = res.skipped.length ? ` ${res.skipped.length} left as ${res.skipped.length === 1 ? "it is" : "they are"}, because ${res.skipped.length === 1 ? "it was" : "they were"} changed again since.` : "";
    if (res.warning) {
      log(res.warning);
      await sheet({ title: "Undone, with a warning", icon: "warn", tone: "fix", body: el("p", { text: res.warning }),
        buttons: [{ text: "OK", kind: "primary", value: true }] });
    }
    toast(res.changes.length ? `Undone: ${res.changes.length} mod${res.changes.length === 1 ? "" : "s"} put back.${left}`
      : (left ? `Nothing put back.${left}` : "Nothing to undo: those mods are already as they were."), res.changes.length ? "ok" : "fix");
  } catch (err) {
    await errorSheet(err);
  } finally {
    state.busy = false;
    renderSummary();
  }
  await loadHistory();
  if (state.check) loadPlayset();
}

async function openFolder() {
  try { await api("/api/open-folder", { path: modDir() }); }
  catch (err) { toast(err.message, "error"); }
}
function invalidate() {
  state.gen++;
  state.noWorkshop = !workshopDirs().length;
  loadHistorySoon();
  if (!state.check && !state.busy) { renderSummary(); return; }
  if (state.checking) { state.busy = false; state.checking = false; }  // that check's answer will be dropped
  state.check = null; state.filter = "all";
  toast("Folders changed. Press Check mods again.", "fix");
  setLoading($("check"), false, "Check mods");
  render();
}

/* "Keep the launcher set to GOG" */
function showLauncher(launcher, announce) {
  const row = $("launcher-row"), status = $("launcher-status");
  row.hidden = !launcher;
  $("launcher-missing").hidden = !!launcher;
  if (!launcher) return;
  if (!gameDir()) $("gamedir").placeholder = `Found automatically: ${shortPath(launcher.folder)}`;
  $("keepgog").checked = launcher.keepGog;
  status.className = "launcher-status";
  if (launcher.error) {
    status.classList.add("problem");
    status.textContent = `Couldn't change it: ${launcher.error}`;
  } else if (launcher.changed) {
    status.classList.add("done");
    status.textContent = `A game update had set it to "${launcher.was}". Set back to "gog".`;
    if (announce) {
      toast(`A game update had reset the launcher to "${launcher.was}". It's set back to "gog" (the original was backed up).`, "ok");
      log(`Launcher was "${launcher.was}"; set back to "gog". Backup: ${launcher.backup || "-"}`);
    }
  } else {
    status.textContent = `Currently: "${launcher.platform}"`;
  }
}
async function setKeepGog(on) {
  $("keepgog").disabled = true;
  try {
    const res = await api("/api/settings", { keepGog: on, gameDir: gameDir() });
    showLauncher(res.launcher, true);
  } catch (err) {
    $("keepgog").checked = !on;
    await errorSheet(err);
  } finally {
    $("keepgog").disabled = false;
  }
}

/* Long paths: show the end (the useful part) when the field isn't being edited. */
function showPathEnds() {
  for (const id of ["workshop", "moddir", "gamedir"]) {
    const input = $(id);
    if (document.activeElement !== input) input.scrollLeft = input.scrollWidth;
  }
}

