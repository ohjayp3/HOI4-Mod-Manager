"use strict";
const $ = (id) => document.getElementById(id);
// Statuses you may want to act on (the "Needs attention" filter).
const ATTENTION = ["missing", "outdated", "orphan", "error", "local-missing", "local-error"];
const STATUS_TEXT = { missing: "No launcher file", outdated: "Launcher file behind", orphan: "Orphaned", error: "Problem", kept: "Left alone", broken: "Downloading?", ok: "Up to date",
  local: "Your mod", "local-missing": "Can't load", "local-error": "Problem" };
const ORDER = ["error", "local-error", "local-missing", "missing", "outdated", "orphan", "broken", "kept", "ok", "local"];
// The filter buttons above the list. "always" ones show even at 0; the others only when they have mods.
const FILTERS = [
  { key: "all", label: "All", s: "all", always: true, test: () => true },
  { key: "attention", label: "Needs attention", s: "fix", always: true, test: (m) => ATTENTION.includes(m.status) },
  { key: "on", label: "Turned on", s: "ok", test: (m) => isOn(m), loading: () => state.playsetLoading },
  { key: "off", label: "Turned off", s: "other", test: (m) => isOff(m), loading: () => state.playsetLoading },
  // The rest sit behind "More filters", so the top of the list stays calm.
  { key: "local", label: "Your mods", s: "local", more: true, test: (m) => !!m.local },
  { key: "update", label: "Updates", s: "update", more: true, test: (m) => hasUpdate(m), loading: () => state.updatesLoading },
  { key: "conflict", label: "Conflicts", s: "conflict", more: true, test: (m) => hasConflict(m), loading: () => state.detailsLoading },
  { key: "version", label: "Other game version", s: "fix", more: true, test: (m) => isVersionMismatch(m) },
];
const ICONS = {
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  warn: '<path d="M12 4 2.8 19.5h18.4L12 4Z"/><path d="M12 10v4.2M12 17h.01"/>',
  trash: '<path d="M4 7h16M9.5 7V4.8h5V7M6.5 7l1 13h9l1-13"/>',
  folder: '<path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2v-10Z"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5M12 8h.01"/>',
  tick: '<circle cx="12" cy="12" r="9"/><path d="m8 12.4 2.8 2.8L16.2 9.6"/>',
  conflict: '<path d="M7 4v10M7 14l-3-3M7 14l3-3M17 20V10M17 10l-3 3M17 10l3 3"/>',
  download: '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"/>',
};

// gen changes whenever the folders change, so late answers for old folders are ignored.
const state = { check: null, details: null, detailsLoading: false, updates: null, updatesLoading: false, playset: null, view: "",
  online: { modUpdates: false, appUpdates: false, version: "" }, tab: "mods", noWorkshop: false, checking: false, sort: "name", sorts: { mods: "name", playsets: "order" }, lastList: "mods", filter: "all", query: "", busy: false, browsing: false, gen: 0, selected: "", moreFilters: false, closed: false };

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c !== null && c !== undefined) node.append(c);
  return node;
}
function svg(name, cls) {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", "1.8"); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
  s.setAttribute("aria-hidden", "true"); if (cls) s.setAttribute("class", cls);
  s.innerHTML = ICONS[name] || '<path d="m9 6 6 6-6 6"/>';
  return s;
}

