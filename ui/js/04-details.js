/* ---------- mod details: size, date, picture, conflicts ---------- */
function detailsOf(m) { return state.details && state.details.mods[m.id] ? state.details.mods[m.id] : null; }
// The conflicts that count right now. On the Mods tab that is every mod against every other downloaded mod. In a playset,
// only mods that are turned on there are loaded by the game, so only those can conflict with each other.
function conflictsOf(m) {
  const d = detailsOf(m);
  if (!d) return [];
  const v = currentView();
  if (!v) return d.conflicts;
  const me = v.mods[m.id];
  if (!me || !me.enabled) return [];  // not loaded in this playset
  return d.conflicts.filter((c) => v.mods[c.id] && v.mods[c.id].enabled);
}
// Conflicts that need a look: not the ones between a submod or patch and the mod it's made for.
function realConflicts(m) { return conflictsOf(m).filter((c) => !c.intended); }
function hasConflict(m) { return realConflicts(m).length > 0; }
function fmtSize(bytes) {
  if (bytes == null) return "";
  const units = ["bytes", "KB", "MB", "GB", "TB"];
  let n = bytes, i = 0;
  // Move up a unit when rounding would show 1024 (so "1.0 MB", never "1024 KB").
  while (i < units.length - 1 && (n >= 1024 || (i > 0 && Math.round(n) >= 1024))) { n /= 1024; i++; }
  if (i === 0) return `${n} bytes`;
  const shown = n < 9.95 ? n.toFixed(1) : String(Math.round(n));
  return `${shown} ${units[i]}`;
}
function fmtDate(iso) {
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}
function initial(name) { return (Array.from(name.trim())[0] || "?").toUpperCase(); }  // whole emoji, not half
// Picture elements are kept between redraws, so clicking a row doesn't load the picture again.
const thumbs = new Map();
function thumbFor(m) {
  const d = detailsOf(m);
  const placeholder = () => el("span", { class: "thumb ph", "aria-hidden": "true", text: initial(m.name) });
  if (!d || !d.thumb) return placeholder();
  const key = `${m.id}:${d.thumb}`;
  let img = thumbs.get(key);
  if (img === null) return placeholder();  // this picture couldn't be shown before
  if (!img) {
    img = el("img", { class: "thumb", alt: "", loading: "lazy", decoding: "async",
      src: `/thumb?id=${encodeURIComponent(m.id)}&v=${encodeURIComponent(d.thumb)}` });
    img.addEventListener("error", () => { thumbs.set(key, null); img.replaceWith(placeholder()); });
    thumbs.set(key, img);
  }
  return img;
}
function conflictLines(m) {
  const all = conflictsOf(m);
  if (!all.length) return null;
  const out = [];
  const real = all.filter((c) => !c.intended), made = all.filter((c) => c.intended);
  if (real.length) {
    const items = [];
    for (const c of real) {
      if (c.files) items.push(el("li", { text: `Changes ${c.files} of the same file${c.files === 1 ? "" : "s"} as ${c.name}, for example ${c.examples.join(", ")}` }));
      for (const f of c.replacing) items.push(el("li", { text: `Replaces the whole ${f} folder, which ${c.name} has files in` }));
      for (const f of c.replaced) items.push(el("li", { text: `${c.name} replaces the whole ${f} folder, so this mod's files there may be ignored` }));
    }
    out.push(el("p", { class: "conflict-head", text: "May conflict with other mods:" }), el("ul", { class: "conflicts" }, items),
      el("p", { class: "hint-inline", text: currentView() ? "Both are turned on in this playset. Where two mods change the same file, the one loaded last wins."
        : "This only matters if you use both in the same playset. Where two mods change the same file, the one loaded last in the launcher wins." }));
  }
  if (made.length) {
    out.push(el("p", { class: "hint-inline", text: `Goes with ${made.map((c) => c.name).join(", ")} (one lists the other as required), so changing the same files is expected.` }));
  }
  return out;
}
async function loadDetails() {
  if (!state.check) return;
  const id = state.check.checkId;
  state.details = null;
  state.detailsLoading = true;
  let res = null;
  try { res = await api("/api/details", { checkId: id }); }
  catch (err) { /* details are extras; the list works without them */ }
  if (!state.check || state.check.checkId !== id) return;  // a newer check is loading its own
  state.details = res;
  state.detailsLoading = false;
  renderList();
}
