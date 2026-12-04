/* ---------- small UI helpers ---------- */
function log(text) {
  if (!text) return;
  const stamp = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  const pre = $("log");
  pre.textContent += text.split("\n").filter(Boolean).map((l) => `${stamp}  ${l}`).join("\n") + "\n";
  pre.scrollTop = pre.scrollHeight;
}
function toast(message, kind = "all") {
  const t = el("div", { class: "toast glass", "data-s": kind }, el("span", { class: "dot" }), el("div", { text: message }));
  $("toasts").append(t);
  setTimeout(() => { t.style.transition = "opacity .4s, transform .4s"; t.style.opacity = "0"; t.style.transform = "translateX(20px)"; }, 4200);
  setTimeout(() => t.remove(), 4700);
}
function setLoading(button, on, label) {
  button.classList.toggle("loading", on);
  if (label) button.querySelector(".label").textContent = label;
}
function workshopDirs() { return $("workshop").value.split("|").map((s) => s.trim()).filter(Boolean); }
function modDir() { return $("moddir").value.trim(); }
function gameDir() { return $("gamedir").value.trim(); }

let lastFocus = null;
function sheet({ title, body, icon = "info", tone = "all", buttons }) {
  return new Promise((resolve) => {
    lastFocus = document.activeElement;
    $("sheet-title").textContent = title;
    const iconBox = $("sheet-icon"); iconBox.replaceChildren(svg(icon)); iconBox.dataset.s = tone;
    $("sheet-body").replaceChildren(...[].concat(body).filter(Boolean));  // (an empty entry would otherwise be written as the text "null")
    const close = (value) => {
      $("scrim").classList.remove("show");
      document.removeEventListener("keydown", onKey);
      document.querySelector("main").inert = false;
      resolve(value);
      // Return focus where it was, or to Check mods if that button is now disabled/hidden.
      setTimeout(() => {
        const usable = (e) => e && e.isConnected && !e.disabled && e.offsetParent !== null;
        // Back where it was; else the selected tab (always visible, unlike buttons in other tabs).
        const target = usable(lastFocus) ? lastFocus : document.querySelector('.tab[aria-selected="true"]');
        target.focus();
      }, 0);
    };
    const onKey = (e) => {
      if (e.key === "Escape") close(false);
      if (e.key === "Tab") { // keep focus inside the sheet
        const f = [...$("sheet").querySelectorAll("button")];
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    $("sheet-buttons").replaceChildren(...buttons.map((b) =>
      el("button", { class: `btn ${b.kind || ""}`, type: "button", text: b.text, onclick: () => close(b.value) })));
    $("scrim").classList.add("show");
    document.querySelector("main").inert = true;
    document.addEventListener("keydown", onKey);
    const primary = $("sheet-buttons").querySelector(".primary") || $("sheet-buttons").lastChild;
    primary.focus();
  });
}
function errorSheet(err) {
  return sheet({ title: "Something needs your attention", icon: "warn", tone: "error",
    body: el("p", { text: err.message || String(err) }), buttons: [{ text: "OK", kind: "primary", value: true }] });
}

