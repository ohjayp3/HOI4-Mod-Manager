/* ---------- optional online checks ---------- */
function updateOf(m) { return state.updates && state.updates.mods[m.id] ? state.updates.mods[m.id] : null; }
// "maybe": compared with file dates only (Steam had no record of the installed version).
function hasUpdate(m) { const u = updateOf(m); return !!(u && (u.state === "update" || u.state === "maybe")); }
async function loadUpdates() {
  if (!state.check || !state.online.modUpdates) { state.updates = null; state.updatesLoading = false; return; }
  const id = state.check.checkId;
  state.updates = null;
  state.updatesLoading = true;
  let res = null;
  try { res = await api("/api/updates", { checkId: id }); }
  catch (err) { if (err.code !== "stale" && err.code !== "off" && state.check && state.check.checkId === id) toast(err.message, "error"); }
  if (!state.check || state.check.checkId !== id) return;  // a newer check is loading its own
  state.updates = state.online.modUpdates ? res : null;
  state.updatesLoading = false;
  renderList();
}
function updateLines(m) {
  const u = updateOf(m);
  const lines = [];
  if (u && u.state === "update") {
    lines.push(el("p", { class: "warn", text: `A newer version is on the Steam Workshop (updated ${fmtDate(u.remote)}; yours is from ${fmtDate(u.local)}).` }),
      el("p", { class: "hint-inline", text: "Steam normally downloads updates when it starts or before the game launches. If it doesn't, open the mod on the Workshop, unsubscribe and subscribe again." }));
  } else if (u && u.state === "maybe") {
    lines.push(el("p", { class: "warn", text: `The Steam Workshop version (updated ${fmtDate(u.remote)}) is newer than this mod's files (newest from ${fmtDate(u.local)}).` }),
      el("p", { class: "hint-inline", text: "Steam has no record of when it downloaded this mod, so this is judged from file dates, which aren't always reliable. It may already be up to date." }));
  } else if (u && u.state === "current") {
    lines.push(el("p", { text: `Up to date with the Steam Workshop (last updated there ${fmtDate(u.remote)}).` }));
  } else if (u && u.state === "gone") {
    lines.push(el("p", { class: "warn", text: "Not found on the Steam Workshop any more: it was removed or made private. Your downloaded copy keeps working, but won't get updates." }));
  }
  if (!m.local) {
    lines.push(el("button", { class: "btn small", type: "button", text: "Open on Steam Workshop",
      onclick: () => openUrl({ kind: "workshop", id: m.id }) }));
  }
  return lines;
}
// Your own mod: which Workshop mod it's based on, and whether that one changed since you last changed yours.
function baseOf(m) { const d = detailsOf(m); return m.local && d && d.basedOn ? d.basedOn : null; }
function baseLines(m) {
  const b = baseOf(m);
  if (!b) return null;
  const why = b.how === "dependencies" ? "it lists it as required" : "most of its game files are also in it";
  const lines = [el("p", { text: `Based on ${b.name} (${why}).` })];
  if (b.newer) {
    lines.push(el("p", { class: "warn", text: `${b.name} was updated (${fmtDate(b.updated)}) after you last changed this mod (${fmtDate(detailsOf(m).updated)}). You may want to bring its changes into yours.` }));
  }
  return lines;
}

async function openUrl(body) {
  try { await api("/api/open-url", body); }
  catch (err) { toast(err.message, "error"); }
}
function showOnline(online) {
  if (!online) return;
  state.online = online;
  $("mod-updates").checked = online.modUpdates;
  $("app-updates").checked = online.appUpdates;
  $("app-version").textContent = online.version === "source" ? "Running from the source files." : `This is version ${online.version}.`;
  const uses = [online.modUpdates ? "asks Steam when your mods were last updated (only their workshop numbers are sent)" : null,
    online.appUpdates ? "asks GitHub whether a newer version of the app is out" : null].filter(Boolean);
  $("local-label").textContent = uses.length ? "On this PC · online checks on" : "Offline · nothing leaves your PC";
  $("local-tip").textContent = uses.length
    ? `The app reads and changes mod files on this computer. Because you switched on online checks, it also ${uses.join(" and ")}. Nothing else is sent, and no website or other computer can control it. The green dot means it's running.`
    : "The app only reads and changes your mod files and the launcher's playsets on this computer. It doesn't use the internet, nothing is uploaded, and no website or other computer can control it. The green dot means it's running.";
}
async function setOnline(key, on) {
  const box = $(key === "modUpdates" ? "mod-updates" : "app-updates");
  box.disabled = true;
  try {
    const res = await api("/api/settings", { [key]: on });
    showOnline(res.online);
    if (key === "modUpdates") {
      if (on) loadUpdates(); else { state.updates = null; state.updatesLoading = false; }
      renderList();
    } else if (on) checkAppUpdate();
    else $("app-update").hidden = true;
  } catch (err) {
    box.checked = !on;
    await errorSheet(err);
  } finally {
    box.disabled = false;
  }
}
async function checkAppUpdate() {
  if (!state.online.appUpdates) return;
  let res;
  try { res = await api("/api/app-update"); } catch (err) { return; }
  showOnline(state.online);  // resets the version line
  if (res.error && state.online.appUpdates) $("app-version").textContent += ` Couldn't check for a newer version: ${res.error}.`;
  const box = $("app-update");
  if (!res.update || !state.online.appUpdates) { box.hidden = true; return; }
  box.replaceChildren(svg("download"),
    el("span", { class: "msg" }, el("b", { text: `Version ${res.update.version} of HOI4 Mod Manager is out.` }), ` You have ${res.current}.`),
    el("button", { class: "btn", type: "button", text: "Open download page", onclick: () => openUrl({ kind: "release" }) }),
    el("button", { class: "btn ghost", type: "button", text: "Not now", onclick: () => { box.hidden = true; } }));
  box.querySelector("svg").style.cssText = "width:18px;height:18px;flex:none;color:var(--accent-a)";
  box.hidden = false;
}

