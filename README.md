# Hearts-of-Iron-Steam-Workshop-Checker

Creates `ugc_<id>.mod` files for the Hearts of Iron IV Steam Workshop mods you have downloaded, so the Paradox launcher picks them all up.

Steam downloads workshop mods to `steamapps/workshop/content/394360/<id>/`. The launcher only lists a mod if a matching `ugc_<id>.mod` exists in your HOI4 `mod` folder. When those files go missing or break (after a launcher reset, a reinstall, or moving Steam libraries), this script rebuilds them from each mod's `descriptor.mod`.

## Requirements

Python 3.8 or newer. No third-party packages.

## Windows: double-click to run

1. Download this repository (green **Code** button, then **Download ZIP**) and extract it.
2. Double-click **`Run HOI4 Workshop Checker.bat`**.
3. It checks your mods first and changes nothing. Then it asks:
   - **Y**: create or update the ugc files
   - **P**: same as Y, and also remove ugc files for mods whose folder no longer exists
   - **N**: close without changing anything

Keep the `.bat` file in the same folder as `hoi4_ugc.py`. If Python isn't installed, the window tells you where to get it.

Windows may show a blue "Windows protected your PC" box the first time, because the file was downloaded. Click **More info**, then **Run anyway**.

To use custom folders with the `.bat`, make a shortcut to it and add the options to the end of the shortcut's **Target**, for example `--workshop-dir "D:\SteamLibrary\steamapps\workshop\content\394360"`.

## Usage from the command line

```bash
# See what's missing, outdated or orphaned (writes nothing)
python hoi4_ugc.py --check

# Create or update ugc files for every downloaded mod
python hoi4_ugc.py

# Also delete ugc files whose mod folder no longer exists (e.g. unsubscribed mods)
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
| `--check` | Report only. Exits with code 1 if any ugc file is missing or outdated, or anything could not be read. |
| `--prune` | Remove `ugc_*.mod` files whose `path=`/`archive=` points at a folder or file that no longer exists. |
| `--dry-run` | Show what would change without writing anything. |

### Statuses

- **OK**: the ugc file matches the workshop descriptor.
- **MISSING**: the mod is downloaded but has no ugc file.
- **OUTDATED**: the ugc file's name, version, supported version, workshop ID or location differs from the workshop mod. Formatting differences (key order, line endings, a trailing slash) are ignored.
- **ORPHAN**: the ugc file points at a mod folder that no longer exists, usually because you unsubscribed. `--prune` removes these.
- **KEPT**: the ugc file is for a mod that wasn't in the scanned workshop folders, but its folder still exists (for example a Steam library you didn't scan, or a local mod), or it has no location to check. It is never deleted.
- **BROKEN**: the workshop folder has no `descriptor.mod` and no `.zip`. Usually Steam hasn't finished downloading it.
- **ERROR**: a file or folder couldn't be read or written (for example a permissions problem). The rest of the mods are still processed.

## How the ugc files are built

- The mod's own `descriptor.mod` is copied, with its `path`, `archive` and `remote_file_id` replaced by the real folder location and the workshop ID from the folder name.
- Descriptors saved in older Windows encodings (cp1252) are read correctly and written back as UTF-8.
- For mods that ship only as a `.zip`, the `descriptor.mod` inside the zip is used when there is one.

## Default locations

| OS | Mod folder |
| --- | --- |
| Windows | `Documents\Paradox Interactive\Hearts of Iron IV\mod`, using your real Documents folder, even if it's moved or in OneDrive |
| Linux | `~/.local/share/Paradox Interactive/Hearts of Iron IV/mod` |
| macOS | `~/Documents/Paradox Interactive/Hearts of Iron IV/mod` |

## Tests

```bash
python -m unittest discover -s tests -v
```
