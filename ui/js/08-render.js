/* ---------- rendering: the playset box, the mod list and the summary ---------- */
// The big playset title is a drop-down that would otherwise be as wide as its longest entry; fit it to the chosen name.
function fitTitleSelect(select) {
  if (!select || select.offsetParent === null) return;  // on another tab it can't be measured: keep the last width
  const probe = el("span", { class: "title-probe", text: select.options[select.selectedIndex] ? select.options[select.selectedIndex].text : "" });
  select.parentNode.append(probe);
  const wanted = Math.ceil(probe.getBoundingClientRect().width) + 34;
  probe.remove();
  if (wanted > 34) select.style.width = `min(${wanted}px, 100%)`;  // (never wider than the window)
}

function renderPlaysetInfo() {
  const chip = $("playset-chip"), note = $("playset-note"), viewNote = $("playset-view-note"), wrap = $("playset-wrap"), info = state.playsetInfo;
  chip.hidden = !info || !info.found;
  note.hidden = true; viewNote.hidden = true; wrap.hidden = true;
  $("title-static").hidden = false; $("active-tag").hidden = true;
  if (state.tab !== "playsets") {  // the Mods tab: every downloaded mod, nothing about playsets in the title
    $("title-static").textContent = "All mods"; chip.hidden = true;
    return;
  }
  $("title-static").textContent = "Playsets";  // (until there are playsets to pick from)
  if (!info || !info.found) return;
  if (info.error) {
    chip.textContent = "Playset couldn't be read";
    chip.title = `The launcher's playsets couldn't be read: ${info.error}. The Activity log in the History tab has the details.`;
    return;
  }
  if (!(info.listings || []).length) { chip.textContent = "No playsets"; chip.title = "The launcher has no playsets yet."; return; }
  // The Playset box: every playset in the launcher, with the active one marked.
  chip.hidden = true; wrap.hidden = false; $("title-static").hidden = true;
  const listings = info.listings || [];
  // (the active one; if the launcher has none marked active, the first)
  const activeId = (listings.find((l) => l.id === info.playsetId) || listings.find((l) => l.active) || listings[0] || {}).id || "";
  // The Playsets tab opens on your active playset.
  if (!state.view || state.viewIsAuto || !listings.some((l) => l.id === state.view)) {
    state.view = activeId; state.viewIsAuto = true;  // (until you pick one yourself)
  }
  const select = $("playset-select");
  const signature = JSON.stringify(listings.map((l) => [l.id, l.name, l.active]));
  if (select.dataset.signature !== signature) {  // only rebuilt when the playsets changed (keeps an open box open)
    select.dataset.signature = signature;
    const option = (l) => el("option", { value: l.id, text: l.name });
    const hasActive = listings.some((l) => l.active);
    const active = hasActive ? listings.filter((l) => l.id === activeId) : [], others = listings.filter((l) => !active.includes(l));
    select.replaceChildren(
      ...(active.length ? [el("optgroup", { label: "Active playset" }, active.map(option))] : []),
      ...(others.length ? [el("optgroup", { label: "Other playsets" }, others.map(option))] : []));
  }
  select.value = state.view;
  fitTitleSelect(select);
  select.title = info.database ? `Playsets are read from, and changed in, the launcher database ${info.database}` : "";
  const v = currentView();
  $("active-tag").hidden = !(v.only && v.active);
  const missing = v.notListed;
  if (missing.length) {
    note.hidden = false;
    note.textContent = `${v.active ? "Your playset" : `The playset "${v.name}"`} also has ${missing.length} mod${missing.length === 1 ? "" : "s"} that ${missing.length === 1 ? "isn't" : "aren't"} in this list (not downloaded, or ${missing.length === 1 ? "its" : "their"} .mod file is missing): ` +
      missing.map((x) => x.name + (x.enabled ? "" : " (turned off)")).join(", ") + ".";
  }
  if (!v.active) {
    viewNote.hidden = false;
    viewNote.textContent = `You're looking at "${v.name}", which isn't your active playset in the launcher. You can switch its mods on and off here too; the game only uses them once you make this playset active in the launcher.`;
  }
}

function sortMods(mods, key) {
  const byStatus = (a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || a.name.localeCompare(b.name);
  const num = (m, key) => { const d = detailsOf(m); return d && d[key] != null ? d[key] : null; };
  const desc = (key) => (a, b) => {
    const x = num(a, key), y = num(b, key);
    if (x === y) return a.name.localeCompare(b.name);
    if (x === null) return 1;
    if (y === null) return -1;
    return x < y ? 1 : -1;
  };
  const place = (m) => { const p = playsetOf(m); return p && p.enabled && p.order ? p.order : Infinity; };  // mods that are off or not in the playset go last
  const byOrder = (a, b) => { const x = place(a), y = place(b); return x === y ? a.name.localeCompare(b.name) : x < y ? -1 : 1; };
  const sorters = { status: byStatus, name: (a, b) => a.name.localeCompare(b.name), size: desc("size"), updated: desc("updated"), order: byOrder };
  return mods.sort(sorters[key] || byStatus);
}

// The last few folders of a path, e.g. "…\steamapps\common\Hearts of Iron IV".
function shortPath(p) {
  const sep = p.includes("\\") ? "\\" : "/";
  const parts = p.split(/[\\/]/).filter(Boolean);
  return parts.length > 3 ? "…" + sep + parts.slice(-3).join(sep) : p;
}

function renderListHead() {
  const check = state.check;
  if (!check) return;
  const chip = $("game-chip");
  if (check.game) {
    chip.replaceChildren("HOI4 ", el("b", { text: check.game.version }));
    chip.title = `Your game version, read from ${check.game.folder}`;
    $("gamedir").placeholder = `Found automatically: ${shortPath(check.game.folder)}`;
  } else {
    chip.replaceChildren("Game version not found");
    chip.title = "Couldn't find your Hearts of Iron IV game folder, so mod versions can't be compared. Choose it in Settings.";
    $("gamedir").placeholder = "Not found automatically. Choose your game folder to compare versions";
  }
  const note = $("details-note");
  const skipped = state.details && state.details.conflictsSkipped;
  note.hidden = !skipped;
  note.textContent = skipped ? "Your mods have too many files to look for conflicts quickly, so conflicts aren't shown." : "";
  renderPlaysetInfo();
  renderFilters();
}
function renderFilters() {
  const mods = state.tab === "playsets" && !currentView() ? [] : viewMods();  // (the same rule as the list itself)
  const chips = [], moreChips = [];
  for (const f of FILTERS) {
    const n = mods.filter(f.test).length;
    const waiting = state.filter === f.key && f.loading && f.loading();
    if (!f.always && !n && !waiting) {
      if (state.filter === f.key) state.filter = "all";  // none left (or they couldn't be worked out)
      continue;
    }
    (f.more ? moreChips : chips).push(el("button", { class: "chip", type: "button", "data-s": f.s, "data-filter": f.key, "aria-pressed": String(state.filter === f.key),
      onclick: () => { state.filter = state.filter === f.key && f.key !== "all" ? "all" : f.key; renderList(); } },
      f.key === "all" ? null : el("span", { class: "dot" }), f.label, el("span", { class: "n", text: waiting ? "…" : String(n) })));
  }
  // "More filters" holds the rarer ones (shown when you open it, or while one of them is the active filter).
  const activeMore = FILTERS.some((f) => f.more && f.key === state.filter);
  const open = state.moreFilters || activeMore;
  if (moreChips.length) {
    chips.push(el("button", { class: "chip more-toggle", id: "more-filters", type: "button", "aria-expanded": String(open), "aria-controls": "more-chips",
      // (while one of the hidden filters is the active one, "Fewer filters" also switches that filter off)
      onclick: () => { if (activeMore) state.filter = "all"; state.moreFilters = !open; renderList(); } },
      open ? "Fewer filters" : "More filters",
      open ? null : el("span", { class: "n", title: "Filters that have mods in them", text: String(moreChips.length) }),
      el("span", { "aria-hidden": "true", text: open ? " ▴" : " ▾" })));
    chips.push(el("span", { class: "more-chips", id: "more-chips", hidden: open ? null : "" }, moreChips));
  }
  const f = document.activeElement;  // a rebuild must not drop the keyboard focus
  const keep = $("filters").contains(f) ? (f.id ? `#${f.id}` : f.dataset && f.dataset.filter ? `[data-filter="${f.dataset.filter}"]` : null) : null;
  $("filters").replaceChildren(...chips);
  if (keep) { const again = $("filters").querySelector(keep); if (again) again.focus(); }
}

/* Small icons on a row for things worth a look; the full story is in the details. */
// A quiet grey note instead of a warning triangle: most mods made for another version still work.
// (Narrow windows show just its icon.)
function versionNote(m) {
  if (!isVersionMismatch(m) || !m.supportedVersion) return null;
  const version = m.supportedVersion.replace(/\.\*$/, "");
  return el("span", { class: "note", role: "img", title: versionText(m), "aria-label": `Other game version: made for ${version}` },
    svg("info"), el("span", { class: "note-text", text: `Made for ${version}` }));
}
function flags(m) {
  const out = [];
  // Short label for screen readers (the full story is in the details); the longer text shows on hover.
  const add = (kind, icon, label, text) => out.push(el("span", { class: "flag", "data-s": kind, "data-flag": kind, role: "img", title: text, "aria-label": label }, svg(icon)));
  if (hasConflict(m)) add("conflict", "conflict", "May conflict", "May conflict with other mods. Open for details.");
  const u = updateOf(m);
  if (u && u.state === "update") add("update", "download", "Update on Workshop", "A newer version is on the Steam Workshop. Open for details.");
  if (u && u.state === "maybe") add("update", "download", "Maybe an update", "May have a newer version on the Steam Workshop (judged from file dates). Open for details.");
  if (u && u.state === "gone") add("gone", "info", "Not on Workshop", "Not on the Steam Workshop any more (removed or made private).");
  const b = baseOf(m);
  if (b && b.newer) add("base", "download", "Base mod updated", `${b.name} was updated after you last changed this mod. Open for details.`);
  if (m.problems.length) add("descriptor", "warn", "Descriptor problem", "This mod's descriptor.mod is malformed. Open for details.");
  return out;
}

function renderList() {
  const list = $("mods");
  const empty = $("empty");
  $("list-card").hidden = !state.check;
  if (!state.check) { list.replaceChildren(); renderPanel(); $("search").placeholder = "Search mods"; $("search").setAttribute("aria-label", "Search mods"); return; }
  renderListHead();
  const hasOrder = !!currentView();  // load order only means something with a playset
  const orderOption = $("sort").querySelector('option[value="order"]');
  orderOption.hidden = orderOption.disabled = !hasOrder;
  const sortKey = !hasOrder && state.sort === "order" ? "name" : state.sort;  // (what is used right now; the choice itself is kept)
  $("sort").value = sortKey;
  const noPlaysets = state.tab === "playsets" && !currentView();  // the Playsets tab with nothing to show
  const q = state.query.toLowerCase();
  const filter = FILTERS.find((f) => f.key === state.filter) || FILTERS[0];
  const inView = noPlaysets ? [] : viewMods();
  const mods = inView
    .filter(filter.test)
    .filter((m) => !q || m.name.toLowerCase().includes(q) || m.id.toLowerCase().includes(q));
  sortMods(mods, sortKey);
  if (state.selected && !mods.some((m) => modKey(m) === state.selected)) state.selected = "";  // its row is gone (search, filter, playset): so is the panel
  const total = inView.length;
  const viewNow = currentView();
  const searchText = viewNow && viewNow.only ? `Search in ${viewNow.name}` : "Search mods";
  $("search").placeholder = searchText; $("search").setAttribute("aria-label", searchText);  // (what you see is what is announced)
  const outside = viewNow && viewNow.only ? state.check.mods.filter((m) => !viewNow.mods[m.id]) : [];
  const outsideAttention = outside.filter((m) => ATTENTION.includes(m.status)).length;
  const outsideNote = $("outside-note");
  outsideNote.hidden = !outsideAttention;
  outsideNote.textContent = outsideAttention ? `${outsideAttention} more need${outsideAttention === 1 ? "s" : ""} attention outside this playset` : "";
  const otherVersion = inView.filter(isVersionMismatch).length;
  $("count").textContent = (mods.length === total ? `${total} mods` : `${mods.length} of ${total} mods`) +
    (otherVersion ? ` · ${otherVersion} made for another game version` : "");
  empty.hidden = mods.length > 0;
  if (!mods.length) {
    if (noPlaysets) {
      const info = state.playsetInfo;
      empty.replaceChildren(el("h3", { text: "No playsets to show" }),
        el("p", { text: state.playsetLoading ? "Reading your playsets from the Paradox launcher…"
          : info && info.error ? `The launcher's playsets couldn't be read: ${info.error}. The Activity log in the History tab has the details.`
          : "Playsets come from the Paradox launcher. Start it once, then press Check again." }));
    } else if (total && state.filter === "conflict" && state.detailsLoading) {
      empty.replaceChildren(el("h3", { text: "Looking for conflicts…" }), el("p", { text: "This can take a moment with many mods." }));
    } else if (total && state.filter === "update" && state.updatesLoading) {
      empty.replaceChildren(el("h3", { text: "Asking the Steam Workshop…" }), el("p", { text: "This usually takes a few seconds." }));
    } else if (total && state.filter === "attention" && !q) {
      empty.replaceChildren(el("h3", { text: "Nothing needs attention" }), el("p", { text: "Every mod is fine. Pick All to see them." }));
    } else if (!total && currentView() && currentView().only) {
      empty.replaceChildren(el("h3", { text: "No mods here" }), el("p", { text: "None of this playset's mods are in your list." }));
    } else {
      const matchesOutside = q ? outside.filter((m) => m.name.toLowerCase().includes(q) || m.id.toLowerCase().includes(q)).length : 0;
      empty.replaceChildren(...[el("h3", { text: total ? "No mods match" : "No mods found" }),
        el("p", { text: total ? "Try another search or filter." : "Subscribe to mods on the Steam Workshop, let Steam download them, then check again." }),
        matchesOutside ? el("p", {}, `${matchesOutside} downloaded mod${matchesOutside === 1 ? "" : "s"} outside this playset match. `,
          el("button", { class: "btn", type: "button", text: "Search all mods",
            onclick: () => { const q = state.query; showTab("mods"); state.query = q; $("search").value = q; renderList(); $("tab-mods").focus(); } })) : null].filter(Boolean));  // (the search comes along)
    }
  }
  let index = 0;
  const modItem = (m) => {
    index += 1;
    const isOpen = state.selected === modKey(m);
    const d = detailsOf(m);
    const item = el("li", { class: `mod${isOpen ? " sel" : ""}`, "data-s": m.status, "data-key": modKey(m) },
      el("button", { type: "button", "aria-expanded": String(isOpen), "aria-controls": "detail-panel", onclick: () => selectMod(m) },
        thumbFor(m),
        el("span", { class: "text" }, el("span", { class: "name", text: m.name }),
          el("span", { class: "meta" }, el("code", { text: m.local ? m.file : m.id }),
            d ? `  ·  ${fmtSize(d.size)}` : "",
            d && d.updated ? `  ·  ${m.local ? "changed" : "updated"} ${fmtDate(d.updated)}` : "")),
        el("span", { class: "badges" }, versionNote(m), flags(m),
          m.status === "ok" ? null : el("span", { class: "pill", text: STATUS_TEXT[m.status] || m.status })),
        svg("chev", "chev")),
      currentView() ? switchCell(m) : null);
    return item;
  };
  // Problems first, then the rest. The headings only appear when there is something to separate.
  const attention = mods.filter((m) => ATTENTION.includes(m.status)), rest = mods.filter((m) => !ATTENTION.includes(m.status));
  const view = currentView();
  const groups = attention.length && rest.length && sortKey === "status"
    ? [["Needs attention", attention], [view && view.only ? "In this playset" : "Everything else", rest]]
    : [[null, mods]];
  let groupNo = 0;
  list.replaceChildren(...groups.filter(([, items]) => items.length).map(([title, items]) => el("li", { class: "group" },
    title ? el("h3", { class: "ghead", id: `ghead-${groupNo}` }, title, " ", el("small", { text: String(items.length) })) : null,
    el("ul", { class: "group-list", "aria-labelledby": title ? `ghead-${groupNo++}` : null }, items.map(modItem)))));
  list.classList.toggle("with-switch", !!currentView());
  renderPanel();
  if (state.focusSwitch) {
    // Only when the keyboard focus was lost with the old list; never pull it away from where the user went.
    const lost = !document.activeElement || document.activeElement === document.body;
    const inPanel = state.focusSwitch.startsWith("panel:");
    const again = inPanel ? document.querySelector("[data-panel-switch]")
      : [...list.querySelectorAll("[data-switch]")].find((b) => b.dataset.switch === state.focusSwitch);
    if (again && lost) again.focus();
    if (again || !lost) state.focusSwitch = null;
  }
}

// The summary card: what needs doing, and the buttons to do it.
// Nothing to create, update or remove, and no mod with a problem.
function allWell() {
  if (!state.check) return false;
  const c = state.check.counts;
  return !(c.missing || c.outdated || c.orphan) && !state.check.mods.some((m) => ["error", "local-missing", "local-error"].includes(m.status));
}
function renderSummary() {
  const c = state.check ? state.check.counts : {};
  const fixN = (c.missing || 0) + (c.outdated || 0);
  const orphanN = c.orphan || 0;
  for (const b of document.querySelectorAll("#history-list .btn")) b.disabled = state.busy || state.closed || !state.historyFolder;
  for (const b of document.querySelectorAll("[data-switch], [data-panel-switch]")) {
    if (state.busy || state.playsetLoading || state.closed) b.setAttribute("aria-disabled", "true"); else b.removeAttribute("aria-disabled");
  }
  // Folders can be changed while a check runs (its answer is then dropped), not during a fix or undo.
  const locked = (state.busy && !state.checking) || state.browsing || state.closed;
  for (const id of ["workshop", "moddir", "gamedir"]) $(id).readOnly = locked;
  for (const b of document.querySelectorAll("[data-browse]")) b.disabled = locked;
  $("fix").hidden = !fixN; $("prune").hidden = !orphanN; $("open").hidden = !state.check;
  $("fix").disabled = state.busy || state.closed;
  $("prune").disabled = state.busy || state.closed;
  $("open").disabled = state.closed;
  $("check").disabled = $("check-settings").disabled = state.busy || state.browsing || state.closed;
  $("fix").querySelector(".label").textContent = `${c.outdated ? (c.missing ? "Create or update" : "Update") : "Create"} ${fixN} launcher file${fixN === 1 ? "" : "s"}`;
  $("prune").textContent = `Remove ${orphanN} orphaned…`;
  // The main button is the one you'd press next.
  $("check").classList.toggle("primary", !state.check && !fixN && !state.noWorkshop);  // (filled only while it is the bar's main button)
  $("go-settings").hidden = !(state.noWorkshop && !state.check);
  const title = $("summary-title"), sub = $("summary-sub"), box = $("summary");
  sub.title = "";
  const problems = state.check ? state.check.mods.filter((m) => ["error", "local-missing", "local-error"].includes(m.status)).length : 0;
  // The bar only shows when there is something to say or do: not when all is well, and not after "Later" (until the next check).
  const needsDoing = !!state.check && (fixN > 0 || orphanN > 0);
  const hasBar = needsDoing || (!!state.check && problems > 0);  // something to do, or some mods to look at
  box.hidden = (!!state.check && !hasBar) || (hasBar && state.barLater);
  $("later").hidden = !hasBar;
  $("show-problems").hidden = !(!needsDoing && !!state.check && problems > 0);
  const restore = $("bar-restore"), things = fixN + orphanN + (needsDoing ? 0 : problems);
  restore.hidden = !(hasBar && state.barLater);
  restore.textContent = `Show what needs doing (${things})`;
  $("all-good-live").textContent = allWell() ? "All good. Every downloaded mod has an up-to-date launcher file." : "";
  // "Check again" lives with the list once there is one; before that it is part of the bar.
  const checkHost = state.check ? $("title-tools") : $("summary").querySelector(".summary-actions");
  if ($("check").parentNode !== checkHost) { const had = document.activeElement === $("check"); checkHost.prepend($("check")); if (had) $("check").focus(); }
  if (state.busy && !state.check) {
    box.dataset.s = "all"; title.textContent = "Checking your mods…"; sub.textContent = "Checking doesn't change your mods or playsets.";
  } else if (!state.check) {
    delete box.dataset.s;
    if (state.noWorkshop) {
      title.textContent = "Choose your workshop folder";
      sub.textContent = "It couldn't be found automatically. Open Settings and use Browse to choose it.";
    } else {
      title.textContent = "Ready when you are";
      sub.replaceChildren("Press ", el("b", { text: "Check mods" }), " to see the status of every mod. Nothing changes until you choose to update something.");
      if (state.gen) sub.replaceChildren("Your folders changed. Press ", el("b", { text: "Check mods" }), " to look again.");
    }
  } else if (fixN || orphanN) {
    box.dataset.s = "fix";
    const parts = [];
    if (fixN) parts.push(`${fixN} launcher file${fixN === 1 ? "" : "s"} to ${c.outdated ? (c.missing ? "create or update" : "update") : "create"}`);
    if (orphanN) parts.push(`${orphanN} orphaned file${orphanN === 1 ? "" : "s"}`);
    title.textContent = parts.join(" · ");
    const what = [];
    if (c.missing) what.push(`${c.missing} to create`);
    if (c.outdated) what.push(`${c.outdated} to update`);
    sub.textContent = (what.length ? what.join(", ") + ". " : "") + "Backed up first; undo any time in History.";
    sub.title = fixN ? "The mods are already downloaded; only the small file the launcher reads for each is missing or behind." : "";
  } else {
    box.dataset.s = problems ? "error" : "ok";
    title.textContent = problems ? `Nothing to update, but ${problems} mod${problems === 1 ? "" : "s"} need${problems === 1 ? "s" : ""} a look` : "All good";
    sub.textContent = problems ? "\"Show them\" lists the mods that need a look." : "Every downloaded mod has an up-to-date file for the launcher.";
  }
}

function render() { renderList(); renderSummary(); }

