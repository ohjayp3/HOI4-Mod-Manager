# HOI4 Mod Manager

## Getting started in five lines

1. Download **HOI4ModManager.exe** from the [Releases](../../releases/latest) page and double-click it (no install needed).
2. Windows may warn "unknown publisher" the first time: click **More info**, then **Run anyway**.
3. It checks your Workshop mods straight away. If it says some launcher files are missing or behind, press the button to update them (a backup is made first, and every change can be undone in the **History** tab).
4. Pick a playset to see its mods and use the **On / Off** switches (close the Paradox launcher first).
5. Something odd? **Settings > Launcher health > Check my launcher setup**, then **Copy details** to paste into a bug report.

The rest of this page explains everything in more detail.


A small app that looks after your Hearts of Iron IV mods: it keeps your Steam Workshop mods visible in the Paradox launcher, shows your own mods too, and warns about mods made for another game version, mods that may conflict, and (if you switch it on) Workshop updates. Everything it changes can be undone. (Formerly called HOI4 Workshop Checker.)

At its core, it creates `ugc_<id>.mod` files for the Workshop mods you have downloaded, so the launcher picks them all up.

Steam downloads workshop mods to `steamapps/workshop/content/394360/<id>/`. The launcher only lists a mod if a matching `ugc_<id>.mod` exists in your HOI4 `mod` folder. When those files go missing or break (after a launcher reset, a reinstall, or moving Steam libraries), this script rebuilds them from each mod's `descriptor.mod`.

## Download (easiest)

1. Open the [**Releases**](../../releases/latest) page and download **HOI4ModManager.exe**.
2. Double-click it. No installation and no Python needed.
3. The first time, Windows may show **"Windows protected your PC"**, because the app is new and not code-signed. Click **More info**, then **Run anyway**.
4. If your antivirus removes or blocks the file, that's a false alarm that's common for small unsigned apps made with Python. Restore it from the antivirus quarantine, or run the app from the source code instead (see below).

The app opens in its own window (see "Using the app" below). Every release is built and tested automatically on Windows by GitHub Actions from the code in this repository.

## Requirements

Only for running from the source code: Python 3.8 or newer. No third-party packages. (The `.exe` from Releases needs nothing.)

## Using the app

Double-click **`HOI4ModManager.exe`** (or **`hoi4_ugc_app.pyw`** when running from the source code). The app opens in its own window with a frosted-glass design (it follows Windows' light or dark mode).

The window has four tabs:
- **Mods**: your mods are checked as soon as the window opens (checking doesn't change your mods or playsets; the one exception is the optional "keep the launcher on GOG" setting, which is put back if a game update reset it; press **Check again** after Steam downloads something). It lists **all** your downloaded mods, A to Z (choose **Sort: Status** to group the problems first), and has no On / Off switches (that's what the Playsets tab is for). A floating bar at the bottom says what needs doing, with the buttons to do it: **Update N launcher files** creates the small file the launcher reads for a mod that has none and updates one that has fallen behind (for example after Steam updated the mod), and **Remove N orphaned…** cleans up files for mods whose folder is gone (it shows you the list and asks first). Below it, every mod is listed with one coloured status, problems first. A grey note such as "Made for 1.12" shows when a mod was made for another game version, and small icons point out other things worth a look (a conflict, an update); hover over one for what it means, or click the mod for its full details. The buttons above the list (**All**, **Needs attention**, and under **More filters**: **Your mods**, **Updates**, **Conflicts**, **Other game version**) filter it, the search box searches what you're looking at, and **Sort** can order by name (the default here), status, size or recently updated. Keyboard: **/** jumps to the search box, the arrow keys, **Home** and **End** move between mods (the open details follow), **Enter** opens a mod's details, **Esc** closes them, and **Space** turns a switch on or off. Checking never changes your mods or playsets.
- **Playsets**: your Paradox launcher playsets. It opens on your active playset; click the large title to pick another. The list shows only that playset's mods, in load order (the default here), each with an **On / Off switch** and its load-order number, plus **Turned on** and **Turned off** filters. See "Your playset" below.
- **History**: everything the app changed, with undo, and the activity log.
- **Settings**: your folders (filled in for you; use **Browse…** only if they look wrong), the game launcher option and the optional online checks.

**Mod details**: after a check, each mod shows its preview picture (its `thumbnail.png`, or the picture its descriptor names), its size on disk and when it was last updated (from Steam's own record of the installed version, or else the date of its newest file). Use **Sort** above the list to order mods by status, name, size or most recently updated. If some of a mod's files can't be read, its details say so. **Open on Steam Workshop** in a mod's details opens its Workshop page in your browser.

**Conflict hints**: the app flags mods that change the same game files (for example both ship `common/national_focus/germany.txt`), or where one mod's `replace_path` replaces a folder another mod has files in (`replace_path` covers that folder only, not its subfolders). Click **Conflicts** above the list to see only those mods, and open a mod for the details. A conflict only matters if you use both mods in the same playset; where two mods change the same file, the one loaded last in the launcher wins. A submod or compatibility patch that lists the other mod under `dependencies` is expected to change its files, so that pair isn't flagged. Files at the top of a mod folder (descriptor, picture, readme) aren't game content and are ignored. With a very large library (over 500,000 game files), conflicts aren't worked out and the list says so.

**Your own mods**: mods that aren't from the Workshop (a `.mod` file of your own in the HOI4 mod folder, like `mymod.mod` pointing to `mod/mymod`) can be shown with the **Your mods** button above the list. The app only reads them; Update launcher files and Remove orphaned never change or remove them. Each shows its picture, size, when you last changed it and its game version, and a warning if its `.mod` file points to a folder that doesn't exist (the launcher can't load it then). If your mod is based on a Workshop mod (it lists that mod under `dependencies`, or most of its game files are also in it), its details say so, and a "base updated" icon appears when that mod was updated after you last changed yours, so you know to bring its changes into yours. Conflict hints include your own mods too. The command-line version lists them at the end of its report.

**Your playset**: the app reads the Paradox launcher's active playset (from `launcher-v2.sqlite` in your HOI4 user folder) and shows which mods are turned on in it, on the **Playsets** tab: an **On / Off switch** at the right of each row, **Turned on** and **Turned off** filters, and its place in the load order. On the Mods tab, a mod's details say which of your playsets it's in and whether it's on there. Playset mods that aren't in the list (not downloaded, or their `.mod` file is missing) are listed above the mods. The large title on the Playsets tab lets you look at any of your other playsets: pick one and the list shows only its mods, with that playset's own On / Off state (you can switch mods in it too; it only matters to the game once you make that playset active in the launcher). This only reads: the app copies the launcher's database and reads the copy, so the launcher's own files are never changed or locked. If the database looks different from what's expected (for example after a launcher update), the app says so and writes what it found to the Activity log.

**Turning mods on and off**: on the **Playsets** tab, use the **On / Off switch** at the right of a mod's row to switch it in the playset you're looking at (pick one in the large title; by default your active one), for mods that are already in it. (Adding mods to a playset is done in the launcher.) The Paradox launcher must be closed: the app checks and asks you to close it otherwise. Only that one mod's on/off value in the playset you were looking at is changed, in one step; if that playset has gone from the launcher, or the mod was changed in the launcher since you looked, nothing is changed. Just before each change, a full copy of the launcher's database is saved in `mod/ugc_backups/playsets/` (the newest 10 are kept; each can be several MB). Each change is listed in the **History** tab under **Playset changes**, where **Undo…** switches those mods back in that playset (mods changed again since are left as they are, and the message says so). Changes apply the next time you start the game from the launcher, which passes the playset on to the game.

**Launcher health**: in **Settings**, **Check my launcher setup** reads (never changes) whether the app can read your launcher's playsets, whether the launcher is open, and, on Windows, whether the launcher's own self-update failed recently (it looks for that in the launcher's own daily log (only the launcher's latest start counts, so once it updates successfully the note goes away), which is under `AppData\Local\Paradox Interactive\launcher-v2\logs`). If the update failed, a short note also appears on the Mods tab. This doesn't mean anything is wrong with your mods: a common cause is a changed file in the launcher's own folder, such as a custom `steam_api64.dll`. **Copy details** puts a short text on the clipboard to paste into a bug report; it has the app version, your system and what the checks found, with no mod or playset names and with folder paths masked. The launcher's wording could change in an update, in which case the note just stops appearing.

**Online checks (optional, off unless you switch them on)**: the app works completely offline. In **Settings**, under **Online checks**, you can switch on either of these:
- **Check the Steam Workshop for mod updates**: after each check, it asks Steam's public Workshop service when your mods were last updated, and marks mods with a newer version on the Workshop ("update"), or that were removed or made private ("not on Workshop"). It compares with Steam's own record of the version you have; for mods Steam has no record of (for example from a workshop downloader) it can only go by file dates, which aren't always reliable, so those show "update?". Only the mods' workshop numbers are sent. Steam normally downloads updates by itself; if one doesn't arrive, unsubscribe and subscribe again.
- **Tell me when a new version of this app is out**: once each time it starts, it asks GitHub for the latest release of this app and shows a notice with a link to the download page. Nothing about you or your mods is sent.

The label at the top right says "Offline" while both are off and "online checks on" otherwise; hover over it to see exactly what is sent.

**History & undo**: every time the app creates, updates or removes files, it lists the run in the **History** tab, with what happened to each file. **Undo this run…** reverses a whole run; **Undo** next to a file reverses just that file. Files that were updated or removed get their previous version back, and files that were created are moved away (to a backup, never deleted). The files as they are just before an undo are backed up too, so an undo can itself be undone. Each run's record is saved as `changes.json` next to its backups in `mod/ugc_backups/`.

**Game version check**: the app reads your installed game's version from the `launcher-settings.json` file in the HOI4 game folder, and compares it with the game version each mod says it is made for (its `supported_version`). A mod made for an older or newer game version gets a small warning icon, for example `1.13.*` on game 1.14.8; its details say which version it was made for and whether that matches. Click **Other game version** above the list to see only those mods. Steam installs (in any Steam library) and GOG installs (GOG Galaxy or the offline installer) are found automatically. For anything else, choose the game folder (the one with `hoi4.exe`) in the optional **Game folder** box in **Settings**.

**Keep the launcher set to GOG**: some players change `"distPlatform"` in the game's `launcher-settings.json` from `"steam"` to `"gog"`. Every game update puts `"steam"` back. Switch on **Keep the game launcher set to GOG** (in **Settings**, under **Game launcher**) and the app puts `"gog"` back each time you open it or press **Check mods**, and tells you when it did. Only that one value is changed; a copy of the original file is saved first (in `%APPDATA%\HOI4 Mod Manager\backups` on Windows). The option is off by default, and switches itself on when the app sees a Steam install already set to `"gog"`.

**Remembered folders**: folders you choose yourself are remembered for next time (folders found automatically are looked for again each time, so a new Steam library is picked up), in `%APPDATA%\HOI4 Mod Manager\settings.json` on Windows. That's especially handy without Steam (for example the GOG version with workshop mods from a downloader), where the workshop folder can't be found automatically. Folders given on the command line are never saved; `--no-remember` turns remembering off.

After every change a summary shows what was created, updated or removed, and where the backups were saved. The **Activity log** in the **History** tab keeps a record.

How it works: the window is a small web page shown by Microsoft Edge in "app mode" (no address bar or tabs). Edge comes with Windows 10 and 11; if it's missing, Google Chrome is used, and otherwise your normal browser opens it in a tab. Behind it runs a tiny server that only accepts connections from your own PC. It is opened with a one-time link that is swapped for a private key on first load, so nothing else on the PC can use it. It uses exactly the same code as the command-line version, so the same safety rules and backups apply. It keeps running while the window is open, even minimised, and stops a few seconds after you close the window.

To check several workshop folders at once, separate them with ` | `.

Keep `hoi4_ugc_app.pyw`, the `ui` folder and `hoi4_ugc.py` together. You need Python 3.8 or newer from python.org. If double-clicking opens the file in an editor instead, right-click it, choose **Open with**, and pick **Python**.

## Known limits

What the app doesn't do, or does only roughly, so it's no surprise:

**What it is and isn't**
- It's for **Hearts of Iron IV only**.
- It doesn't download, subscribe to or unsubscribe from mods, and it doesn't edit the files inside any mod. Your own mods are only ever read.
- It doesn't manage DLC.

**Where it runs**
- It's built and tested on **Windows**. The `.exe` needs Microsoft Edge (included with Windows 10 and 11).
- On Linux or macOS you can run it from the source code, but it gets much less testing.
- The `.exe` isn't code-signed, so Windows shows a "Windows protected your PC" warning the first time.
- There's no automatic update. If you switch the option on, it only tells you when a new version is out.

**The Paradox launcher's playsets**
- Paradox doesn't publish how the launcher's database is laid out. The app follows what community tools use. If a launcher update changes it, the app says it can't read it and changes nothing, but it will need updating.
- It has been tested against databases built to match that layout, so reports from real launchers are welcome.
- **Turning mods on and off** only works for mods that are already in your active playset, needs the launcher to be closed, and applies the next time you start the game from the launcher.
- It can't yet create playsets, add or remove mods in them, or change load order.

**How reliable the warnings are**
- **Conflict hints** are based on file names and `replace_path`. They don't understand what's inside the files, so they can show a conflict that doesn't matter, or miss one. On the Mods tab they compare every downloaded mod with every other; on the Playsets tab only mods that are turned on in the playset you're looking at count, since the others aren't loaded by the game.
- **Game version warnings** only work for mods that say which version they're made for.
- **Update checks** (opt-in) rely on Steam's records. Where Steam has none, the app only guesses from file dates and shows "update?".
- **"Based on" for your own mods** is a guess from the mod's `dependencies` and the files it shares.
- **Zipped mods**, and own mods that point into a Workshop folder, get fewer details.
- With a very large library (over 500,000 game files), conflicts aren't worked out and the list says so.

## Windows: double-click the .bat file

The same thing without a window, in a command prompt:

1. Download this repository (green **Code** button, then **Download ZIP**) and extract it.
2. Double-click **`Run HOI4 Mod Manager.bat`**.
3. It checks your mods first and changes nothing. Then it asks:
   - **Y**: create or update the ugc files
   - **P**: same as Y, and also remove ugc files for mods whose folder no longer exists (a backup copy is kept)
   - **N**: close without changing anything
4. At the end it says either "Finished" or that something went wrong, so you know whether to read the messages.

Keep the `.bat` file in the same folder as `hoi4_ugc.py`, and extract the ZIP first: running it from inside the ZIP won't work. If Python 3.8 or newer isn't installed, the window tells you where to get it. If your HOI4 mod folder doesn't exist yet, it asks before creating it. It also works when the folder is on a network drive.

Windows may show a blue "Windows protected your PC" box the first time, because the file was downloaded. Click **More info**, then **Run anyway**.

To use custom folders with the `.bat`, make a shortcut to it and add the options to the end of the shortcut's **Target**, for example `--workshop-dir "D:\SteamLibrary\steamapps\workshop\content\394360"`.

Only `--workshop-dir`, `--steam-dir`, `--mod-dir` and `--verbose` make sense in a shortcut. The `.bat` asks about pruning and creating the mod folder itself, so `--prune`, `--dry-run` and `--create-mod-dir` are rejected there.

## Usage from the command line

```bash
# See what's missing, outdated or orphaned (writes nothing)
python hoi4_ugc.py --check

# Create or update ugc files for every downloaded mod
python hoi4_ugc.py

# Also remove ugc files whose mod folder no longer exists (e.g. unsubscribed mods)
python hoi4_ugc.py --prune

# Preview changes without writing
python hoi4_ugc.py --prune --dry-run
```

The script finds your Steam libraries on its own: it reads the Steam install location from the Windows registry, checks the usual install folders, and follows extra library folders listed in `libraryfolders.vdf` (old and new formats). If that fails, pass the paths yourself:

```bash
python hoi4_ugc.py \
  --workshop-dir "D:/SteamLibrary/steamapps/workshop/content/394360" \
  --mod-dir "C:/Users/<you>/Documents/Paradox Interactive/Hearts of Iron IV/mod"
```

| Option | Meaning |
| --- | --- |
| `--workshop-dir PATH` | Workshop content folder for app 394360. You can repeat it. |
| `--steam-dir PATH` | Steam install to search during auto-detection. You can repeat it. |
| `--mod-dir PATH` | HOI4 user `mod` folder. |
| `--check` | Report only; changes nothing. Can't be combined with `--prune`, `--dry-run` or `--create-mod-dir`. |
| `--prune` | Also remove ORPHAN ugc files (see below). Each removed file is moved to the backup folder. |
| `--dry-run` | Show what would change without writing anything. |
| `--create-mod-dir` | Create the HOI4 mod folder if it doesn't exist yet. Without this, the script won't create it. |
| `--verbose` | Also list every mod that is OK (by default only the count is shown). |
| `--brief` | Print only errors, malformed-descriptor notes and the one-line summary instead of the full report. |

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Everything is fine (or every change succeeded). |
| 1 | `--check` found missing or outdated files, or some mods had errors or could not be changed. |
| 2 | The command-line options were not understood. |
| 3 | No HOI4 workshop folder was found. |
| 4 | The HOI4 mod folder doesn't exist (use `--create-mod-dir`). |
| 5 | A file problem stopped the whole run. |

### Backups

Before any ugc file is overwritten or removed, the old version is saved in `mod/ugc_backups/<date-time>/` (each run gets its own folder, and backups are never overwritten) with a `.bak` ending, so the launcher never mistakes it for a mod. To undo a change, copy a file back into the `mod` folder and remove the `.bak` ending. New files are written to a temporary file first and then swapped in, so a crash or full disk never leaves a half-written file.

### Statuses

The report lists every status except OK in full, and ends with a one-line summary.

- **OK**: the ugc file matches the workshop mod.
- **MISSING**: the mod is downloaded but has no ugc file.
- **OUTDATED**: the ugc file says something different from the workshop mod's `descriptor.mod`: any setting, including `replace_path`, `dependencies`, `tags` and `picture`, or the location. Formatting differences (key order, spacing, line endings, comments, a trailing slash) are ignored.
- **ORPHAN**: the ugc file points into one of the workshop folders that was scanned, but that mod's folder is gone, usually because you unsubscribed. `--prune` removes these.
- **KEPT**: the ugc file is for a mod outside the scanned workshop folders, or its location couldn't be checked, or it has no location. Examples: a Steam library on a drive that's unplugged or offline, a library you didn't pass with `--workshop-dir`, or a local mod. (If a library's drive is connected but its whole HOI4 workshop folder is gone, its ugc files count as ORPHAN.) These are never removed. If a library is listed in Steam's settings but can't be reached, the script says so at the top.
- **BROKEN**: the workshop folder has no `descriptor.mod`, no `.zip` and no single other `.mod` file next to its game folders. Usually Steam hasn't finished downloading it.
- **ERROR**: a file or folder couldn't be read or written (for example a permissions problem). The rest of the mods are still processed.

## How the ugc files are built

- Every setting from the mod's own `descriptor.mod` is copied, except `path`, `archive` and `remote_file_id`. Those are replaced with the real folder location and the workshop ID from the folder name.
- Descriptors saved as UTF-8, UTF-16 (Notepad's "Unicode") or older Windows encodings (cp1252) are read correctly and written back as UTF-8.
- If a descriptor is malformed (an unclosed `{` or quote, stray text), the parts that can't be read are left out and the report shows a NOTE for that mod, so the ugc file never ends up with two locations.
- For mods that ship only as a `.zip`, the `descriptor.mod` inside the zip is used when there is one.
- Some mods name their descriptor after the mod instead of `descriptor.mod`. If a folder has no `descriptor.mod` and no zip, but exactly one other `.mod` file next to game folders such as `common` or `events`, that file is used.

## Default locations

| OS | Mod folder |
| --- | --- |
| Windows | `Documents\Paradox Interactive\Hearts of Iron IV\mod`, using your real Documents folder, even if it's moved or in OneDrive |
| Linux | `~/.local/share/Paradox Interactive/Hearts of Iron IV/mod`. With Flatpak or Snap Steam, the matching folder inside `~/.var/app/com.valvesoftware.Steam/` or `~/snap/steam/common/` is used if it exists. |
| macOS | `~/Documents/Paradox Interactive/Hearts of Iron IV/mod` |

## Tests

```bash
python -m unittest discover -s tests -v
```

`python tests/smoke_app.py python hoi4_ugc_app.pyw` starts the app without a window and runs a quick check-and-fix through it.

There is also an optional end-to-end test that drives the app window in a real browser. It needs Node.js and Playwright (`npm i playwright`): `node tests/ui_e2e.js`.

## How the window's page is organised

The page you see is kept in small files so each part is easy to find: `ui/index.html` is the page's structure, `ui/css/` has the styles (one file per area: tabs, mod list, switches, and so on) and `ui/js/` has the code (server calls, details, playsets, history, and so on, in the order they run). When the app starts serving the page, it joins them back into one page (`assemble_page` in `hoi4_ugc_app.pyw`) by replacing each `@include` line in `index.html` with that file. It has to be one page with one inline script because the app's security policy only allows the exact script it hashed. Adding a file means adding an `@include` line in `index.html`; a test checks that none is forgotten.

## Building the .exe

GitHub Actions does this for every change (`.github/workflows/windows.yml`): it runs the tests on Windows, builds `HOI4ModManager.exe` with PyInstaller, tests the `.exe` (including a real Edge window), and, for tags like `v1.0.0`, publishes it as a Release. To build it yourself on Windows:

```bash
pip install -r packaging/requirements-build.txt
python packaging/build_exe.py
```

The result is `dist\HOI4ModManager.exe`.

## Licence

MIT. See the [LICENSE](LICENSE) file. You may use, change and share this software as long as you keep the copyright notice.
