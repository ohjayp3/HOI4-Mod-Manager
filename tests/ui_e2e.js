// End-to-end test of the app window (ui/index.html + hoi4_ugc_app.pyw) in Chromium.
// Optional, for developers: needs Node.js and Playwright (npm i playwright).
//   node tests/ui_e2e.js            (uses "python3"; set PYTHON=... to change)
"use strict";
const { chromium } = require("playwright");
const { spawn, execFileSync } = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const PYTHON = process.env.PYTHON || "python3";
let failures = 0;
function ok(cond, name) { console.log(`${cond ? "PASS" : "FAIL"}  ${name}`); if (!cond) failures++; }

function makeData() {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "hoi4-e2e-"));
  const ws = path.join(base, "steamapps", "workshop", "content", "394360");
  const md = path.join(base, "Documents", "Paradox Interactive", "Hearts of Iron IV", "mod");
  fs.mkdirSync(ws, { recursive: true }); fs.mkdirSync(md, { recursive: true });
  const mod = (id, name) => { fs.mkdirSync(path.join(ws, id)); fs.writeFileSync(path.join(ws, id, "descriptor.mod"), `name="${name}"\n`); };
  mod("100", "Alpha Mod"); mod("200", "Beta <b>Mod</b>"); mod("300", "Gamma Mod");
  execFileSync(PYTHON, ["-c", `import sys; sys.path.insert(0, ${JSON.stringify(ROOT)}); import hoi4_ugc as c, pathlib as p
ws = p.Path(${JSON.stringify(ws)}); md = p.Path(${JSON.stringify(md)})
(md / "ugc_300.mod").write_text(c.build_ugc_descriptor(ws / "300", "300"))`]);
  fs.writeFileSync(path.join(md, "ugc_900.mod"), `name="Gone Mod"\npath="${ws.replace(/\\/g, "/")}/900"\n`);
  return { base, ws, md };
}

function startServer(ws, md) {
  return new Promise((resolve, reject) => {
    const proc = spawn(PYTHON, [path.join(ROOT, "hoi4_ugc_app.pyw"), "--no-window", "--workshop-dir", ws, "--mod-dir", md]);
    proc.stdout.once("data", (d) => resolve({ proc, url: d.toString().trim() }));
    proc.on("error", reject);
  });
}

(async () => {
  const { base, ws, md } = makeData();
  const { proc, url } = await startServer(ws, md);
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1180, height: 860 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  // Expected 4xx answers (tested on purpose) are logged by Chromium as "Failed to load resource".
  page.on("console", (m) => { if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) errors.push(m.text()); });
  try {
    await page.goto(url);
    await page.waitForFunction(() => document.getElementById("moddir").value !== "");
    ok(await page.inputValue("#workshop") === ws, "workshop folder filled in");
    ok(await page.isVisible(".empty .orb"), "empty state before checking");

    await page.keyboard.press("Enter").catch(() => {});
    await page.click("#check");
    await page.waitForSelector(".mod");
    ok(await page.locator(".mod").count() === 4, "four rows after check");
    ok(await page.locator('.tile[data-s="fix"] .num').innerText() === "2", "need-fixing tile shows 2");
    ok(await page.locator(".mod .name", { hasText: "Beta <b>Mod</b>" }).count() === 1, "mod names are shown as text, not HTML");
    ok(await page.isVisible("#dock.show"), "action dock visible");
    ok((await page.innerText("#fix")).includes("Fix 2 mods"), "fix button counts mods");

    await page.click('.tile[data-s="orphan"]');
    ok(await page.locator(".mod").count() === 1, "orphan tile filters the list");
    await page.click('.tile[data-s="orphan"]');
    await page.fill("#search", "gamma");
    ok(await page.locator(".mod").count() === 1, "search filters the list");
    await page.fill("#search", "");

    await page.click('.mod[data-s="missing"] > button');
    ok(await page.isVisible('.mod.open .more'), "row expands to show details");

    await page.click("#prune");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("Gone Mod"), "prune sheet lists the orphaned mod");
    await page.keyboard.press("Escape");
    ok(!(await page.isVisible("#scrim.show")), "Escape closes the sheet");
    ok(fs.existsSync(path.join(md, "ugc_900.mod")), "cancelled prune removes nothing");

    await page.click("#fix");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-title")) === "All done", "fix shows the result sheet");
    ok(fs.existsSync(path.join(md, "ugc_100.mod")) && fs.existsSync(path.join(md, "ugc_200.mod")), "files were created");
    await page.click("#sheet-buttons .primary");
    ok(await page.locator('.tile[data-s="ok"] .num').innerText() === "3", "list refreshed after fixing");

    await page.click("#prune");
    await page.click("#sheet-buttons .primary");
    await page.waitForFunction(() => document.getElementById("sheet-title").textContent === "All done");
    ok(!fs.existsSync(path.join(md, "ugc_900.mod")), "confirmed prune removes the orphan");
    ok(fs.readdirSync(path.join(md, "ugc_backups")).length >= 1, "backup folder created");
    await page.click("#sheet-buttons .primary");

    await page.fill("#moddir", path.join(base, "elsewhere", "mod"));
    ok(!(await page.isVisible("#dock.show")), "changing a folder clears the results");
    await page.click("#check");
    await page.waitForSelector(".mod");
    await page.click("#fix");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-title")).includes("Create your mod folder"), "asks before creating a missing mod folder");
    await page.click("#sheet-buttons .btn:not(.primary)");
    ok(!fs.existsSync(path.join(base, "elsewhere")), "declining creates nothing");

    await page.fill("#moddir", "relative\\path");
    await page.click("#check");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("full path"), "relative path gives a clear message");
    await page.click("#sheet-buttons .primary");

    await page.setViewportSize({ width: 390, height: 800 });
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    ok(!overflow, "no sideways scrolling on a narrow window");

    const res = await page.evaluate(async () => (await fetch("/api/state", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).status);
    ok(res === 403, "requests without the token are refused");
    ok(errors.length === 0, "no errors in the page" + (errors.length ? ": " + errors.join(" | ") : ""));
  } finally {
    await browser.close();
    proc.kill();
    fs.rmSync(base, { recursive: true, force: true });
  }
  console.log(failures ? `\n${failures} check(s) failed` : "\nAll UI checks passed");
  process.exit(failures ? 1 : 0);
})();
