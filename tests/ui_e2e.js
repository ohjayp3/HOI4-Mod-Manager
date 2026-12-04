// End-to-end test of the app window (ui/index.html + hoi4_ugc_app.pyw) in Chromium.
// Optional, for developers: needs Node.js and Playwright (npm i playwright).
//   node tests/ui_e2e.js            (uses "python3"; set PYTHON=... to change)
// Environment:
//   APP=path\to\HOI4ModManager.exe   test a built app instead of the script
//   PW_CHANNEL=msedge                      use the installed Microsoft Edge instead of Playwright's Chromium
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
  const mod = (id, name, ver) => { fs.mkdirSync(path.join(ws, id)); fs.writeFileSync(path.join(ws, id, "descriptor.mod"), `name="${name}"\n` + (ver ? `supported_version="${ver}"\n` : "")); };
  mod("100", "Alpha Mod", "1.14.*"); mod("200", "Beta <b>Mod</b>", "1.13.*"); mod("300", "Gamma Mod");
  // A picture for Alpha, a bigger file for Beta, and one game file that Alpha and Gamma both change.
  fs.writeFileSync(path.join(ws, "100", "thumbnail.png"), Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==", "base64"));
  fs.mkdirSync(path.join(ws, "200", "gfx"), { recursive: true });
  fs.writeFileSync(path.join(ws, "200", "gfx", "big.dds"), Buffer.alloc(300000));
  for (const id of ["100", "300"]) {
    fs.mkdirSync(path.join(ws, id, "common", "ideas"), { recursive: true });
    fs.writeFileSync(path.join(ws, id, "common", "ideas", "shared.txt"), id);
  }
  // Steam's own record of installed workshop items: Alpha was installed yesterday.
  fs.writeFileSync(path.join(base, "steamapps", "workshop", "appworkshop_394360.acf"),
    `"AppWorkshop"\n{\n\t"WorkshopItemsInstalled"\n\t{\n\t\t"100"\n\t\t{\n\t\t\t"timeupdated"\t\t"${Math.floor(Date.now() / 1000) - 86400}"\n\t\t}\n\t}\n}\n`);
  // The installed game, in the same Steam library, reports version 1.14.8.
  const game = path.join(base, "steamapps", "common", "Hearts of Iron IV");
  fs.mkdirSync(game, { recursive: true });
  fs.writeFileSync(path.join(game, "launcher-settings.json"), JSON.stringify({ gameId: "hoi4", rawVersion: "v1.14.8", version: "v1.14.8.0 (Avalon)", distPlatform: "steam" }));
  execFileSync(PYTHON, ["-c", `import sys; sys.path.insert(0, ${JSON.stringify(ROOT)}); import hoi4_ugc as c, pathlib as p
ws = p.Path(${JSON.stringify(ws)}); md = p.Path(${JSON.stringify(md)})
(md / "ugc_300.mod").write_text(c.build_ugc_descriptor(ws / "300", "300"))`]);
  fs.writeFileSync(path.join(md, "ugc_900.mod"), `name="Gone Mod"\npath="${ws.replace(/\\/g, "/")}/900"\n`);
  // The Paradox launcher's playsets: Alpha on, Gamma off, and one mod that isn't downloaded.
  execFileSync(PYTHON, ["-c", `import sys; sys.path.insert(0, ${JSON.stringify(path.join(ROOT, "tests"))}); from launcher_db import make_launcher_db
make_launcher_db(${JSON.stringify(path.dirname(md))}, [("Other", False, [("mod/ugc_200.mod", True), ("mod/ugc_100.mod", False), ("mod/ugc_777.mod", True)]),
                  ("My Playset", True, [("mod/ugc_100.mod", True), ("mod/ugc_300.mod", False), ("mod/ugc_555.mod", True)])],
                 {"mod/ugc_100.mod": "Alpha Mod", "mod/ugc_200.mod": "Beta Mod", "mod/ugc_300.mod": "Gamma Mod",
                  "mod/ugc_555.mod": "Missing Mod", "mod/ugc_777.mod": "Other Missing Mod"})`]);
  return { base, ws, md, game };
}

// A packaged .exe runs as a launcher plus the real app, so stop the whole process tree.
function stopApp(proc) {
  if (proc.exitCode !== null) return;
  if (process.platform === "win32") {
    try { execFileSync("taskkill", ["/F", "/T", "/PID", String(proc.pid)], { stdio: "ignore" }); } catch (e) { /* already gone */ }
  } else {
    proc.kill();
  }
}

// Plays Steam's and GitHub's part for the optional online checks: mods 100 and 300 have a newer
// version on the Workshop, and version 99.0 of the checker is out.
function startFakeApis() {
  const http = require("http");
  const asked = [];
  const server = http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => { body += c; });
    req.on("end", () => {
      asked.push({ url: req.url, body });
      res.setHeader("Content-Type", "application/json");
      if (req.url.startsWith("/github")) {
        res.end(JSON.stringify({ tag_name: "v99.0", html_url: "https://github.com/ohjayp3/HOI4-Mod-Manager/releases/tag/v99.0" }));
        return;
      }
      const ids = [...new URLSearchParams(body).entries()].filter(([k]) => k.startsWith("publishedfileids")).map(([, v]) => v);
      const now = Math.floor(Date.now() / 1000);
      res.end(JSON.stringify({ response: { publishedfiledetails: ids.map((id) => ({
        publishedfileid: id, result: 1, time_updated: id === "100" || id === "300" ? now + 3600 : 1000000 })) } }));
    });
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve({ server, asked, base: `http://127.0.0.1:${server.address().port}` })));
}

function startServer(ws, md, base, env = {}) {
  const urlFile = path.join(base, "url.txt");
  const cmd = process.env.APP ? [process.env.APP] : [PYTHON, path.join(ROOT, "hoi4_ugc_app.pyw")];
  const proc = spawn(cmd[0], [...cmd.slice(1), "--no-window", "--workshop-dir", ws, "--mod-dir", md, "--url-file", urlFile],
    { stdio: "ignore", env: { ...process.env, ...env } });
  return new Promise((resolve, reject) => {
    let poll = null;
    proc.on("error", (e) => { clearInterval(poll); reject(e); });
    const started = Date.now();
    poll = setInterval(() => {
      const url = fs.existsSync(urlFile) ? fs.readFileSync(urlFile, "utf8").trim() : "";
      if (url) { clearInterval(poll); resolve({ proc, url }); }
      else if (Date.now() - started > 30000) { clearInterval(poll); reject(new Error("app did not start")); }
    }, 100);
  });
}

(async () => {
  const { base, ws, md, game } = makeData();
  const fakes = await startFakeApis();
  const { proc, url } = await startServer(ws, md, base, {
    HOI4_CHECKER_STEAM_API: `${fakes.base}/steam/`, HOI4_CHECKER_GITHUB_API: `${fakes.base}/github/`, HOI4_CHECKER_VERSION: "1.1" });
  const browser = await chromium.launch(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL } : {});
  console.log(`Browser: ${browser.version()}${process.env.APP ? `, app: ${process.env.APP}` : ""}`);
  const page = await browser.newPage({ viewport: { width: 1180, height: 860 } });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  // Expected 4xx answers (tested on purpose) are logged by Chromium as "Failed to load resource".
  page.on("console", (m) => { if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) errors.push(m.text()); });
  try {
    // Small helpers for the tabbed window.
    const tab = (name) => page.click(`#tab-${name}`);
    const fillFolder = async (id, value) => { await tab("settings"); await page.fill(id, value); };
    const checkMods = async () => { await tab("mods"); await page.click("#check"); };
    const chip = (key) => `.chip[data-filter="${key}"]`;
    const openMore = async () => { if (await page.locator("#more-filters[aria-expanded='false']").count()) await page.click("#more-filters"); };  // the rarer filters sit behind "More filters"
    const clickChip = async (key) => { if (!(await page.isVisible(chip(key)))) await openMore(); await page.click(chip(key)); };
    const chipCount = async (key) => { if (!(await page.locator(chip(key)).count())) return 0; if (!(await page.isVisible(chip(key)))) await openMore(); return Number(await page.innerText(`${chip(key)} .n`)); };
    const rowOf = (name) => `.mod:has(.name:text-is(${JSON.stringify(name)}))`;
    const flag = (name, kind) => kind === "version" ? `${rowOf(name)} .badges .note` : `${rowOf(name)} .flag[data-flag="${kind}"]`;  // (the other-version warning is a quiet note now)

    await page.goto(url);
    ok(new URL(page.url()).search === "", "one-time start-up code is removed from the address");
    await page.waitForFunction(() => document.getElementById("moddir").value !== "");
    ok(await page.inputValue("#workshop") === ws, "workshop folder filled in");
    // Checking only reads, so it starts by itself; fixing waits for the user.
    const autoChecked = await page.waitForSelector(".mod", { timeout: 15000 }).then(() => true, () => false);
    ok(autoChecked && (await page.innerText("#summary-title")).includes("launcher file"), "mods are checked as soon as the window opens");
    ok(!fs.existsSync(path.join(md, "ugc_100.mod")) && fs.existsSync(path.join(md, "ugc_900.mod")), "the automatic check changes nothing");
    ok(await page.isVisible("#fix") && (await page.innerText("#check")).includes("Check again"), "fixing still waits for you");
    ok(await page.isVisible("#panel-mods") && await page.isHidden("#panel-settings") && await page.isHidden("#panel-history"), "Mods tab shown first");
    ok(!(await page.isVisible("#local-tip")), "offline explanation hidden until asked for");
    await page.hover(".local-chip");
    await page.waitForTimeout(250);
    ok(await page.isVisible("#local-tip") && (await page.innerText("#local-tip")).includes("internet"), "hovering the offline label explains it");
    await page.mouse.move(5, 500);
    // Tabs work with the keyboard too.
    await page.focus("#tab-mods");
    await page.keyboard.press("ArrowRight");
    ok(await page.isVisible("#panel-mods") && await page.evaluate(() => document.activeElement.id) === "tab-playsets", "arrow keys move between tabs (Mods, Playsets, History, Settings)");
    await page.keyboard.press("ArrowRight");
    ok(await page.isVisible("#panel-history") && await page.evaluate(() => document.activeElement.id) === "tab-history", "...on to History");
    await page.keyboard.press("ArrowRight");
    ok(await page.isVisible("#panel-settings"), "Settings tab shows the settings");

    // "Keep the game launcher set to GOG": off by default, then on, then survives a game update.
    const settingsFile = path.join(game, "launcher-settings.json");
    const platform = () => JSON.parse(fs.readFileSync(settingsFile, "utf8")).distPlatform;
    ok(await page.isVisible("#launcher-row") && !(await page.isChecked("#keepgog")), "GOG option shown, off by default");
    ok(platform() === "steam", "launcher file untouched while the option is off");
    await page.click("label:has(#keepgog)");
    await page.waitForFunction(() => document.getElementById("launcher-status").textContent.includes("Set back"));
    ok(platform() === "gog", "turning the option on sets the launcher to gog");
    fs.writeFileSync(settingsFile, JSON.stringify({ gameId: "hoi4", rawVersion: "v1.14.8", distPlatform: "steam" }));  // a game update
    await page.click("#check-settings");
    await page.waitForSelector(".mod");
    ok(await page.isVisible("#panel-mods"), "Check mods with these folders goes to the Mods tab");
    ok(platform() === "gog", "after a game update, Check mods puts gog back");
    ok((await page.innerText("#toasts")).includes("reset the launcher"), "and says so");
    await checkMods();  // back to a fresh check for the steps below
    await page.waitForSelector(".mod");

    // A check answer that arrives after the folders changed must be ignored.
    await page.route("**/api/check", async (route) => { await new Promise((r) => setTimeout(r, 800)); await route.continue(); });
    await page.click("#check");
    await page.evaluate(() => { const i = document.getElementById("moddir"); i.readOnly = false; i.value += "x"; i.dispatchEvent(new Event("input")); });
    await page.waitForTimeout(1300);
    ok(await page.locator(".mod").count() === 0 && await page.isHidden("#list-card"), "late check answer for old folders is ignored");
    await page.unroute("**/api/check");
    await fillFolder("#moddir", md);

    // Without a workshop folder the summary points to Settings; typing one in updates it.
    await fillFolder("#workshop", "");
    await tab("mods");
    ok((await page.innerText("#summary-title")) === "Choose your workshop folder" && await page.isVisible("#go-settings"), "no workshop folder: summary points to Settings");
    await page.click("#go-settings");
    ok(await page.isVisible("#panel-settings") && await page.evaluate(() => document.activeElement.id) === "workshop", "Open Settings goes to the workshop folder box");
    await page.fill("#workshop", ws);
    await tab("mods");
    ok((await page.innerText("#summary-sub")).includes("folders changed") && await page.isHidden("#go-settings"), "summary updates once a folder is typed in");

    // Folders can be changed while a check runs; that check's answer is then dropped.
    await page.route("**/api/check", async (route) => { await new Promise((r) => setTimeout(r, 1000)); await route.continue(); });
    await page.click("#check");
    await tab("settings");
    ok(!(await page.getAttribute("#moddir", "readonly") !== null), "folder boxes can be edited during a check");
    await page.fill("#moddir", md + " ");
    await page.fill("#moddir", md);
    await page.waitForTimeout(1300);
    await tab("mods");
    ok(await page.isHidden("#list-card") && !(await page.isDisabled("#check")), "the old check's answer is dropped and Check mods can be pressed");
    await page.unroute("**/api/check");

    await tab("settings");
    await page.focus("#moddir");
    await page.keyboard.press("Enter");
    await page.waitForSelector(".mod");
    ok(await page.isVisible("#panel-mods"), "Enter in a folder box checks and shows the Mods tab");
    // The Mods tab: every downloaded mod, A to Z, with no switches.
    ok((await page.innerText(".big-title")).includes("All mods") && await page.isHidden("#playset-wrap"), "the Mods tab is titled All mods");
    ok(await page.locator(".mod").count() === 4, "four rows after check");
    ok(await page.locator("[data-switch]").count() === 0 && await page.locator(".rowswitch-cell").count() === 0, "no on/off switches in the all-mods list");
    ok((await page.locator(".mod .name").allInnerTexts()).join("|") === "Alpha Mod|Beta <b>Mod</b>|Gamma Mod|Gone Mod" && await page.locator(".ghead").count() === 0, "all mods are a plain A to Z list");
    ok(await page.locator(chip("on")).count() === 0, "no Turned on filter on the Mods tab");
    ok((await page.innerText("#summary-title")).includes("2 launcher files to create") && (await page.innerText("#summary-title")).includes("1 orphaned"), "summary says what needs doing");
    ok(await page.locator(".mod .name", { hasText: "Beta <b>Mod</b>" }).count() === 1, "mod names are shown as text, not HTML");
    ok(await page.isVisible("#fix") && await page.isVisible("#prune"), "fix and remove buttons shown");
    ok((await page.innerText("#game-chip")).includes("1.14.8"), "game version is shown");
    await page.waitForFunction(() => state.playsetInfo && state.playsetInfo.listings);
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("In playsets: Other (off), My Playset (on)"), "the details say which playsets a mod is in");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    await page.click(`${rowOf("Beta <b>Mod</b>")} > button`);
    ok((await page.innerText("#detail-panel")).includes("In playsets: Other (on)"), "...and its state in each");
    await page.click(`${rowOf("Beta <b>Mod</b>")} > button`);
    // The Playsets tab: the launcher's playsets, opening on the active one, in load order, with switches.
    await tab("playsets");
    await page.waitForSelector("#playset-wrap:not([hidden])");
    ok((await page.locator("#playset-select option:checked").innerText()) === "My Playset" && await page.isVisible("#active-tag"), "the Playsets tab opens on the active playset, tagged Active");
    ok(await page.locator(".mod").count() === 2, "the active playset shows only its own mods");
    ok((await page.innerText("#count")).includes("2 mods"), "the line under the title counts them");
    ok(await page.locator(".ghead").count() === 0 && (await page.locator(".mod .name").allInnerTexts()).join("|") === "Alpha Mod|Gamma Mod", "a playset opens in load order, without groups");
    await page.selectOption("#sort", "status");
    ok((await page.locator(".ghead").evaluateAll((els) => els.map((e) => e.firstChild.textContent))).join("|") === "Needs attention|In this playset", "sorted by status, problems are grouped first, under headings");
    ok(await page.locator(".group-list").count() === 2 && await page.locator(".group-list .mod").count() === 2, "each group is its own rounded list");
    await page.selectOption("#sort", "order");
    ok((await page.innerText("#outside-note")).includes("2 more need attention outside this playset"), "mods needing attention outside the playset are pointed out");
    await page.fill("#search", "beta");
    await page.waitForSelector("#empty:not([hidden])");
    ok((await page.innerText("#empty")).includes("1 downloaded mod outside this playset match"), "a search that only matches outside the playset says so");
    await page.click("#empty .btn");
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 1);
    ok(await page.getAttribute("#tab-mods", "aria-selected") === "true" && (await page.inputValue("#search")) === "beta" && await page.evaluate(() => document.activeElement.id === "tab-mods"), "and offers to search all mods (on the Mods tab, keeping the search and the keyboard place)");
    await page.fill("#search", "");
    await tab("playsets");
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 2);
    // The big title never makes the page wider than the window, even for a very long name, and it keeps its width across tabs.
    const wide = await page.evaluate(() => { const s = document.getElementById("playset-select"); s.options[s.selectedIndex].text = "A very long playset name ".repeat(5); fitTitleSelect(s); return document.documentElement.scrollWidth > innerWidth; });
    ok(wide === false, "a very long playset name doesn't make the page scroll sideways");
    await page.evaluate(() => { const s = document.getElementById("playset-select"); s.options[s.selectedIndex].text = "My Playset"; fitTitleSelect(s); });
    const w1 = await page.evaluate(() => document.getElementById("playset-select").getBoundingClientRect().width);
    await tab("settings"); await page.evaluate(() => renderList()); await tab("playsets");
    const w2 = await page.evaluate(() => document.getElementById("playset-select").getBoundingClientRect().width);
    ok(w1 > 60 && Math.abs(w1 - w2) < 2, "the title keeps its width when the list is redrawn on another tab");
    // The launcher's active playset, read without changing anything.
    const launcherDb = path.join(path.dirname(md), "launcher-v2.sqlite");
    const dbBefore = fs.readFileSync(launcherDb);
    ok((await page.locator("#playset-select option:checked").innerText()) === "My Playset"
      && (await page.locator("#playset-select optgroup[label='Active playset'] option").allInnerTexts()).join() === "My Playset"
      && (await page.locator("#playset-select optgroup[label='Other playsets'] option").allInnerTexts()).join() === "Other",
      "the Playset box lists the playsets, with the active one first");
    ok((await page.getAttribute("#playset-select", "title")).includes("launcher-v2.sqlite"), "the Playset box says which launcher database it uses");
    ok(await chipCount("on") === 1, "Turned on filter counts the mods switched on");
    // An On/Off switch on every row of a mod that's in the playset, readable without opening anything.
    const sw = (name) => `${rowOf(name)} [data-switch]`;
    ok(await page.getAttribute(sw("Alpha Mod"), "aria-checked") === "true" && (await page.innerText(sw("Alpha Mod"))) === "On", "a mod that's on shows an On switch in the list");
    ok(await page.getAttribute(sw("Gamma Mod"), "aria-checked") === "false" && (await page.innerText(sw("Gamma Mod"))) === "Off", "a mod that's off shows an Off switch");
    ok(await chipCount("off") === 1, "Turned off filter counts the mods switched off");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes('In your playset "My Playset", but turned off'), "a mod that's off says so");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok((await page.innerText("#playset-note")).includes("Missing Mod"), "playset mods that aren't downloaded are listed");
    await page.click(chip("on"));
    ok(await page.locator(".mod").count() === 1, "Turned on filter shows only those mods");
    await page.click(chip("on"));
    // Launcher health (Settings): the check only reads and lists what it found.
    ok(await page.isHidden("#launcher-notice"), "no launcher-update chip when nothing failed");
    await tab("settings");
    ok(await page.isHidden("#bar-search"), "the search belongs to the Mods tab only");
    await page.click("#health-check");
    await page.waitForFunction(() => document.querySelectorAll("#health-list li").length >= 3);
    const healthText = await page.innerText("#health-list");
    ok(healthText.includes("Launcher database") && healthText.includes("launcher-v2.sqlite") && healthText.includes("Paradox launcher"), "the launcher health check lists what it found");
    ok(await page.isVisible("#health-copy"), "details can be copied");
    // The chip that appears when the launcher's own update failed (the answer is faked here), and where it leads.
    await page.route("**/api/launcher-health", async (route) => {
      const real = await route.fetch(); const body = await real.json();
      await route.fulfill({ response: real, json: { ...body, updateProblem: "The Paradox launcher couldn't update itself." } });
    });
    await page.click("#health-check");
    await page.waitForSelector("#launcher-notice:not([hidden])");
    await page.unroute("**/api/launcher-health");
    await tab("playsets");
    ok((await page.innerText("#launcher-notice")).includes("Launcher update failed") && (await page.getAttribute("#launcher-notice", "title")).includes("steam_api64"), "a failed launcher update shows a chip with the explanation");
    await page.click("#launcher-notice");
    ok(await page.isVisible("#panel-settings") && await page.isVisible("#health-check"), "the chip leads to the launcher health card");
    await tab("playsets");
    // The Playset box: look at another playset, then back.
    await page.selectOption("#playset-select", { label: "Other" });
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 2);
    ok((await page.locator(".mod .name").allInnerTexts()).sort().join("|") === ["Alpha Mod", "Beta <b>Mod</b>"].join("|"), "picking a playset shows only its mods");
    ok(await page.locator("[data-switch]").count() === 2, "another playset's mods have switches too");
    ok((await page.innerText(`${rowOf("Beta <b>Mod</b>")} [data-switch] .label`)) === "On" && (await page.innerText(`${rowOf("Alpha Mod")} [data-switch] .label`)) === "Off", "their On/Off state is that playset's own");
    ok((await page.innerText("#playset-view-note")).includes("isn't your active playset") && (await page.innerText("#playset-note")).includes("Other Missing Mod"), "it says it isn't the active one, and lists its mods that aren't downloaded");
    ok(await chipCount("all") === 2 && await chipCount("on") === 1 && await chipCount("off") === 1, "the filter counts are for that playset");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("not your active one"), "the details name the playset too");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok(Buffer.compare(dbBefore, fs.readFileSync(launcherDb)) === 0, "just looking at another playset leaves the launcher's database untouched");
    // Switch a mod in that other playset: only that playset changes.
    const stateOf = (playset, file) => execFileSync(PYTHON, ["-c", `import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print(c.execute("SELECT pm.enabled FROM playsets_mods pm JOIN mods m ON m.id = pm.modId JOIN playsets p ON p.id = pm.playsetId"
                " WHERE p.name = ? AND m.gameRegistryId = ?", (sys.argv[2], "mod/" + sys.argv[3])).fetchall())`, launcherDb, playset, file]).toString().trim();
    await page.click(sw("Alpha Mod"));
    await page.waitForFunction(() => document.getElementById("toasts").textContent.includes("once you make that playset active"));
    ok(stateOf("Other", "ugc_100.mod") === "[(1,)]" && stateOf("My Playset", "ugc_100.mod") === "[(1,)]", "switching in another playset changes only that playset");
    await page.waitForFunction(() => document.querySelector('[data-switch="100"]') && document.querySelector('[data-switch="100"]').getAttribute("aria-checked") === "true" && !document.querySelector("[data-switch][aria-disabled]"));
    await page.click(sw("Alpha Mod"));  // and back
    await page.waitForFunction(() => document.querySelector('[data-switch="100"]').getAttribute("aria-checked") === "false" && !document.querySelector("[data-switch][aria-disabled]"));
    ok(stateOf("Other", "ugc_100.mod") === "[(0,)]", "and back again");
    await page.selectOption("#playset-select", { label: "My Playset" });
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 2);
    ok(await page.locator("[data-switch]").count() === 2 && await page.isHidden("#playset-view-note"), "the active playset: its mods, with working switches");
    // (the Mods tab shows every mod; the Playsets tab stays on the active playset)
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 2);
    // Turning a mod on in the playset (the launcher isn't running here), then undoing it from History.
    const enabledIn = (file) => execFileSync(PYTHON, ["-c", `import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
print(c.execute("SELECT pm.enabled FROM playsets_mods pm JOIN mods m ON m.id = pm.modId JOIN playsets p ON p.id = pm.playsetId"
                " WHERE p.isActive = 1 AND m.gameRegistryId = ?", ("mod/" + sys.argv[2],)).fetchall())`, launcherDb, file]).toString().trim();
    await page.focus(sw("Gamma Mod"));
    await page.keyboard.press("Space");  // the switch works from the keyboard
    await page.waitForFunction(() => document.getElementById("toasts").textContent.includes('"Gamma Mod" in "My Playset"'));  // (not an earlier toast about another mod)
    const focusedBack = await page.waitForFunction((id) => document.activeElement && document.activeElement.dataset && document.activeElement.dataset.switch === id,
      "300", { timeout: 5000 }).then(() => true, () => false);
    ok(focusedBack, "keyboard focus stays on the switch after it's used");
    ok(enabledIn("ugc_300.mod") === "[(1,)]", "Turn on in playset changes the launcher's database");
    await page.waitForFunction(() => document.querySelector('.chip[data-filter="on"] .n') && document.querySelector('.chip[data-filter="on"] .n').textContent === "2");
    ok(await page.getAttribute(sw("Gamma Mod"), "aria-checked") === "true", "the switch shows it turned on");
    await tab("history");
    await page.waitForSelector("[data-playset-undo]");
    ok((await page.innerText("#history-list")).includes("Gamma Mod: turned on"), "History lists the playset change");
    await page.click("[data-playset-undo]");
    await page.click("#sheet-buttons .primary");
    await page.waitForFunction(() => document.getElementById("toasts").textContent.includes("put back"));
    ok(enabledIn("ugc_300.mod") === "[(0,)]", "undo turns it off again");
    // The details panel: opens on a click, has the same switch, closes with Esc or its button.
    await tab("playsets");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok(await page.isVisible("#detail-panel") && await page.getAttribute(`${rowOf("Gamma Mod")} > button`, "aria-expanded") === "true", "clicking a mod opens the details panel");
    ok((await page.innerText("#detail-panel h3")) === "Gamma Mod" && await page.locator(`${rowOf("Gamma Mod")}.sel`).count() === 1, "the panel names the mod and the row is marked");
    await page.keyboard.press("Escape");
    ok(await page.isHidden("#detail-panel") && await page.evaluate(() => { const li = document.activeElement.closest("li.mod"); return !!li && li.dataset.key.startsWith("300"); }), "Escape closes the panel and returns to the row");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok(await page.getAttribute("#detail-panel [data-panel-switch]", "aria-checked") === "false", "the panel has the same On/Off switch");
    await page.waitForFunction(() => !document.querySelector("[data-switch][aria-disabled]"));
    await page.focus("#detail-panel [data-panel-switch]");
    await page.keyboard.press("Space");
    await page.waitForFunction(() => document.querySelector("#detail-panel [data-panel-switch]") && document.querySelector("#detail-panel [data-panel-switch]").getAttribute("aria-checked") === "true" && !document.querySelector("[data-panel-switch][aria-disabled]"), null, { timeout: 15000 });
    ok(enabledIn("ugc_300.mod") === "[(1,)]" && await page.getAttribute(sw("Gamma Mod"), "aria-checked") === "true", "the panel's switch changes the playset, and the list follows");
    ok(await page.evaluate(() => document.activeElement && document.activeElement.hasAttribute("data-panel-switch")), "keyboard focus stays on the panel's switch");
    await page.keyboard.press("Space");  // and back off
    await page.waitForFunction(() => document.querySelector("#detail-panel [data-panel-switch]").getAttribute("aria-checked") === "false" && !document.querySelector("[data-panel-switch][aria-disabled]"), null, { timeout: 15000 });
    ok(enabledIn("ugc_300.mod") === "[(0,)]", "and back again");
    await page.click("#detail-close");
    ok(await page.isHidden("#detail-panel"), "the close button closes it");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    await tab("history");
    ok(await page.isHidden("#detail-panel"), "the panel belongs to the Mods tab");
    await tab("playsets");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    // Details panel: keyboard, other tabs, filters, redraws.
    await tab("playsets");
    const appMargin = () => page.evaluate(() => getComputedStyle(document.querySelector(".app")).marginRight);
    const marginClosed = await appMargin();
    await page.focus(`${rowOf("Gamma Mod")} > button`);
    await page.keyboard.press("Enter");
    ok(await page.evaluate(() => document.activeElement && document.activeElement.id === "detail-title"), "opening a row with the keyboard moves focus into the panel");
    await page.focus("#detail-close");
    await page.evaluate(() => renderList());  // a redraw from a background answer
    ok(await page.evaluate(() => document.activeElement && document.activeElement.id === "detail-close"), "a redraw doesn't drop keyboard focus inside the panel");
    await tab("settings");
    const marginOther = await appMargin();
    await tab("playsets");
    await page.keyboard.press("Escape");
    ok(await page.isHidden("#detail-panel"), "Esc closes the panel");
    ok(marginOther === marginClosed, "an open panel doesn't shift the page on the other tabs");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    await tab("settings");
    await page.keyboard.press("Escape");
    await tab("playsets");
    ok(await page.isVisible("#detail-panel"), "Esc on another tab doesn't close the panel");
    await page.focus("#search");
    await page.keyboard.press("Escape");
    ok(await page.isVisible("#detail-panel"), "Esc in the search box doesn't close the panel");
    const shownBefore = await page.locator(".mod").count();
    await page.fill("#search", "alpha");
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 1);
    ok(await page.isHidden("#detail-panel"), "a mod that a search hides doesn't keep its panel open");
    await page.fill("#search", "");
    await page.waitForFunction((n) => document.querySelectorAll(".mod").length === n, shownBefore);
    // Step 5: More filters, load-order sort, search box, keyboard.
    const viewBefore = await page.inputValue("#playset-select");
    await page.selectOption("#playset-select", { label: "My Playset" });
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 2);
    ok((await page.getAttribute("#search", "placeholder")) === "Search in My Playset" && (await page.getAttribute("#search", "aria-label")) === "Search in My Playset", "the search box names the playset it searches, and is announced the same way");
    await page.evaluate(() => document.activeElement && document.activeElement.blur());
    await page.keyboard.press("/");
    ok(await page.evaluate(() => document.activeElement && document.activeElement.id === "search"), "the / key jumps to the search box");
    await page.keyboard.press("Escape");
    await page.evaluate(() => document.activeElement && document.activeElement.blur());
    await tab("mods");  // (the rarer filters are mostly there: a playset only counts conflicts between its own turned-on mods)
    ok(await page.locator("#more-filters").count() === 1, "the rarer filters sit behind a More filters button");
    const expandedBefore = await page.getAttribute("#more-filters", "aria-expanded");
    await page.click("#more-filters");
    ok((await page.getAttribute("#more-filters", "aria-expanded")) !== expandedBefore, "More filters opens and closes");
    await page.click("#more-filters");
    // With a hidden filter active, the toggle switches it off instead of doing nothing.
    await openMore();
    if (await page.locator(chip("version")).count()) {
      await page.click(chip("version"));
      await page.click("#more-filters");
      ok((await page.getAttribute(chip("all"), "aria-pressed")) === "true", "'Fewer filters' also switches off an active hidden filter");
    }
    await page.focus("#more-filters");
    await page.keyboard.press("Enter");
    ok(await page.evaluate(() => document.activeElement && document.activeElement.id === "more-filters"), "keyboard focus stays on the More filters button");
    await page.keyboard.press("Enter");
    await tab("playsets");
    await page.selectOption("#sort", "order");
    ok((await page.locator(".mod .name").allInnerTexts()).join("|") === "Alpha Mod|Gamma Mod" && await page.locator(".ghead").count() === 0, "Sort by load order lists the mods in that order, without the problem group");
    await page.selectOption("#sort", "status");
    await page.focus(`${rowOf("Alpha Mod")} > button`);
    await page.keyboard.press("Enter");  // opens the panel (focus moves into it)
    await page.focus(`${rowOf("Alpha Mod")} > button`);
    await page.keyboard.press("ArrowDown");
    ok((await page.innerText("#detail-panel h3")) === "Gamma Mod" && await page.evaluate(() => { const li = document.activeElement.closest("li.mod"); return !!li && li.dataset.key.startsWith("300"); }), "arrow keys move to the next mod and the open details follow");
    await page.keyboard.press("ArrowUp");
    ok((await page.innerText("#detail-panel h3")) === "Alpha Mod", "and back up again");
    await page.keyboard.press("Control+End");
    ok(await page.evaluate(() => { const li = document.activeElement.closest("li.mod"); return !!li && li.dataset.key.startsWith("100"); }), "Ctrl+End on a row isn't taken over by the list");
    await page.keyboard.press("Escape");
    ok(await page.isHidden("#detail-panel"), "Esc closes the panel");
    ok(await page.evaluate(() => { const o = document.querySelector('#sort option[value="order"]'); return !o.disabled && !o.hidden; }), "Load order can be chosen while a playset is shown");
    await page.selectOption("#playset-select", viewBefore);
    await page.waitForFunction(() => document.querySelectorAll(".mod").length > 0);
    // Conflicts follow the playset: a mod that isn't loaded there can't conflict with it.
    await page.waitForFunction(() => state.details && state.details.mods["100"]);
    await page.evaluate(() => { state.details.mods["100"].conflicts.push({ id: "200", name: "Beta Elsewhere", files: 1, examples: ["common/x/y.txt"], replaced: [], replacing: [], intended: false }); renderList(); });
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok(!(await page.innerText("#detail-panel")).includes("Beta Elsewhere") && !(await page.innerText("#detail-panel")).includes("null"), "in a playset, a conflict with a mod that isn't in it is not shown (and the panel has no stray text)");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    await tab("mods");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("Beta Elsewhere"), "while the Mods tab compares all downloaded mods");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    await page.evaluate(() => { state.details.mods["100"].conflicts.pop(); });
    await tab("playsets");
    // No stray "null" text in the empty list message or in dialogs.
    await page.fill("#search", "zzz-no-match");
    await page.waitForSelector("#empty:not([hidden])");
    ok(!(await page.innerText("#empty")).includes("null"), "the empty-search message has no stray text");
    await page.fill("#search", "");
    await page.waitForFunction(() => document.querySelectorAll(".mod").length > 0);
    // Each tab has its own default order, and the Playsets tab says so when there is nothing to show.
    ok((await page.inputValue("#sort")) === "status", "the Playsets tab remembers the order picked there (it opened in load order)");
    await tab("mods");
    ok((await page.inputValue("#sort")) === "name", "the Mods tab keeps its own order, A to Z");
    await tab("playsets");
    await page.evaluate(() => { state.playset = null; state.playsetInfo = { found: false }; renderList(); });
    ok((await page.innerText("#empty")).includes("No playsets to show") && await page.locator(".mod").count() === 0, "without readable playsets, the Playsets tab explains why it is empty");
    ok(await chipCount("all") === 0 && await chipCount("attention") === 0, "and the filters don't count mods that aren't shown");
    // Playsets exist but none is marked active: the first one is shown.
    await page.route("**/api/playset", async (route) => {
      const real = await route.fetch(); const body = await real.json();
      await route.fulfill({ response: real, json: { ...body, playset: null, playsetId: null, listings: body.listings.map((l) => ({ ...l, active: false })) } });
    });
    await page.evaluate(() => loadPlayset());
    await page.waitForFunction(() => document.querySelectorAll("#playset-select option").length === 2 && document.querySelectorAll(".mod").length > 0);
    ok(await page.isVisible("#playset-wrap") && await page.isHidden("#active-tag"), "with no active playset the picker still works (nothing is tagged Active)");
    await page.unroute("**/api/playset");
    await page.evaluate(() => loadPlayset());
    await page.waitForFunction(() => document.querySelectorAll(".mod").length === 2);
    // Using a switch must not open the row, or pull the cursor away from where you went next.
    await tab("playsets");
    const notBusy = () => page.waitForFunction(() => document.querySelector("[data-switch]") && !document.querySelector("[data-switch][aria-disabled]"));
    const gammaIs = (on) => page.waitForFunction((v) => document.querySelector('[data-switch="300"]').getAttribute("aria-checked") === v, String(on), { timeout: 10000 });
    await notBusy();
    ok((await page.getAttribute(sw("Gamma Mod"), "aria-label")) === "Gamma Mod", "the switch is named after its mod");
    await page.click(`${rowOf("Gamma Mod")} > button`);  // open the row
    await page.click(sw("Gamma Mod"));  // turns Gamma on
    await gammaIs(true);
    ok(await page.locator(`${rowOf("Gamma Mod")}.sel`).count() === 1, "clicking a switch doesn't close the details");
    await page.click(`${rowOf("Gamma Mod")} > button`);  // close it again
    await notBusy();
    await page.route("**/api/playset/set", async (route) => { await new Promise((r) => setTimeout(r, 1500)); await route.continue(); });  // keeps the change busy for a while
    await page.focus(sw("Gamma Mod"));
    await page.keyboard.press("Space");  // turn Gamma off again, from the keyboard
    await page.waitForFunction(() => document.querySelector("[data-switch][aria-disabled]"));  // busy: greyed out in place
    await page.dispatchEvent(sw("Alpha Mod"), "click");  // a second click while busy (sent as is: the test tool would otherwise wait for it to be free)
    ok((await page.innerText("#toasts")).includes("Please wait"), "using a switch while another change runs says to wait");
    await page.focus("#search");
    await page.keyboard.type("gam");
    await gammaIs(false);  // the change finished and the list was redrawn
    await page.waitForTimeout(300);
    ok(await page.evaluate(() => document.activeElement.id) === "search" && (await page.inputValue("#search")) === "gam", "typing elsewhere isn't interrupted when the list refreshes");
    await page.unroute("**/api/playset/set");
    await page.fill("#search", "");
    ok(enabledIn("ugc_300.mod") === "[(0,)]" && enabledIn("ugc_100.mod") === "[(1,)]", "only Gamma changed: it's off again and Alpha is still on");
    await tab("playsets");
    await page.waitForFunction(() => document.querySelector('.chip[data-filter="on"] .n') && document.querySelector('.chip[data-filter="on"] .n').textContent === "1");
    await tab("mods");
    await page.waitForSelector(`${rowOf("Alpha Mod")} img.thumb`);
    const pictureLoaded = await page.waitForFunction(() => {
      const row = [...document.querySelectorAll(".mod")].find((r) => r.querySelector(".name").textContent === "Alpha Mod");
      const img = row && row.querySelector("img.thumb");
      return !!img && img.complete && img.naturalWidth > 0;
    }, null, { timeout: 5000 }).then(() => true, () => false);
    ok(pictureLoaded, "mod picture is shown");
    ok(await page.locator(`${rowOf("Gamma Mod")} .thumb.ph`).count() === 1, "mod without a picture gets a placeholder");
    ok((await page.innerText(`${rowOf("Beta <b>Mod</b>")} .meta`)).includes("KB"), "size is shown");
    await page.selectOption("#sort", "size");
    ok((await page.locator(".mod .name").first().innerText()).startsWith("Beta"), "sort by size puts the biggest first");
    await page.selectOption("#sort", "name");
    ok((await page.locator(".mod .name").first().innerText()) === "Alpha Mod", "sort by name");
    await page.selectOption("#sort", "status");
    await page.waitForSelector(chip("conflict"), { state: "attached" });
    ok(await chipCount("conflict") === 2, "conflicts counted");
    await clickChip("conflict");
    ok(await page.locator(".mod").count() === 2, "conflict filter shows only those mods");
    ok(await page.locator(".flag[data-flag='conflict']").count() === 2, "conflicting mods carry a small conflict icon");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("common/ideas/shared.txt"), "conflict details name the shared file");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    await clickChip("conflict");
    ok((await page.getAttribute("#gamedir", "placeholder")).startsWith("Found automatically"), "game folder box says where the game was found");
    ok(await page.locator(flag("Alpha Mod", "version")).count() === 0, "a mod that matches the game version gets no version note");
    ok(await page.locator(flag("Beta <b>Mod</b>", "version")).count() === 1, "older mod gets a quiet version note (1.13.* on 1.14.8)");
    ok((await page.getAttribute(flag("Beta <b>Mod</b>", "version"), "title")).includes("older game version"), "the note explains itself");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("matches your game"), "details say the version matches");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok(await chipCount("version") === 1, "mismatch count shown");
    await clickChip("version");
    ok(await page.locator(".mod").count() === 1, "version filter shows only mismatched mods");
    await clickChip("version");
    ok(await page.locator(".mod").count() === 4, "clicking the filter again shows all mods");
    ok((await page.innerText("#fix")).includes("Create 2 launcher files"), "update button counts files");
    // "Later" puts the bar away until the next check, with a way back.
    await page.click("#later");
    ok(await page.isHidden("#summary") && await page.isVisible("#bar-restore"), "Later hides the bar and leaves a link to bring it back");
    await page.click("#bar-restore");
    ok(await page.isVisible("#summary") && await page.isHidden("#bar-restore"), "the link brings the bar back");
    await page.click("#later");
    await page.click("#check");
    await page.waitForFunction(() => document.getElementById("check").textContent.includes("Check again") && !document.getElementById("check").disabled);
    ok(await page.isVisible("#summary"), "a new check brings the bar back");
    // Problems only (nothing to create, update or remove): the bar offers "Show them" and can be put away too.
    await page.route("**/api/check", async (route) => {
      const real = await route.fetch(); const body = await real.json();
      body.counts = { error: 1, ok: body.mods.length - 1 };
      body.mods = body.mods.map((m, i) => (i === 0 ? { ...m, status: "error", details: "Something couldn't be read." } : { ...m, status: "ok" }));
      await route.fulfill({ response: real, json: body });
    });
    await page.click("#check");
    await page.waitForFunction(() => document.getElementById("summary-title").textContent.includes("needs a look") || document.getElementById("summary-title").textContent.includes("need a look"));
    ok(await page.isVisible("#show-problems") && await page.isHidden("#fix") && await page.isVisible("#later"), "a bar with only problems has Show them and Later");
    await page.click("#show-problems");
    ok((await page.getAttribute(chip("attention"), "aria-pressed")) === "true", "Show them filters to the mods that need a look");
    await page.click("#later");
    ok(await page.isHidden("#summary") && (await page.innerText("#bar-restore")).includes("(1)"), "that bar can be put away, and says how much is waiting");
    await page.unroute("**/api/check");
    await page.click("#check");
    await page.waitForFunction(() => document.getElementById("check").textContent.includes("Check again") && !document.getElementById("check").disabled);
    await page.waitForSelector("#fix:not([hidden])");
    await page.click(chip("all"));

    await page.click(chip("attention"));
    ok(await page.locator(".mod").count() === 3, "Needs attention shows the missing and orphaned mods");
    await page.click(chip("all"));
    await page.fill("#search", "gamma");
    ok(await page.locator(".mod").count() === 1, "search filters the list");
    await page.fill("#search", "");

    await page.click('.mod[data-s="missing"] > button');
    ok(await page.isVisible("#detail-panel") && (await page.innerText("#detail-panel")).includes("File: ugc_"), "clicking a row opens the details panel");

    await page.click("#prune");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("Gone Mod"), "prune sheet lists the orphaned mod");
    ok(!(await page.innerText("#sheet-body")).includes("null"), "and the dialog has no stray text");
    ok(await page.evaluate(() => document.querySelector("main").inert), "page behind the sheet is inert");
    await page.keyboard.press("Escape");
    ok(!(await page.isVisible("#scrim.show")), "Escape closes the sheet");
    ok(fs.existsSync(path.join(md, "ugc_900.mod")), "cancelled prune removes nothing");

    await page.click("#fix");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-title")) === "All done", "fix shows the result sheet");
    ok(fs.existsSync(path.join(md, "ugc_100.mod")) && fs.existsSync(path.join(md, "ugc_200.mod")), "files were created");
    await page.click("#sheet-buttons .primary");
    ok(await page.locator('.mod[data-s="ok"]').count() === 3, "list refreshed after fixing");
    await page.waitForTimeout(50);
    ok(await page.evaluate(() => document.activeElement && !document.activeElement.disabled && document.activeElement !== document.body), "focus lands on a usable control after the sheet closes");

    // History & undo: the fix just made is listed and can be undone file by file or as a whole.
    await tab("history");
    await page.waitForSelector(".run");
    ok((await page.innerText(".run .what")).includes("2 created"), "history lists the run that created 2 files");
    await page.click('.run li:has-text("Alpha Mod") .btn');
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("will be removed"), "undo explains what will happen");
    await page.click("#sheet-buttons .primary");
    await page.waitForFunction(() => document.querySelectorAll(".run").length === 2);
    ok(!fs.existsSync(path.join(md, "ugc_100.mod")) && fs.existsSync(path.join(md, "ugc_200.mod")), "undoing one file removed only that file");
    await page.waitForFunction(() => state.check && !state.busy);
    ok(await page.locator(`${rowOf("Alpha Mod")}[data-s="missing"]`).count() === 1, "list re-checked after undo");
    await page.click('.run:nth-child(1) .run-head .btn');
    await page.click("#sheet-buttons .primary");
    await page.waitForFunction(() => document.querySelectorAll(".run").length === 3);
    ok(fs.existsSync(path.join(md, "ugc_100.mod")), "undoing the undo brings the file back");
    ok((await page.innerText("#log")).includes("restore"), "activity log is in the History tab");
    await fillFolder("#moddir", path.join(base, "elsewhere", "mod"));
    await tab("history");
    const followed = await page.waitForFunction(() => document.getElementById("history-list").textContent.includes("Nothing yet"),
      null, { timeout: 5000 }).then(() => true, () => false);
    ok(followed, "history follows the mod folder box");
    await fillFolder("#moddir", md);
    await tab("history");
    await page.waitForSelector(".run .btn:not([disabled])");
    await checkMods();
    await page.waitForSelector(".mod");

    await page.click("#prune");
    await page.click("#sheet-buttons .primary");
    await page.waitForFunction(() => document.getElementById("sheet-title").textContent === "All done");
    ok(!fs.existsSync(path.join(md, "ugc_900.mod")), "confirmed prune removes the orphan");
    ok(fs.readdirSync(path.join(md, "ugc_backups")).length >= 1, "backup folder created");
    await page.click("#sheet-buttons .primary");
    ok((await page.innerText("#summary-title")) === "All good", "summary says all good when nothing needs doing");
    ok(await page.isHidden("#summary") && await page.isVisible("#check"), "when all is well the bar is gone and Check again stays with the list");
    ok((await page.innerText("#all-good-live")).startsWith("All good"), "and the good news is still announced to screen readers");
    ok(await page.evaluate(() => document.getElementById("check").parentNode.id === "title-tools"), "Check again sits beside Sort once there is a list");
    await page.click(chip("attention"));
    ok((await page.innerText("#empty")).includes("Nothing needs attention"), "Needs attention says so when it's empty");
    await page.click(chip("all"));

    await fillFolder("#moddir", path.join(base, "elsewhere", "mod"));
    await tab("mods");
    ok(await page.isHidden("#list-card") && await page.isHidden("#fix"), "changing a folder clears the results");
    await page.click("#check");
    await page.waitForSelector(".mod");
    await page.click("#fix");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-title")).includes("Create your mod folder"), "asks before creating a missing mod folder");
    await page.click("#sheet-buttons .btn:not(.primary)");
    ok(!fs.existsSync(path.join(base, "elsewhere")), "declining creates nothing");

    await fillFolder("#moddir", "relative\\path");
    await checkMods();
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("full path"), "relative path gives a clear message");
    await page.click("#sheet-buttons .primary");

    // A game installed elsewhere (e.g. GOG) can be chosen; versions are then compared with it.
    await fillFolder("#moddir", md);
    const gog = path.join(base, "GOG Games", "Hearts of Iron IV");
    fs.mkdirSync(gog, { recursive: true });
    fs.writeFileSync(path.join(gog, "launcher-settings.json"), JSON.stringify({ rawVersion: "1.20.1.0", distPlatform: "gog" }));
    await fillFolder("#gamedir", gog);
    await checkMods();
    await page.waitForSelector(".mod");
    ok((await page.innerText("#game-chip")).includes("1.20.1.0"), "chosen game folder's version is used");
    ok(await page.locator(flag("Alpha Mod", "version")).count() === 1, "1.14.* mod is older than a 1.20 game");
    await fillFolder("#gamedir", path.join(base, "not-a-game"));
    await checkMods();
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("game folder"), "a wrong game folder gives a clear message");
    await page.click("#sheet-buttons .primary");
    await fillFolder("#gamedir", "");

    // Conflict filter across a new check: while details load it says so; once the only overlap
    // left is a patch with the mod it's made for, nothing needs a look and the full list is back.
    await checkMods();
    await page.waitForSelector(chip("conflict"), { state: "attached" });
    await clickChip("conflict");
    fs.unlinkSync(path.join(ws, "100", "common", "ideas", "shared.txt"));
    fs.mkdirSync(path.join(ws, "400", "common", "ideas"), { recursive: true });
    fs.writeFileSync(path.join(ws, "400", "descriptor.mod"), 'name="Gamma Patch"\ndependencies={ "Gamma Mod" }\n');
    fs.writeFileSync(path.join(ws, "400", "common", "ideas", "shared.txt"), "patch");
    let release;
    const held = new Promise((r) => { release = r; });
    await page.route("**/api/details", async (route) => { await held; await route.continue(); });
    await page.click("#check");
    await page.waitForFunction(() => { const c = document.querySelector('.chip[data-filter="conflict"] .n'); return c && c.textContent === "…"; });
    ok((await page.innerText("#empty")).includes("Looking for conflicts"), "conflict filter says it's waiting while details load");
    release();
    const shown = await page.waitForFunction(() => !document.querySelector('.chip[data-filter="conflict"]')
      && [...document.querySelectorAll(".mod .name")].some((n) => n.textContent === "Gamma Patch"), null, { timeout: 10000 }).then(() => true, () => false);
    ok(shown && await page.locator(".mod").count() === await page.evaluate(() => state.check.mods.length), "full list is back after the new check");
    ok(await page.locator(chip("conflict")).count() === 0, "conflict filter goes away once nothing conflicts");
    ok(await page.locator(flag("Gamma Mod", "conflict")).count() === 0, "a patch and its mod aren't flagged");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("Goes with Gamma Patch"), "the patch is explained");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    await page.unroute("**/api/details");
    // Libraries too big to compare say so instead of silently showing no conflicts.
    await page.route("**/api/details", async (route) => {
      const res = await route.fetch();
      const json = await res.json();
      json.conflictsSkipped = true;
      await route.fulfill({ response: res, json });
    });
    await page.click("#check");
    await page.waitForSelector("#details-note:not([hidden])");
    ok((await page.innerText("#details-note")).includes("too many files"), "skipped conflict check is explained");
    await page.unroute("**/api/details");

    // An error from a Settings switch: the sheet explains it, and focus isn't lost afterwards.
    await page.route("**/api/settings", (route) => route.fulfill({ status: 500, json: { error: "settings", message: "Couldn't save that setting (test)." } }));
    await tab("settings");
    await page.click("label:has(#mod-updates)");
    await page.waitForSelector("#scrim.show");
    ok((await page.innerText("#sheet-body")).includes("Couldn't save that setting"), "a failed setting is explained");
    await page.click("#sheet-buttons .primary");
    await page.waitForTimeout(50);
    ok(await page.evaluate(() => document.activeElement !== document.body && document.activeElement.offsetParent !== null), "focus lands on something visible after the sheet");
    ok(!(await page.isChecked("#mod-updates")), "the switch goes back off");
    await page.unroute("**/api/settings");
    await tab("mods");

    // Optional online checks: off until switched on; nothing is asked before that.
    ok(fakes.asked.length === 0, "nothing goes online until a switch is turned on");
    ok((await page.innerText("#local-label")).includes("Offline"), "says it's offline");
    await tab("settings");
    await page.click("label:has(#mod-updates)");
    await tab("mods");
    await page.waitForSelector(flag("Alpha Mod", "update"));
    ok((await page.innerText("#local-label")).includes("online checks on"), "the offline label changes when online checks are on");
    ok(fakes.asked.every((a) => !a.body.includes(base) && !a.url.includes(base)), "only workshop numbers are sent");
    ok(await page.locator(".flag[data-flag='update']").count() === 2, "only mods with a newer version get the update icon");
    ok((await page.getAttribute(flag("Alpha Mod", "update"), "title")).startsWith("A newer version"), "Steam's record: a sure update");
    ok((await page.getAttribute(flag("Gamma Mod", "update"), "title")).startsWith("May have"), "file dates only: a possible update");
    ok(await chipCount("update") === 2, "updates counted");
    await clickChip("update");
    ok(await page.locator(".mod").count() === 2, "update filter shows only those mods");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("judged from file dates"), "possible update explained");
    await page.click(`${rowOf("Gamma Mod")} > button`);
    await page.click(`${rowOf("Alpha Mod")} > button`);
    ok((await page.innerText("#detail-panel")).includes("newer version is on the Steam Workshop"), "update explained");
    ok(await page.locator(`#detail-panel button:text-is("Open on Steam Workshop")`).count() === 1, "link to the Workshop page");
    await page.click(`${rowOf("Alpha Mod")} > button`);
    await tab("settings");
    await page.click("label:has(#app-updates)");
    await page.waitForSelector("#app-update:not([hidden])");
    ok((await page.innerText("#app-update")).includes("v99.0"), "new checker version announced");
    await page.click("label:has(#mod-updates)");
    await page.click("label:has(#app-updates)");
    await page.waitForFunction(() => document.getElementById("local-label").textContent.includes("Offline"));
    await tab("mods");
    ok(await page.locator(".flag[data-flag='update']").count() === 0 && await page.locator(chip("update")).count() === 0 && await page.isHidden("#app-update"),
      "switching off removes the online information");
    ok(await page.locator(".mod").count() === await page.evaluate(() => state.check.mods.length), "and the full list is back");

    // Your own mod (not from the Workshop): listed under "Your mods", based on Gamma, never changed.
    ok(await page.locator(chip("local")).count() === 0, "no Your mods filter without own mods");
    const mine = path.join(md, "my_edit");
    fs.mkdirSync(path.join(mine, "common", "ideas"), { recursive: true });
    fs.writeFileSync(path.join(mine, "common", "ideas", "shared.txt"), "my version");
    fs.writeFileSync(path.join(mine, "common", "ideas", "mine.txt"), "mine");
    const longAgo = new Date("2020-01-01T00:00:00Z");
    for (const f of ["shared.txt", "mine.txt"]) fs.utimesSync(path.join(mine, "common", "ideas", f), longAgo, longAgo);
    const outer = 'name="My Gamma Edit"\npath="mod/my_edit"\nsupported_version="1.14.*"\n';
    fs.writeFileSync(path.join(md, "my_edit.mod"), outer);
    await page.click("#check");
    await page.waitForSelector(rowOf("My Gamma Edit"));
    ok(await chipCount("local") === 1, "Your mods filter counts it");
    const row = rowOf("My Gamma Edit");
    ok((await page.innerText(`${row} .pill`)) === "Your mod" && (await page.innerText(`${row} .meta`)).includes("my_edit.mod"),
      "own mod is labelled and shows its file");
    const badge = await page.waitForSelector(flag("My Gamma Edit", "base"), { timeout: 5000 }).then(() => true, () => false);
    ok(badge, "base updated icon shown");
    await page.click(`${row} > button`);
    const more = await page.innerText("#detail-panel");
    ok(more.includes("Based on Gamma Mod") && more.includes("after you last changed this mod"), "based-on and its update explained");
    ok(!more.includes("Open on Steam Workshop"), "no Workshop link for your own mod");
    await page.click(`${row} > button`);
    await clickChip("local");
    ok(await page.locator(".mod").count() === 1, "Your mods filter shows only your own mods");
    await clickChip("local");
    ok(fs.readFileSync(path.join(md, "my_edit.mod"), "utf8") === outer, "own mod's file untouched");

    await page.setViewportSize({ width: 390, height: 800 });
    for (const name of ["mods", "history", "settings"]) {
      await tab(name);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
      ok(!wide, `no sideways scrolling on a narrow window (${name} tab)`);
    }
    await tab("mods");
    const bar = await page.evaluate(() => { const r = document.getElementById("summary").getBoundingClientRect(); return { left: r.left, right: r.right, bottom: r.bottom, width: innerWidth, height: innerHeight, pos: getComputedStyle(document.getElementById("summary")).position }; });
    ok(bar.pos === "fixed" && bar.left >= 0 && bar.right <= bar.width + 0.5 && bar.bottom <= bar.height, `the floating bar stays inside a narrow window (${Math.round(bar.left)}..${Math.round(bar.right)} of ${bar.width})`);
    const room = await page.waitForFunction(() => { const bh = document.getElementById("summary").offsetHeight; return bh > 0 && parseFloat(getComputedStyle(document.querySelector(".app")).paddingBottom) >= bh; }, null, { timeout: 5000 }).then(() => true, () => false);
    ok(room, "there's room under the list for the bar, even in a narrow window");
    await tab("history");
    ok(await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector(".app")).paddingBottom) < 100), "no empty gap at the bottom of the other tabs");
    await tab("playsets");
    await page.emulateMedia({ forcedColors: "active" });
    ok(await page.evaluate(() => parseFloat(getComputedStyle(document.querySelector(".rowswitch .track")).borderTopWidth) >= 2), "switches keep a visible outline in Windows High Contrast");
    await page.emulateMedia({ forcedColors: "none" });
    await tab("mods");
    await page.evaluate(() => { for (const n of document.querySelectorAll(".mod .name")) n.textContent += " with a long realistic name"; });
    const nameWidths = await page.$$eval(".mod .name", (els) => els.map((e) => e.getBoundingClientRect().width));
    ok(nameWidths.length > 0 && Math.min(...nameWidths) > 150, `mod names keep their width on a phone (${nameWidths.map(Math.round).join(", ")} px)`);

    const res = await page.evaluate(async () => (await fetch("/api/state", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).status);
    ok(res === 403, "requests without the checker's header are refused");
    const other = await browser.newPage();
    const again = await other.goto(url);
    ok(again.status() === 403, "the start-up link only works once");
    await other.close();

    stopApp(proc);
    await page.waitForSelector("#scrim.show", { timeout: 5000 }).catch(() => {});
    ok((await page.innerText("#sheet-title")).includes("stopped"), "window says so when the checker has stopped");
    ok(errors.length === 0, "no errors in the page" + (errors.length ? ": " + errors.join(" | ") : ""));
  } finally {
    await browser.close();
    stopApp(proc);
    fakes.server.close();
    fs.rmSync(base, { recursive: true, force: true });
  }
  console.log(failures ? `\n${failures} check(s) failed` : "\nAll UI checks passed");
  process.exit(failures ? 1 : 0);
})();
