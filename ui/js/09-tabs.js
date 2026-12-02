/* ---------- tabs ---------- */
function showTab(name) {
  state.tab = name;
  document.body.dataset.tab = name;
  for (const t of document.querySelectorAll(".tab")) {
    const on = t.dataset.tab === name;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = !on;
  }
  $("bar-search").hidden = name !== "mods";  // the search belongs to the mod list
  if (name === "mods") fitTitleSelect($("playset-select"));
  if (name === "history") loadHistory();
  if (name === "settings") showPathEnds();
}

