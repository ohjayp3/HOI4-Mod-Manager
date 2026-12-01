# Plans and ideas

The project's to-do list: what's done, what's next, and ideas for later. Nothing under "Later" is promised; it's a place to remember them.

## Start here (read this first when coming back to the project)

1. **Try the latest release on a real PC** (v1.8 at the time of writing) and note what's confusing or broken. Real use finds things the tests can't.
   - Does it show your playset's name next to the game version, and "turned on" for the mods that are on?
   - With the Paradox launcher closed, turn one mod off in the app, in your active playset and in another one (pick it in the **Playset** box). Is it off in the same playset in the launcher too, and is the active playset unchanged? Undo it from the History tab.
   - Write down anything confusing ("I couldn't find X", "I didn't know what Y meant"). Those notes drive the redesign below.
   - If anything is wrong, copy the playset line from History → Activity log and report it.
2. **Then, in this order:**
   1. **A review and tidy-up with no new features.** Check that everything still works and is logical: confusing or half-finished parts, dead or repeated code, unclear names, and the safety rules around writing to the launcher's database. The main page (`ui/index.html`) and the core file (`hoi4_ugc.py`) are very large, so splitting them into smaller files belongs here. Do it as its own change, never mixed with features.
   2. **The rest of the playset work**, so the screen's final shape is known: choosing which playset is active, then creating playsets, adding mods and load order (see "Next", item 6).
   3. **A redesign to make it easier to use and follow.** Sketch two or three layouts first (for example playsets in a side list, mods in the main area, details in a panel) and pick one from pictures before changing any code. Doing it after the playset work avoids designing twice.
3. **Small, safe items from "Next" below** (diagnostics button, launcher setup check) can be done alongside whenever there's time. They make everything after them safer.
4. Keep the habits that have worked: every change reviewed by the code reviewer, tests for each fix, a pull request, Windows checks passing, then merge and release (new tag like `v1.9`, with a lowercase v).

## Next (in this order)

1. **"Copy diagnostics" button** in Settings. It gathers what's needed to fix a problem: app version, what the launcher database looks like (table and column names only, no mod lists), and the last log lines. One button instead of hunting through logs. This is the most useful thing for the biggest risk: the launcher's undocumented database.
2. **"Check my launcher setup"**: one button that says "I can read your playsets" or "your launcher looks different from what I expect", without changing anything.
3. **Conflict hints that know the playset**: only warn about conflicts between mods that are turned on in the active playset. Cuts a lot of noise; the app can read that now.
4. **Cleaning up old backups**: the playset backups can each be several MB. A small "Backups" area showing the space used, with a Clean up button.
5. **Mods that aren't in any playset**: a read-only list of downloaded Workshop mods that aren't used in any playset, handy for tidying up.
6. **Playset viewer, then creator**: see every playset and which mods are in each (safe, read-only). Only after that: create playsets, add or remove mods, change load order. It builds on the switching work (same database, same safety rules: launcher closed, backup first, one transaction, refuse if anything differs from what was shown, undo in History). Only start the editing part once switching (v1.8) has proven itself on a real PC.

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
- **Playset picker and switching (steps 1 and 2 of 4)**: choose any playset in a box above the list, see its mods and switch them on and off (same backup and undo as before). Still to come: choosing which playset is active, creating playsets / adding mods / load order.
