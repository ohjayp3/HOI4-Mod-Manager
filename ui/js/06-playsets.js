/* ---------- the launcher's playsets ---------- */
// The Mods tab shows every downloaded mod (no switches). The Playsets tab shows one playset (picked in the
// title; your active one to start with): only its mods, in load order, with that playset's switches.
function currentView() {
  const ps = state.playset;
  if (!ps || state.tab !== "playsets") return null;
  const picked = (ps.listings || []).find((l) => l.id === state.view);
  if (picked) return { id: picked.id, name: picked.name, active: picked.id === ps.playsetId, mods: picked.mods, notListed: picked.notListed, only: true };
  return { id: ps.playsetId, name: ps.playset, active: true, mods: ps.mods, notListed: ps.notListed, only: false };
}
// Which playsets a mod is in, for the Mods tab: [{ name, on }].
function playsetsOf(m) {
  const info = state.playsetInfo;
  return info && info.listings ? info.listings.filter((l) => l.mods[m.id]).map((l) => ({ name: l.name, on: l.mods[m.id].enabled })) : [];
}
function viewMods() {
  const all = state.check ? state.check.mods : [];
  const v = currentView();
  return v && v.only ? all.filter((m) => v.mods[m.id]) : all;
}
function playsetOf(m) { const v = currentView(); return v && v.mods[m.id] ? v.mods[m.id] : null; }
function isOn(m) { const p = playsetOf(m); return !!(p && p.enabled); }
function isOff(m) { const p = playsetOf(m); return !!(p && !p.enabled); }
async function loadPlayset() {
  if (!state.check) { state.focusSwitch = null; return; }
  const id = state.check.checkId;
  state.playsetLoading = true;  // (the previous playset stays on screen meanwhile, so the list doesn't jump)
  renderSummary();  // greys the switches that are still showing, until the new state is read
  let res = null;
  try { res = await api("/api/playset", { checkId: id }); }
  catch (err) { /* the list works without it */ }
  if (!state.check || state.check.checkId !== id) { state.focusSwitch = null; return; }
  state.playset = res && res.found && !res.error && (res.playset || (res.listings || []).length) ? res : null;
  state.playsetLoading = false;
  if (res && res.error && !state.playsetErrorLogged) {  // once per window, not after every check
    state.playsetErrorLogged = true;
    log(`Couldn't read the launcher's playsets: ${res.error}.` + (res.detail ? ` What was found: ${res.detail}` : ""));
  }
  state.playsetInfo = res;
  renderList();
  renderSummary();  // the switches can be used again
  state.focusSwitch = null;
}
// One sentence about where a mod stands in the playset being shown (null without a playset).
function playsetText(m) {
  const v = currentView();
  if (!v) return null;
  const p = playsetOf(m);
  const which = v.active ? `your playset "${v.name}"` : `the playset "${v.name}" (not your active one)`;
  if (!p) return `Not in ${which} in the launcher.`;
  return p.enabled ? `Turned on in ${which}, number ${p.order} in the load order.` : `In ${which}, but turned off.`;
}
// The On/Off switch shown at the right of each row.
function switchCell(m) {
  const v = currentView(), p = playsetOf(m);
  if (!p) return el("span", { class: "rowswitch-cell dim", role: "img", "aria-label": "Not in this playset", title: `Not in the playset "${v.name}"`, text: "–" });
  return el("span", { class: "rowswitch-cell" },
    el("span", { class: "order", "aria-hidden": "true", title: "Place in the load order", text: p.enabled && p.order ? String(p.order) : "" }),
    switchButton(m, p, false));
}
// The On/Off switch itself; the same one is used in the list and in the details panel.
function switchButton(m, p, inPanel) {
  const v = currentView();
  return el("button", { class: `rowswitch${p.enabled ? " on" : ""}`, type: "button", role: "switch", "aria-checked": String(p.enabled),
    "aria-label": m.name, [inPanel ? "data-panel-switch" : "data-switch"]: m.id, "aria-disabled": state.busy || state.playsetLoading || state.closed ? "true" : null,
    title: p.enabled ? `Turned on in "${v.name}". Click to turn it off.` : `Turned off in "${v.name}". Click to turn it on.`,
    onclick: () => togglePlayset(m, p, inPanel) },
    el("span", { class: "track", "aria-hidden": "true" }, el("span", { class: "knob" })),
    el("span", { class: "label", text: p.enabled ? "On" : "Off" }));
}
async function togglePlayset(m, p, inPanel) {
  if (state.closed || !state.check) return;
  // (also while the playset is being read again after a change: the switch still shows the old state then)
  if (state.busy || state.playsetLoading) { toast("Please wait for the current check or change to finish.", "fix"); return; }
  const view = currentView();
  if (!view) return;
  const ps = state.playset, on = !p.enabled;
  state.focusSwitch = (inPanel ? "panel:" : "") + m.id;  // the list is redrawn once the new state is read; focus goes back to this switch then, if it was lost
  state.busy = true; renderSummary();  // (also greys out the switches, without redrawing them)
  try {
    const res = await api("/api/playset/set", { checkId: state.check.checkId, id: m.id, enabled: on, expected: p.enabled,
      playsetId: view.id, database: ps.database });
    log(`Turned ${on ? "on" : "off"} ${m.name} in the playset "${view.name}".` + (res.warning ? ` ${res.warning}` : ""));
    if (res.warning) await sheet({ title: "Changed, with a warning", icon: "warn", tone: "fix", body: el("p", { text: res.warning }),
      buttons: [{ text: "OK", kind: "primary", value: true }] });
    else toast(`Turned ${on ? "on" : "off"} "${m.name}" in "${view.name}". ` + (view.active ? "It applies the next time you start the game from the launcher." : "It applies once you make that playset active in the launcher.") + " You can undo it in History.", "ok");
  } catch (err) {
    await errorSheet(err);
  } finally {
    state.busy = false;
    renderSummary();
    loadPlayset();  // show the playset as it is now
    loadHistory();
  }
}
