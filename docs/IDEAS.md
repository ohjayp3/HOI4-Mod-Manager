# Plans and ideas

The project's to-do list: what's done, what's next, and ideas for later. Nothing under "Later" is promised; it's a place to remember them.

## Start here (read this first when coming back to the project)

1. **Real-PC testing of v1.8 is done and passed**: switching in the active playset, switching in a playset that isn't active, and the refusal while the launcher is open all matched the real Paradox launcher. Keep using it and note what's confusing or broken; real use finds things the tests can't. (Still untested: undoing a change in a non-active playset, and the playset picker with many playsets.)
   - Does it show your playset's name next to the game version, and "turned on" for the mods that are on?
   - With the Paradox launcher closed, turn one mod off in the app, in your active playset and in another one (pick it in the **Playset** box). Is it off in the same playset in the launcher too, and is the active playset unchanged? Undo it from the History tab.
   - Write down anything confusing ("I couldn't find X", "I didn't know what Y meant"). Those notes drive the redesign below.
   - If anything is wrong, copy the playset line from History → Activity log and report it.
2. **Then, in this order:**
   1. **A review and tidy-up with no new features.** Check that everything still works and is logical: confusing or half-finished parts, dead or repeated code, unclear names, and the safety rules around writing to the launcher's database. The main page was split into small css and js files (done: tidy-up round 2); the core file (`hoi4_ugc.py`) and the app file are still very large. Splitting the core is risky (the tests replace functions inside it, and `hoi4_ugc.py` is also the command-line entry point), so only do it if it is clearly worth the churn. Do it as its own change, never mixed with features.
   2. **The rest of the playset work**, so the screen's final shape is known: choosing which playset is active, then creating playsets, adding mods and load order (see "Next", item 6).
   3. **A redesign to make it easier to use and follow.** Sketch two or three layouts first (for example playsets in a side list, mods in the main area, details in a panel) and pick one from pictures before changing any code. Doing it after the playset work avoids designing twice.
3. **Small, safe items from "Next" below** (diagnostics button, launcher setup check) can be done alongside whenever there's time. They make everything after them safer.
4. Keep the habits that have worked: every change reviewed by the code reviewer, tests for each fix, a pull request, Windows checks passing, then merge and release (new tag like `v1.9`, with a lowercase v).

## Review notes: scope and the screen (added after v1.8)

The idea is sound, but the project has become two products: (1) the original job, keeping Workshop mods visible to the launcher (ugc files, history, undo), and (2) a playset manager that edits the launcher's own database. Aim to be a **safe companion to the launcher**, not a rival: see playsets, switch mods, fix what the launcher misses, and leave most creating and organising to the launcher.

What to improve (use these when sketching the redesign):

1. **The first screen shows too much before the first mod**: summary bar, 7 filter chips, playset box, sort, search and a note. Show one headline ("Everything's fine" / "4 mods need fixing") and tuck the rest away until needed.
2. **Start inside a playset**, like the launcher does, instead of "All mods" with switches that quietly belong to the active playset. "All mods" becomes a secondary view for finding strays.
3. **Separate the two jobs**: a **Playsets** area (what's on or off) and a **Fixes** area (ugc files, orphans, game version).
4. **Plainer status words** than "Missing", "Outdated", "Orphaned", "Left alone", with a one-line explanation on the row.
5. **Clearer "not in this playset"** than a dash where the switch would be. Make the On/Off option easier to find than it is inside the details.
6. **Say what "needs fixing" really means.** Real use showed it confusing: "1 mod needs fixing / 1 to update" made it sound like a Steam download was needed. It means the mod was updated and Steam already downloaded it, but the small launcher file (`ugc_…mod`) is a step behind. Reword to something like "1 mod's launcher file is behind", with a line like "Steam has the newer version; the launcher still has the old details", and do the same for the "Outdated" status on rows.
7. **Calm the warnings.** On a real PC (game 1.20.1.0) the "Other game version" filter showed 24 of 33 mods and "Conflicts" showed 21: too noisy to act on. Show them only when asked, and make conflicts count only mods that are turned on in the playset (see "Next", item 3).
8. **The launcher update-failed note should be a chip, not a sentence.** On the Mods tab it's currently a long line next to the game version (seen on a real PC). Make it a small warning chip in the same style as the game-version chip, with short text ("Launcher update failed"). The explanation goes in a tooltip (also shown on keyboard focus and on tap): "The Paradox launcher couldn't update itself the last time it tried. It's usually a changed file in the launcher's folder, such as a custom steam_api64.dll. Click for details." Clicking opens Settings at Launcher health. It still disappears once the launcher updates. Alternatives considered: a pill next to "Offline" in the top bar (less noticeable), or an icon only (easiest to miss).
9. **Small things**: an empty playset shows "0 mods" and a zero-count filter bar that looks broken; the note about playset mods that aren't downloaded is a long grey line that's easy to miss.

Biggest risks (not the screen):
- **The launcher's undocumented database**: an update could break switching. The app already refuses to write when the layout differs. The diagnostics button and "Check my launcher setup" (see "Next") make this much easier to handle.
- **Real-launcher behaviour is only confirmed by testing on a real PC** (see "Start here").
- **Size**: about 5,600 lines in three big files. Covered by the tidy-up step.
- **One tester**: ask friends to try it and report back, ideally with the playset line from History → Activity log.

Playset creation and load order stay optional, and only after the redesign.

## Redesign: decisions so far (chosen with the sketches, December 2026)

Layout "B", refined in Apple's current design language (Liquid Glass), designed for a desktop window only (no phone layouts; a very narrow window just stacks and never scrolls sideways). Decided:

- **Content first, glass on top.** The mod list is a calm, nearly solid surface; only the toolbar, chips and the update bar are glass.
- **Top bar:** a segmented control (Mods, History, Settings), the launcher-update chip (tooltip explains it, click opens Settings > Launcher health) and a search field.
- **A large title that is the playset picker** ("Germany" with a chevron, an Active tag, a subtitle with mod count, game version and how many mods are made for another game version). Filter and Sort buttons sit at the right of the title. Starts inside the active playset instead of "All mods".
- **Grouped list, problems first:** "Needs attention" above "In this playset", each a rounded container with thin dividers. Rows show the load-order number, a quiet status word ("Launcher file behind") and small grey notes ("Made for 1.11") instead of warning triangles.
- **Green switches** (Apple style), larger.
- **Floating update bar at the bottom** ("1 launcher file to update", Later and Update buttons), only shown when there is something to do.
- **Details panel:** clicking a row opens a panel on the right (switch, plain-English explanation with the Update button, a tidy facts list, Open on Steam Workshop, Show files). Esc or X closes it; arrow keys move through mods; in a half-screen window it floats over the list.
- Plainer status words and calmer warnings (Conflicts and Other game version only when asked) as listed in the review notes above.

Other ideas kept for later: a small "Why?" explanation on each note, drag to reorder load order, keyboard shortcuts (/ for search, arrows, Space to switch), reduce-transparency fallback, a first-run card, a "last checked" status line.

**Change after real use (December 2026): the window now has a Mods tab and a Playsets tab.** Mods opens first: every downloaded mod, A to Z (problems first), with no On / Off switches or load-order numbers. Playsets is the old playset view: opens on the active playset, load order by default, with the switches and the Turned on / Turned off filters. Each tab remembers its own sort. The "All mods" entry left the playset picker, and mods that need attention outside the shown playset point to the Mods tab.

**Bar follow-ups are built** (shorter headline '4 launcher files to update · 2 orphaned', a Later button with a 'Show what needs doing' link, and the bar is hidden when all is well; Check again moves beside Sort once there is a list).

**Step 5 is built too** (the rarer filters sit behind 'More filters', Sort has 'Load order', the search box names the playset, '/' jumps to search, arrow keys/Home/End move through mods and the open details follow). The five redesign steps are done; what remains is real-use feedback.

**Step 4 is built too** (clicking a mod opens a details panel on the right, with the playset switch, a boxed explanation for problems and the facts; Esc or X closes it; on a half-screen window it floats over the list; rows no longer expand inline). Still to do: filter/sort/search polish and keyboard (step 5).

**Steps 2 and 3 are built too** (green switches with load-order numbers, quiet 'Made for 1.x' notes, no 'Up to date' pill on every row, and the summary card is now a floating bar at the bottom; 'Open mod folder' moved up beside Sort). Still to do: the details panel (step 4), then filter/sort/search polish and keyboard (step 5).

**Step 1 is built** (top bar, large playset title that starts in the active playset, problems grouped first, launcher-update chip). Still to do, in order: the summary card becomes the floating bar (step 3), green switches and row notes (step 2), the details panel (step 4), filter/sort/search polish and keyboard (step 5).

Build in small steps, keeping the app working and tested at each one: (1) top bar, large title and grouped list; (2) green switches and row notes; (3) floating update bar; (4) details panel; (5) filters, sort, search polish, then keyboard.

## Next (in this order)

0. **Launcher update-failed notice**, **Check my launcher setup** and **Copy details**: DONE (v1.11), see Settings, Launcher health. The original idea, for reference: the Paradox launcher writes a daily log in `AppData\Local\Paradox Interactive\launcher-v2\logs\`. When its self-update fails it logs `launcher update ... failed` (for example `xdelta-patch-failure` when a file such as a custom `steam_api64.dll` was changed). Read that log, read only, and show a calm notice: "The Paradox launcher couldn't update itself (it tried today). It still works." with a Copy details button. It can't tell whether a newer launcher exists (no official way to ask), and it depends on the launcher's log wording, so if that changes the notice just stops appearing. Build it together with items 1 and 2 below (launcher health).

1. **"Copy diagnostics" button** in Settings (first version done as "Copy details" in Launcher health; could grow to include the table and column names of the launcher database). It gathers what's needed to fix a problem: app version, what the launcher database looks like (table and column names only, no mod lists), and the last log lines. One button instead of hunting through logs. This is the most useful thing for the biggest risk: the launcher's undocumented database.
2. **"Check my launcher setup"** (done, see above): one button that says "I can read your playsets" or "your launcher looks different from what I expect", without changing anything.
3. **Conflict hints that know the playset** (DONE: the Playsets tab only counts mods that are turned on in that playset): only warn about conflicts between mods that are turned on in the active playset. Cuts a lot of noise; the app can read that now.
4. **Cleaning up old backups**: the playset backups can each be several MB (the newest 10 are kept automatically). A small "Backups" area showing the space used, with a Clean up button.
5. **Mods that aren't in any playset**: a read-only list of downloaded Workshop mods that aren't used in any playset, handy for tidying up.
6. **Playset creator** (the viewer and switching in any playset are done): create playsets, add or remove mods, change load order. It builds on the switching work (same database, same safety rules: launcher closed, backup first, one transaction, refuse if anything differs from what was shown, undo in History). Only start the editing part once switching (v1.8) has proven itself on a real PC.

## Later (nice to have)

- **Fix & Play**: a button (and optional desktop shortcut) that puts the launcher back to `"gog"` if a game update reset it (when that option is on), creates and updates the ugc mod files, then starts Hearts of Iron IV.
- **Export and import a playset as a file**, to share a mod list with a friend.
- **Desktop shortcut and start-with-Windows option.**
- **Missing dependencies**: warn when a mod lists another mod it needs that isn't downloaded. Low priority: most HOI4 mods don't use dependencies, apart from big overhauls.
- **Keeping the code easy to maintain**: moved up, see "Start here" step 2.1.

## Long-term plan: a proper installed app

Not urgent: the download-and-run `.exe` works. This becomes worth doing once more people than the author and friends use the app, because that's when the Windows warning and manual updates start to matter. In this order:

1. **An installer** (for example Inno Setup): one setup file that installs per user (no admin rights needed), adds a Start menu entry and optional desktop icon, and registers an uninstaller in Windows "Apps". It also fixes a weakness of the one-file `.exe`: that unpacks itself into a temporary folder on every launch, which is slower and one reason antivirus programs get suspicious. The Windows checks on GitHub can build it and test it (silent install, start, uninstall).
2. **Code signing**: proves the file really comes from the author and hasn't been changed. It removes the "Windows protected your PC" warning (after Windows has built up some trust in the app), and it must come before an updater, because an app that downloads and runs new code is exactly what attackers like to copy; a checksum on the same web page isn't strong enough. Certificates usually cost a yearly fee (check current prices and rules); free options exist for open source projects (for example SignPath). Mostly paperwork, then a small build change.
3. **An auto-updater**: an **Update now** button that downloads the new installer, checks its signature, closes the app, installs quietly and reopens it, with a safe way back if an update fails halfway. The app already checks GitHub for a newer release; this would act on it. Check whether a ready-made updater (for example Velopack) suits a Python app before building one.

Another route to consider: the Microsoft Store, which handles installing, updating and signing, but has its own rules and review.

## Probably not (for now)

- **Mac and Linux builds**: only worth it if people ask.
- **Editing inside mods**: a different, much bigger project.

## Done

- **v1.0 to v1.3**: ugc file creation, the app window, the Windows `.exe`, game version checks, keeping the launcher on GOG, history and undo, mod details and conflict hints, optional online update checks, your own mods.
- **v1.4**: renamed to HOI4 Mod Manager, tabbed window, automatic check on opening.
- **v1.5**: shows which mods are turned on in the launcher's playset (read only).
- **v1.6**: turn mods on and off in the playset, with backup and undo.
- **README**: a "Known limits" section.
- **Safety fixes from the audit**: backups and history stay in order when the clock is set back (e.g. daylight saving ends), and the launcher-open check has a fallback if Windows' `tasklist` is blocked.
- **Playset picker and switching (steps 1 and 2 of 4)**: choose any playset in a box above the list, see its mods and switch them on and off (same backup and undo as before). Still to come: choosing which playset is active, creating playsets / adding mods / load order.
