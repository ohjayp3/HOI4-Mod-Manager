/* ---------- details panel ---------- */
// Clicking a mod opens this panel on the right: its switch, a plain-English explanation and the facts.
const modKey = (m) => m.id + m.status;
function selectedMod() { return state.check && state.selected ? state.check.mods.find((m) => modKey(m) === state.selected) || null : null; }
function selectMod(m) {
  const opening = state.selected !== modKey(m);
  state.selected = opening ? modKey(m) : "";
  renderList();
  if (opening && $("detail-title")) $("detail-title").focus();  // keyboard and screen-reader users land in the panel (Esc comes back)
}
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
// The panel's own copy of the picture (the list row keeps the original), with the same fall-back to a letter.
function panelThumb(m) {
  const original = thumbFor(m), src = original.tagName === "IMG" ? original.getAttribute("src") : null;
  if (!src) return original.cloneNode(true);
  const img = el("img", { class: "thumb", alt: "", src });
  img.addEventListener("error", () => img.replaceWith(el("span", { class: "thumb ph", "aria-hidden": "true", text: initial(m.name) })));
  return img;
}
// Mods tab: which of your playsets a mod is in (and whether it's on there).
function playsetsLine(m) {
  const in_ = playsetsOf(m);
  return in_.length ? "In playsets: " + in_.map((p) => `${p.name} (${p.on ? "on" : "off"})`).join(", ") : "Not in any playset.";
}
function renderPanel() {
  const panel = $("detail-panel"), m = selectedMod();
  panel.hidden = !m;
  document.body.classList.toggle("panel-open", !!m);
  if (!m) { panel.replaceChildren(); return; }
  // Redrawing must not drop the keyboard focus if it was inside the panel.
  const f = document.activeElement;
  const focusAgain = panel.contains(f) ? (f.id ? `#${f.id}` : f.hasAttribute("data-panel-switch") ? "[data-panel-switch]" : null) : null;
  const p = playsetOf(m), sentence = playsetText(m), problem = ATTENTION.includes(m.status);
  panel.replaceChildren(...[
    el("div", { class: "phead" }, panelThumb(m),
      el("div", { class: "ptitle" }, el("h3", { id: "detail-title", tabindex: "-1", text: m.name }), el("code", { text: m.local ? m.file : m.id })),
      el("button", { class: "pclose", id: "detail-close", type: "button", "aria-label": "Close details", title: "Close (Esc)", onclick: () => closePanel(true) },
        el("span", { "aria-hidden": "true", text: "✕" }))),
    sentence ? el("div", { class: "prow" }, el("span", { text: sentence }), p ? switchButton(m, p, true) : null) : null,
    !sentence && state.playsetInfo && state.playsetInfo.listings && state.playsetInfo.listings.length
      ? el("div", { class: "prow" }, el("span", { text: playsetsLine(m) })) : null,
    problem ? el("div", { class: "callout" }, el("b", { text: STATUS_TEXT[m.status] || m.status }), el("p", { text: m.details })) : null,
    el("div", { class: "pbody" }, detailParagraphs(m, problem)),
  ].filter(Boolean));  // (replaceChildren would write "null" for the empty ones)
  if (focusAgain) { const again = panel.querySelector(focusAgain); if (again) again.focus(); }
}
