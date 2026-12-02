/* ---------- details panel ---------- */
// Clicking a mod opens this panel on the right: its switch, a plain-English explanation and the facts.
const modKey = (m) => m.id + m.status;
function selectedMod() { return state.check && state.selected ? state.check.mods.find((m) => modKey(m) === state.selected) || null : null; }
function selectMod(m) { state.selected = state.selected === modKey(m) ? "" : modKey(m); renderList(); }
function closePanel(refocus) {
  const key = state.selected;
  state.selected = "";
  renderList();
  if (refocus && key) {  // keyboard focus goes back to the row that was open
    const row = [...document.querySelectorAll("li.mod")].find((li) => li.dataset.key === key);
    if (row) row.querySelector(":scope > button").focus();
  }
}
// Everything we know about a mod, one short paragraph each (the first, the status text, is shown in a box when it is a problem).
function detailParagraphs(m, skipStatusText) {
  const d = detailsOf(m);
  return [
    skipStatusText ? null : el("p", { text: m.details }),
    el("p", { class: isVersionMismatch(m) ? "warn" : "", text: versionText(m) }),
    m.oldLocation && m.status === "outdated" ? el("p", {}, "Currently points to ", el("code", { text: m.oldLocation })) : null,
    m.problems.length ? el("p", { class: "warn", text: "Note: this mod's descriptor.mod is malformed. " + m.problems.join("; ") }) : null,
    baseLines(m),
    conflictLines(m),
    updateLines(m),
    d ? el("p", { text: `${fmtSize(d.size)} in ${d.files} file${d.files === 1 ? "" : "s"}` +
      (d.updated ? (m.local ? `, last changed ${fmtDate(d.updated)}`
        : `, last updated ${fmtDate(d.updated)}` + (d.updatedFrom === "steam" ? " (Steam's record)" : " (its newest file)")) : "") }) : null,
    d && d.error ? el("p", { class: "warn", text: `Some of this mod's files couldn't be read, so its size and conflicts may be incomplete: ${d.error}` }) : null,
    el("p", {}, "File: ", el("code", { text: m.file })),
  ].flat(2);  // (some of the parts are lists of paragraphs)
}
function renderPanel() {
  const panel = $("detail-panel"), m = selectedMod();
  panel.hidden = !m;
  document.body.classList.toggle("panel-open", !!m);
  if (!m) { panel.replaceChildren(); return; }
  const p = playsetOf(m), sentence = playsetText(m), problem = ATTENTION.includes(m.status);
  panel.replaceChildren(
    el("div", { class: "phead" }, thumbFor(m).cloneNode(true),  // (a copy: the list row keeps its own picture)
      el("div", { class: "ptitle" }, el("h3", { id: "detail-title", text: m.name }), el("code", { text: m.local ? m.file : m.id })),
      el("button", { class: "pclose", id: "detail-close", type: "button", "aria-label": "Close details", title: "Close (Esc)", onclick: () => closePanel(true) },
        el("span", { "aria-hidden": "true", text: "✕" }))),
    sentence ? el("div", { class: "prow" }, el("span", { text: sentence }), p ? switchButton(m, p, true) : null) : null,
    problem ? el("div", { class: "callout" }, el("b", { text: STATUS_TEXT[m.status] || m.status }), el("p", { text: m.details })) : null,
    el("div", { class: "pbody" }, detailParagraphs(m, problem)));
}
