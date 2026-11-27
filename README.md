# Hearts-of-Iron-Steam-Workshop-Checker

Creates `ugc_<id>.mod` files for the Hearts of Iron IV Steam Workshop mods you have downloaded, so the Paradox launcher picks them all up.

Steam downloads workshop mods to `steamapps/workshop/content/394360/<id>/`. The launcher only lists a mod if a matching `ugc_<id>.mod` exists in your HOI4 `mod` folder. When those files go missing or break (after a launcher reset, a reinstall, or moving Steam libraries), this script rebuilds them from each mod's `descriptor.mod`.

## Requirements

Python 3.8 or newer. No third-party packages.

## Usage

```bash
# See what's missing, outdated or orphaned (writes nothing)
python hoi4_ugc.py --check

# Create or update ugc files for every downloaded mod
python hoi4_ugc.py

# Also delete ugc files for mods you've unsubscribed from
python hoi4_ugc.py --prune

# Preview changes without writing
python hoi4_ugc.py --prune --dry-run
```

The script finds your Steam libraries on its own, including extra library folders listed in `libraryfolders.vdf`. If that fails, pass the paths yourself:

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
| `--check` | Report only. Exits with code 1 if any ugc file is missing or outdated. |
| `--prune` | Remove `ugc_*.mod` files whose mod is no longer downloaded. |
| `--dry-run` | Show what would change without writing anything. |

### Statuses

- **OK**: the ugc file matches the workshop descriptor.
- **MISSING**: the mod is downloaded but has no ugc file.
- **OUTDATED**: the ugc file differs from the descriptor, for example a wrong `path` or an older mod version.
- **ORPHAN**: a ugc file exists, but the mod is no longer downloaded. `--prune` removes these.
- **BROKEN**: the workshop folder has no `descriptor.mod` and no `.zip`. Usually Steam hasn't finished downloading it.

## Default locations

| OS | Mod folder |
| --- | --- |
| Windows | `Documents\Paradox Interactive\Hearts of Iron IV\mod` (OneDrive Documents is also detected) |
| Linux | `~/.local/share/Paradox Interactive/Hearts of Iron IV/mod` |
| macOS | `~/Documents/Paradox Interactive/Hearts of Iron IV/mod` |

## Tests

```bash
python -m unittest discover -s tests -v
```
