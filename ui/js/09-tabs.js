/* ---------- tabs ---------- */
function showTab(name) {
  state.tab = name;
  for (const t of document.querySelectorAll(".tab")) {
    const on = t.dataset.tab === name;
    t.setAttribute("aria-selected", String(on));
    t.tabIndex = on ? 0 : -1;
    $(t.getAttribute("aria-controls")).hidden = !on;
  }
  if (name === "history") loadHistory();
  if (name === "settings") showPathEnds();
}

