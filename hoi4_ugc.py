#!/usr/bin/env python3
"""Hearts of Iron IV Steam Workshop checker.

Scans the Steam Workshop download folder for Hearts of Iron IV (app 394360)
and creates the matching ``ugc_<id>.mod`` descriptor files in the game's
``mod`` folder so the Paradox launcher can see every downloaded mod.

It can also report on (``--check``) or clean up (``--prune``) descriptor files
that are missing, out of date, or point at mods that are no longer downloaded.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

HOI4_APP_ID = "394360"
UGC_PREFIX = "ugc_"

_PATH_LINE = re.compile(r"^[ \t]*(path|archive)[ \t]*=.*(\r?\n|$)", re.MULTILINE | re.IGNORECASE)
_REMOTE_ID = re.compile(r"^[ \t]*remote_file_id[ \t]*=", re.MULTILINE | re.IGNORECASE)
_NAME = re.compile(r'^[ \t]*name[ \t]*=[ \t]*"([^"]*)"', re.MULTILINE | re.IGNORECASE)
_VDF_PATH = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"')


# --------------------------------------------------------------------------
# Locating Steam / HOI4 folders
# --------------------------------------------------------------------------

def default_steam_roots() -> List[Path]:
    """Common Steam install locations for the current platform."""
    home = Path.home()
    if sys.platform.startswith("win"):
        roots = [
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam",
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Steam",
        ]
    elif sys.platform == "darwin":
        roots = [home / "Library" / "Application Support" / "Steam"]
    else:
        roots = [
            home / ".local" / "share" / "Steam",
            home / ".steam" / "steam",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        ]
    return roots


def parse_library_folders(vdf_text: str) -> List[Path]:
    """Extract library paths from Steam's ``libraryfolders.vdf``."""
    paths = []
    for match in _VDF_PATH.finditer(vdf_text):
        raw = match.group(1).replace("\\\\", "\\")
        paths.append(Path(raw))
    return paths


def find_workshop_dirs(steam_roots: Iterable[Path]) -> List[Path]:
    """Return every existing ``workshop/content/394360`` folder across libraries."""
    libraries: List[Path] = []
    for root in steam_roots:
        if not root.is_dir():
            continue
        libraries.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            libraries.extend(parse_library_folders(vdf.read_text(encoding="utf-8", errors="replace")))

    found: List[Path] = []
    seen = set()
    for lib in libraries:
        candidate = lib / "steamapps" / "workshop" / "content" / HOI4_APP_ID
        key = os.path.normcase(str(candidate.resolve())) if candidate.exists() else None
        if key and key not in seen and candidate.is_dir():
            seen.add(key)
            found.append(candidate)
    return found


def default_mod_dir() -> Path:
    """The HOI4 user ``mod`` folder for the current platform."""
    home = Path.home()
    if sys.platform.startswith("linux"):
        return home / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV" / "mod"
    docs = home / "Documents"
    if sys.platform.startswith("win"):
        # Respect a relocated / OneDrive "Documents" folder if it exists.
        onedrive = os.environ.get("OneDrive")
        if onedrive and (Path(onedrive) / "Documents" / "Paradox Interactive").is_dir():
            docs = Path(onedrive) / "Documents"
    return docs / "Paradox Interactive" / "Hearts of Iron IV" / "mod"


# --------------------------------------------------------------------------
# Descriptor generation
# --------------------------------------------------------------------------

def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def build_ugc_descriptor(mod_folder: Path, workshop_id: str) -> Optional[str]:
    """Build the contents of ``ugc_<id>.mod`` for one downloaded workshop mod.

    Returns ``None`` if the folder has neither a ``descriptor.mod`` nor a zip.
    """
    descriptor = mod_folder / "descriptor.mod"
    zips = sorted(mod_folder.glob("*.zip"))

    if descriptor.is_file():
        body = read_text(descriptor)
        location_line = f'path="{mod_folder.as_posix()}"'
    elif zips:
        # Older workshop uploads ship as a zip without a loose descriptor.
        body = f'name="{workshop_id}"\n'
        location_line = f'archive="{zips[0].as_posix()}"'
    else:
        return None

    body = _PATH_LINE.sub("", body).rstrip()
    if not _REMOTE_ID.search(body):
        body += f'\nremote_file_id="{workshop_id}"'
    return f"{body}\n{location_line}\n".lstrip("\n")


def mod_name(descriptor_text: str, fallback: str) -> str:
    m = _NAME.search(descriptor_text)
    return m.group(1) if m else fallback


# --------------------------------------------------------------------------
# Checking / syncing
# --------------------------------------------------------------------------

@dataclass
class ModStatus:
    workshop_id: str
    name: str
    status: str  # ok | missing | outdated | orphan | broken
    ugc_path: Path
    expected: Optional[str] = None


def scan(workshop_dirs: Iterable[Path], mod_dir: Path) -> List[ModStatus]:
    results: List[ModStatus] = []
    downloaded = set()

    for wdir in workshop_dirs:
        for folder in sorted(p for p in wdir.iterdir() if p.is_dir() and p.name.isdigit()):
            wid = folder.name
            if wid in downloaded:
                continue
            downloaded.add(wid)
            ugc_path = mod_dir / f"{UGC_PREFIX}{wid}.mod"
            expected = build_ugc_descriptor(folder, wid)
            if expected is None:
                results.append(ModStatus(wid, wid, "broken", ugc_path))
                continue
            name = mod_name(expected, wid)
            if not ugc_path.is_file():
                status = "missing"
            elif read_text(ugc_path).replace("\r\n", "\n").strip() != expected.strip():
                status = "outdated"
            else:
                status = "ok"
            results.append(ModStatus(wid, name, status, ugc_path, expected))

    if mod_dir.is_dir():
        for ugc in sorted(mod_dir.glob(f"{UGC_PREFIX}*.mod")):
            wid = ugc.stem[len(UGC_PREFIX):]
            if wid.isdigit() and wid not in downloaded:
                results.append(ModStatus(wid, mod_name(read_text(ugc), wid), "orphan", ugc))
    return results


def apply(results: Iterable[ModStatus], mod_dir: Path, prune: bool, dry_run: bool) -> None:
    if not dry_run:
        mod_dir.mkdir(parents=True, exist_ok=True)
    for r in results:
        if r.status in ("missing", "outdated") and r.expected is not None:
            action = "create" if r.status == "missing" else "update"
            print(f"  {action:7} {r.ugc_path.name}  ({r.name})")
            if not dry_run:
                with open(r.ugc_path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(r.expected)
        elif r.status == "orphan" and prune:
            print(f"  remove  {r.ugc_path.name}  ({r.name})")
            if not dry_run:
                r.ugc_path.unlink()


def print_report(results: List[ModStatus]) -> None:
    labels = {
        "ok": "OK",
        "missing": "MISSING  (no ugc file yet)",
        "outdated": "OUTDATED (ugc file differs from workshop descriptor)",
        "orphan": "ORPHAN   (ugc file but mod not downloaded / unsubscribed)",
        "broken": "BROKEN   (workshop folder has no descriptor.mod or zip)",
    }
    for key in ("missing", "outdated", "orphan", "broken", "ok"):
        group = [r for r in results if r.status == key]
        if not group:
            continue
        print(f"\n{labels[key]}: {len(group)}")
        for r in group:
            print(f"  {r.workshop_id:>12}  {r.name}")


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Create ugc_<id>.mod files for Hearts of Iron IV workshop mods you have downloaded."
    )
    parser.add_argument("--workshop-dir", type=Path, action="append",
                        help=f"Path to steamapps/workshop/content/{HOI4_APP_ID} (repeatable). Auto-detected if omitted.")
    parser.add_argument("--steam-dir", type=Path, action="append",
                        help="Steam install folder to search (repeatable). Used for auto-detection.")
    parser.add_argument("--mod-dir", type=Path, default=None,
                        help="HOI4 user mod folder (default: Documents/Paradox Interactive/Hearts of Iron IV/mod).")
    parser.add_argument("--check", action="store_true", help="Only report status; do not write anything.")
    parser.add_argument("--prune", action="store_true", help="Delete ugc files for mods that are no longer downloaded.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing.")
    args = parser.parse_args(argv)

    workshop_dirs = args.workshop_dir or find_workshop_dirs(args.steam_dir or default_steam_roots())
    workshop_dirs = [d for d in workshop_dirs if d.is_dir()]
    if not workshop_dirs:
        print(f"Could not find a HOI4 workshop folder (steamapps/workshop/content/{HOI4_APP_ID}).\n"
              "Pass it with --workshop-dir.", file=sys.stderr)
        return 2

    mod_dir = args.mod_dir or default_mod_dir()
    print("Workshop folder(s):")
    for d in workshop_dirs:
        print(f"  {d}")
    print(f"Mod folder:\n  {mod_dir}")

    results = scan(workshop_dirs, mod_dir)
    print_report(results)

    if args.check:
        return 1 if any(r.status in ("missing", "outdated") for r in results) else 0

    pending = [r for r in results if r.status in ("missing", "outdated") or (args.prune and r.status == "orphan")]
    if not pending:
        print("\nNothing to do - all downloaded mods have up-to-date ugc files.")
        return 0
    print("\nDry run - would:" if args.dry_run else "\nApplying:")
    apply(results, mod_dir, prune=args.prune, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
