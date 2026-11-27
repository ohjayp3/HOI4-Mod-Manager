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
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

HOI4_APP_ID = "394360"
UGC_PREFIX = "ugc_"

# Keys the script owns: always removed from the workshop descriptor and
# rewritten with values that match the folder on disk.
_OWNED_KEYS = ("path", "archive", "remote_file_id")
# Keys compared when deciding whether an existing ugc file is out of date.
_COMPARED_KEYS = ("name", "version", "supported_version", "remote_file_id", "path", "archive")

_DIGITS = re.compile(r"[0-9]+")

# Tokens of Paradox script that matter for top-level key handling:
# quoted strings, comments, braces, and ``key = value`` pairs.
_TOKEN = re.compile(
    r'(?P<str>"[^"]*")'
    r"|(?P<comment>#[^\n]*)"
    r"|(?P<open>\{)"
    r"|(?P<close>\})"
    r'|(?<![\w.])(?P<key>[A-Za-z_][\w.]*)[ \t]*=[ \t]*(?P<value>"[^"]*"|[^\s{}"#=]+)?'
)

_VDF_NEW_PATH = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_VDF_OLD_PATH = re.compile(r'^\s*"[0-9]+"[ \t]+"((?:[^"\\]|\\.)*)"[ \t]*$', re.MULTILINE)


# --------------------------------------------------------------------------
# Paradox script helpers
# --------------------------------------------------------------------------

def _top_level_pairs(text: str):
    """Yield ``(key, value, start, end)`` for every ``key=value`` at brace depth 0.

    ``value`` is unquoted; it is ``None`` when the value is a ``{ ... }`` block.
    """
    depth = 0
    for m in _TOKEN.finditer(text):
        if m.group("open"):
            depth += 1
        elif m.group("close"):
            depth = max(0, depth - 1)
        elif m.group("key") and depth == 0:
            raw = m.group("value")
            value = raw[1:-1] if raw and raw.startswith('"') else raw
            yield m.group("key").lower(), value, m.start(), m.end()


def parse_descriptor(text: str) -> Dict[str, str]:
    """Top-level scalar keys of a descriptor (first occurrence wins)."""
    result: Dict[str, str] = {}
    for key, value, _, _ in _top_level_pairs(text):
        if value is not None and key not in result:
            result[key] = value
    return result


def strip_keys(text: str, keys: Iterable[str]) -> str:
    """Remove top-level ``key=value`` pairs, dropping lines left empty."""
    wanted = {k.lower() for k in keys}
    marker = "\0"
    pieces = []
    last = 0
    for key, value, start, end in _top_level_pairs(text):
        if key in wanted and value is not None:
            pieces.append(text[last:start])
            pieces.append(marker)
            last = end
    pieces.append(text[last:])
    out = "".join(pieces)
    lines = [ln for ln in out.split("\n") if not (marker in ln and ln.replace(marker, "").strip() == "")]
    return "\n".join(ln.replace(marker, "").rstrip() if marker in ln else ln for ln in lines)


def decode(data: bytes) -> str:
    """Decode descriptor bytes: UTF-8 (with or without BOM), falling back to cp1252."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = data.decode("cp1252")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_text(path: Path) -> str:
    return decode(path.read_bytes())


def absolute(path: Path) -> Path:
    """Expand ``~`` and make absolute without resolving symlinks or mapped drives."""
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def normalise_location(value: str, base: Path) -> str:
    """Comparable form of a ``path=``/``archive=`` value."""
    p = Path(value.replace("\\", "/"))
    if not p.is_absolute():
        p = base / p
    return os.path.normcase(os.path.normpath(str(p)))


# --------------------------------------------------------------------------
# Locating Steam / HOI4 folders
# --------------------------------------------------------------------------

def _windows_registry_steam_path() -> Optional[Path]:
    try:
        import winreg  # type: ignore
    except ImportError:
        return None
    for hive, subkey, name in (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ):
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value, _ = winreg.QueryValueEx(key, name)
                if value:
                    return Path(value)
        except OSError:
            continue
    return None


def default_steam_roots() -> List[Path]:
    """Common Steam install locations for the current platform."""
    home = Path.home()
    if sys.platform.startswith("win"):
        roots = []
        registry = _windows_registry_steam_path()
        if registry:
            roots.append(registry)
        roots += [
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
            home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        ]
    return roots


def parse_library_folders(vdf_text: str) -> List[Path]:
    """Extract library paths from Steam's ``libraryfolders.vdf`` (old and new formats)."""
    raw_paths = [m.group(1) for m in _VDF_NEW_PATH.finditer(vdf_text)]
    for m in _VDF_OLD_PATH.finditer(vdf_text):
        value = m.group(1)
        # Old format: "1" "D:\\SteamLibrary". Skip numeric values such as
        # app sizes ("394360" "123456") in the new format's "apps" block.
        if "/" in value or "\\" in value or ":" in value:
            raw_paths.append(value)
    paths: List[Path] = []
    for raw in raw_paths:
        p = Path(raw.replace("\\\\", "\\"))
        if p not in paths:
            paths.append(p)
    return paths


def find_workshop_dirs(steam_roots: Iterable[Path]) -> List[Path]:
    """Return every existing ``workshop/content/394360`` folder across libraries."""
    libraries: List[Path] = []
    for root in steam_roots:
        try:
            if not root.is_dir():
                continue
            libraries.append(root)
            vdf = root / "steamapps" / "libraryfolders.vdf"
            if vdf.is_file():
                libraries.extend(parse_library_folders(read_text(vdf)))
        except OSError:
            continue

    found: List[Path] = []
    seen = set()
    for lib in libraries:
        candidate = lib / "steamapps" / "workshop" / "content" / HOI4_APP_ID
        try:
            if not candidate.is_dir():
                continue
            key = os.path.normcase(str(candidate.resolve()))
        except OSError:
            continue
        if key not in seen:
            seen.add(key)
            found.append(candidate)
    return found


def _windows_documents_dir() -> Optional[Path]:
    """The real Documents folder on Windows (handles moved/OneDrive/localised folders)."""
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        CSIDL_PERSONAL = 5
        if ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_PERSONAL, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    except Exception:
        pass
    for var in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        base = os.environ.get(var)
        if base and (Path(base) / "Documents" / "Paradox Interactive").is_dir():
            return Path(base) / "Documents"
    return None


def default_mod_dir() -> Path:
    """The HOI4 user ``mod`` folder for the current platform."""
    home = Path.home()
    if sys.platform.startswith("linux"):
        return home / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV" / "mod"
    docs = home / "Documents"
    if sys.platform.startswith("win"):
        docs = _windows_documents_dir() or docs
    return docs / "Paradox Interactive" / "Hearts of Iron IV" / "mod"


# --------------------------------------------------------------------------
# Descriptor generation
# --------------------------------------------------------------------------

def _descriptor_from_zip(zip_path: Path) -> Optional[str]:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "descriptor.mod":
                    return decode(zf.read(info))
    except (zipfile.BadZipFile, OSError, KeyError):
        pass
    return None


def build_ugc_descriptor(mod_folder: Path, workshop_id: str) -> Optional[str]:
    """Build the contents of ``ugc_<id>.mod`` for one downloaded workshop mod.

    Returns ``None`` if the folder has neither a ``descriptor.mod`` nor a zip.
    Raises ``OSError`` if the folder cannot be read.
    """
    mod_folder = absolute(mod_folder)
    descriptor = mod_folder / "descriptor.mod"

    if descriptor.is_file():
        body = read_text(descriptor)
        location_line = f'path="{mod_folder.as_posix()}"'
    else:
        zips = sorted(p for p in mod_folder.glob("*.zip") if p.is_file())
        if not zips:
            return None
        # Older workshop uploads ship as a zip; use the descriptor inside it if any.
        body = None
        chosen = zips[0]
        for z in zips:
            body = _descriptor_from_zip(z)
            if body is not None:
                chosen = z
                break
        if body is None:
            body = f'name="{workshop_id}"\n'
        location_line = f'archive="{chosen.as_posix()}"'

    body = strip_keys(body, _OWNED_KEYS).strip()
    lines = [body] if body else []
    lines += [f'remote_file_id="{workshop_id}"', location_line]
    return "\n".join(lines) + "\n"


def mod_name(descriptor_text: str, fallback: str) -> str:
    return parse_descriptor(descriptor_text).get("name") or fallback


def descriptors_match(existing: str, expected: str, base: Path) -> bool:
    """Compare the keys the launcher relies on, ignoring formatting differences."""
    a, b = parse_descriptor(existing), parse_descriptor(expected)
    for key in _COMPARED_KEYS:
        va, vb = a.get(key), b.get(key)
        if key in ("path", "archive"):
            va = normalise_location(va, base) if va else None
            vb = normalise_location(vb, base) if vb else None
        if va != vb:
            return False
    return True


# --------------------------------------------------------------------------
# Checking / syncing
# --------------------------------------------------------------------------

@dataclass
class ModStatus:
    workshop_id: str
    name: str
    status: str  # ok | missing | outdated | orphan | kept | broken | error
    ugc_path: Path
    expected: Optional[str] = None
    detail: str = ""


def _orphan_status(ugc: Path, wid: str, game_dir: Path) -> ModStatus:
    """Classify a ugc file whose id was not found in the scanned workshop folders.

    It is only an orphan (safe to prune) if it names a mod location and that
    location no longer exists. Anything else is kept.
    """
    try:
        text = read_text(ugc)
    except OSError as exc:
        return ModStatus(wid, wid, "error", ugc, detail=f"cannot read: {exc}")
    info = parse_descriptor(text)
    name = info.get("name") or wid
    location = info.get("path") or info.get("archive")
    if not location:
        return ModStatus(wid, name, "kept", ugc, detail="no path= or archive= line")
    target = Path(normalise_location(location, game_dir))
    if target.exists():
        return ModStatus(wid, name, "kept", ugc, detail=f"mod still exists at {location}")
    return ModStatus(wid, name, "orphan", ugc, detail=f"{location} no longer exists")


def scan(workshop_dirs: Iterable[Path], mod_dir: Path) -> List[ModStatus]:
    mod_dir = absolute(mod_dir)
    game_dir = mod_dir.parent  # relative ugc paths are relative to the game's user folder
    results: List[ModStatus] = []
    downloaded = set()

    for wdir in workshop_dirs:
        wdir = absolute(wdir)
        try:
            folders = sorted(p for p in wdir.iterdir() if _DIGITS.fullmatch(p.name) and p.is_dir())
        except OSError as exc:
            results.append(ModStatus("-", str(wdir), "error", wdir, detail=f"cannot list folder: {exc}"))
            continue
        for folder in folders:
            wid = folder.name
            if wid in downloaded:
                continue
            downloaded.add(wid)
            ugc_path = mod_dir / f"{UGC_PREFIX}{wid}.mod"
            try:
                expected = build_ugc_descriptor(folder, wid)
                if expected is None:
                    results.append(ModStatus(wid, wid, "broken", ugc_path))
                    continue
                name = mod_name(expected, wid)
                if not ugc_path.exists():
                    status = "missing"
                elif not ugc_path.is_file():
                    results.append(ModStatus(wid, name, "error", ugc_path, detail="ugc path is not a file"))
                    continue
                elif not descriptors_match(read_text(ugc_path), expected, game_dir):
                    status = "outdated"
                else:
                    status = "ok"
                results.append(ModStatus(wid, name, status, ugc_path, expected))
            except OSError as exc:
                results.append(ModStatus(wid, wid, "error", ugc_path, detail=str(exc)))

    if mod_dir.is_dir():
        try:
            candidates = sorted(mod_dir.glob(f"{UGC_PREFIX}*.mod"))
        except OSError:
            candidates = []
        for ugc in candidates:
            wid = ugc.stem[len(UGC_PREFIX):]
            if _DIGITS.fullmatch(wid) and wid not in downloaded and ugc.is_file():
                results.append(_orphan_status(ugc, wid, game_dir))
    return results


def apply(results: Iterable[ModStatus], mod_dir: Path, prune: bool, dry_run: bool) -> int:
    """Write/remove files. Returns the number of failures."""
    failures = 0
    if not dry_run:
        absolute(mod_dir).mkdir(parents=True, exist_ok=True)
    for r in results:
        try:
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
        except OSError as exc:
            failures += 1
            print(f"  FAILED  {r.ugc_path.name}: {exc}", file=sys.stderr)
    return failures


def print_report(results: List[ModStatus]) -> None:
    labels = {
        "ok": "OK",
        "missing": "MISSING  (no ugc file yet)",
        "outdated": "OUTDATED (ugc file differs from workshop descriptor)",
        "orphan": "ORPHAN   (ugc file points at a mod folder that no longer exists; --prune removes it)",
        "kept": "KEPT     (ugc file for a mod outside the scanned workshop folders; left alone)",
        "broken": "BROKEN   (workshop folder has no descriptor.mod or zip)",
        "error": "ERROR    (could not be read or checked)",
    }
    for key in ("error", "missing", "outdated", "orphan", "kept", "broken", "ok"):
        group = [r for r in results if r.status == key]
        if not group:
            continue
        print(f"\n{labels[key]}: {len(group)}")
        for r in group:
            line = f"  {r.workshop_id:>12}  {r.name}"
            if r.detail and key in ("error", "orphan", "kept"):
                line += f"  - {r.detail}"
            print(line)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _safe_console_output() -> None:
    """Never crash on mod names the console can't display (e.g. old Windows code pages)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def main(argv: Optional[List[str]] = None) -> int:
    _safe_console_output()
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
    parser.add_argument("--prune", action="store_true",
                        help="Delete ugc files whose mod folder no longer exists.")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing.")
    args = parser.parse_args(argv)

    if args.workshop_dir:
        workshop_dirs = [absolute(d) for d in args.workshop_dir]
    else:
        roots = [absolute(d) for d in args.steam_dir] if args.steam_dir else default_steam_roots()
        workshop_dirs = find_workshop_dirs(roots)
    missing_dirs = [d for d in workshop_dirs if not d.is_dir()]
    for d in missing_dirs:
        print(f"Warning: workshop folder not found: {d}", file=sys.stderr)
    workshop_dirs = [d for d in workshop_dirs if d.is_dir()]
    if not workshop_dirs:
        print(f"Could not find a HOI4 workshop folder (steamapps/workshop/content/{HOI4_APP_ID}).\n"
              "Pass it with --workshop-dir.", file=sys.stderr)
        return 2

    mod_dir = absolute(args.mod_dir) if args.mod_dir else default_mod_dir()
    print("Workshop folder(s):")
    for d in workshop_dirs:
        print(f"  {d}")
    print(f"Mod folder:\n  {mod_dir}")
    if not mod_dir.is_dir():
        print("  (does not exist yet)")

    results = scan(workshop_dirs, mod_dir)
    print_report(results)
    had_errors = any(r.status == "error" for r in results)

    if args.check:
        needs_work = any(r.status in ("missing", "outdated") for r in results)
        return 1 if (needs_work or had_errors) else 0

    pending = [r for r in results if r.status in ("missing", "outdated") or (args.prune and r.status == "orphan")]
    if not pending:
        print("\nNothing to do - all downloaded mods have up-to-date ugc files.")
        return 1 if had_errors else 0
    print("\nDry run - would:" if args.dry_run else "\nApplying:")
    failures = apply(results, mod_dir, prune=args.prune, dry_run=args.dry_run)
    return 1 if (failures or had_errors) else 0


if __name__ == "__main__":
    sys.exit(main())
