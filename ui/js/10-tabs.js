/* ---------- tabs ---------- */
// Mods and Playsets are two views of the same list; History and Settings have their own panels.
const LIST_TABS = ["mods", "playsets"];
function onListTab() { return LIST_TABS.includes(state.tab); }
function showTab(name, filter) {
  state.tab = name;
  document.body.dataset.tab = name;
  document.body.dataset.list = LIST_TABS.includes(name) ? "1" : "";
  for (const t of document.querySelectorAll(".tab")) {
    const on = t.dataset.tab === name;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
  }
  const shown = $($("tab-" + name).getAttribute("aria-controls"));
  for (const panel of document.querySelectorAll(".panel")) panel.hidden = panel !== shown;
  $("bar-search").hidden = !LIST_TABS.includes(name);  // the search belongs to the mod list
  if (LIST_TABS.includes(name)) {
    shown.setAttribute("aria-labelledby", "tab-" + name);
    if (state.lastList !== name) { state.selected = ""; state.filter = filter || "all"; state.query = ""; $("search").value = ""; }  // another view of the list: start clean
    else if (filter) state.filter = filter;
    state.lastList = name;
    state.sort = state.sorts[name];  // each view remembers its own order (A to Z for all mods, load order for a playset)
    $("sort").value = state.sort;
    renderList();
    fitTitleSelect($("playset-select"));
  }
  if (name === "history") loadHistory();
  if (name === "settings") showPathEnds();
}
