#!/usr/bin/env python3
"""HOI4 Mod Manager: Hearts of Iron IV Steam Workshop mods for the launcher.

Scans the Steam Workshop download folder for Hearts of Iron IV (app 394360)
and creates the matching ``ugc_<id>.mod`` descriptor files in the game's
``mod`` folder so the Paradox launcher can see every downloaded mod.

It can also report on (``--check``) or clean up (``--prune``) descriptor files
that are missing, out of date, or point at mods that are no longer downloaded.
Files are never deleted or overwritten without a backup copy being kept.

The same module also reads the Paradox launcher's playsets, can switch mods on and off
in them (only the on/off value of one mod, in one transaction, with a full backup of the
launcher's database first and an undo record), and can reset the launcher's
``distPlatform`` setting in ``launcher-settings.json`` when that option is on.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import sys
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, TextIO, Tuple

HOI4_APP_ID = "394360"
UGC_PREFIX = "ugc_"
BACKUP_DIR_NAME = "ugc_backups"

# Exit codes (also used by "Run HOI4 Mod Manager.bat").
EXIT_OK = 0
EXIT_ATTENTION = 1      # --check found work to do, or some mods had errors
EXIT_USAGE = 2          # bad command-line options (argparse)
EXIT_NO_WORKSHOP = 3    # no HOI4 workshop folder found
EXIT_NO_MOD_DIR = 4     # the HOI4 mod folder does not exist (use --create-mod-dir)
EXIT_FAILED = 5         # a file problem stopped the whole run

# Keys the script owns: always dropped from the workshop descriptor and
# rewritten with values that match the folder on disk.
_OWNED_KEYS = ("path", "archive", "remote_file_id")
_LOCATION_KEYS = ("path", "archive")

_DIGITS = re.compile(r"[0-9]+")

_VDF_NEW_PATH = re.compile(r'"path"\s+"((?:[^"\\]|\\.)*)"', re.IGNORECASE)
_VDF_OLD_PATH = re.compile(r'^\s*"[0-9]+"[ \t]+"((?:[^"\\]|\\.)*)"[ \t]*$', re.MULTILINE)


# --------------------------------------------------------------------------
# Paradox script parsing
# --------------------------------------------------------------------------

_TOKEN = re.compile(
    r"(?P<ws>\s+)"
    r"|(?P<comment>\#[^\n]*)"
    r'|(?P<str>"(?:[^"\\]|\\.)*")'
    r"|(?P<open>\{)"
    r"|(?P<close>\})"
    r"|(?P<eq>=)"
    r'|(?P<word>[^\s{}="\#]+)'
)


@dataclass
class _Tok:
    kind: str
    text: str
    start: int
    end: int
    repaired: bool = False  # a string whose closing quote was missing


@dataclass
class Pair:
    """One top-level ``key = value`` entry of a descriptor."""
    key: str                 # as written
    value: Optional[str]     # unescaped scalar value; None for a { } block
    raw: str                 # the value exactly as written in the source
    canon: str               # formatting-independent form, for comparisons


def _unescape(quoted: str) -> str:
    # Only \" is treated as an escape: Windows paths such as "C:\Users\..." or
    # "\\server\share" must keep their backslashes.
    return quoted[1:-1].replace('\\"', '"')


def _canon_token(tok: _Tok) -> str:
    return '"' + _unescape(tok.text) + '"' if tok.kind == "str" else tok.text


# A quoted string that runs onto a line starting with "key=" almost certainly
# lost its closing quote (e.g. name="Foo  or  picture="thumb\").
_SWALLOWED_KEY = re.compile(r"\n[ \t]*[A-Za-z_][\w.]*[ \t]*=")


def _tokenize(text: str) -> Tuple[List[_Tok], List[str]]:
    """Return the significant tokens, plus problems found while lexing."""
    tokens: List[_Tok] = []
    problems: List[str] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        kind = m.lastgroup if m else None
        if m is None or (kind == "str" and _SWALLOWED_KEY.search(m.group())):
            if text[pos] != '"':
                snippet = text[pos:pos + 20].split("\n")[0]
                problems.append(f"unreadable text starting at '{snippet}'")
                break
            # Unclosed quote: end the string at the end of its line and carry on.
            eol = text.find("\n", pos)
            eol = len(text) if eol == -1 else eol
            value = text[pos + 1:eol].rstrip()
            if value.endswith('"'):
                value = value[:-1]
            value = value.rstrip("\\").replace('"', "'")
            problems.append(f"missing closing quote in \"{value[:30]}\"")
            tokens.append(_Tok("str", f'"{value}"', pos, eol, repaired=True))
            pos = eol
            continue
        if kind not in ("ws", "comment"):
            tokens.append(_Tok(kind or "", m.group(), m.start(), m.end()))
        pos = m.end()
    return tokens, problems


def parse_pairs(text: str) -> Tuple[List[Pair], List[str]]:
    """Parse the top-level ``key=value`` pairs of a descriptor.

    Returns the pairs that could be read and a list of problems for anything
    that could not (unclosed blocks or quotes, stray words, ...).
    """
    toks, problems = _tokenize(text)
    pairs: List[Pair] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        is_key = t.kind in ("word", "str") and i + 1 < len(toks) and toks[i + 1].kind == "eq"
        if not is_key:
            problems.append(f"unexpected '{t.text[:30]}'")
            i += 1
            continue
        key = _unescape(t.text) if t.kind == "str" else t.text
        if i + 2 >= len(toks):
            problems.append(f"'{key}=' has no value")
            break
        v = toks[i + 2]
        if v.kind in ("word", "str"):
            value = _unescape(v.text) if v.kind == "str" else v.text
            pairs.append(Pair(key, value, v.text, value))
            i += 3
            continue
        if v.kind == "open":
            depth = 0
            j = i + 2
            while j < len(toks):
                if toks[j].kind == "open":
                    depth += 1
                elif toks[j].kind == "close":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j >= len(toks):
                problems.append(f"the '{key}' block is never closed")
                break
            block = toks[i + 2:j + 1]
            if any(x.repaired for x in block):
                raw = " ".join(x.text for x in block)  # source text has a broken quote
            else:
                raw = text[v.start:toks[j].end]
            canon = " ".join(_canon_token(x) for x in block)
            pairs.append(Pair(key, None, raw, canon))
            i = j + 1
            continue
        problems.append(f"unexpected '{v.text[:30]}' after '{key}='")
        i += 3
    return pairs, problems


def parse_descriptor(text: str) -> Dict[str, str]:
    """Top-level scalar keys of a descriptor, lower-cased (first occurrence wins)."""
    result: Dict[str, str] = {}
    for p in parse_pairs(text)[0]:
        if p.value is not None and p.key.lower() not in result:
            result[p.key.lower()] = p.value
    return result


def decode(data: bytes) -> str:
    """Decode descriptor bytes: UTF-16 (with BOM), UTF-8 (with or without BOM), else cp1252."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    elif len(data) >= 4 and data[1:2] == b"\x00" and data[3:4] == b"\x00" and data[0:1] != b"\x00":
        text = data.decode("utf-16-le", errors="replace")  # UTF-16 LE without a BOM
    elif len(data) >= 4 and data[0:1] == b"\x00" and data[2:3] == b"\x00" and data[1:2] != b"\x00":
        text = data.decode("utf-16-be", errors="replace")  # UTF-16 BE without a BOM
    else:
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


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

def absolute(path: Path) -> Path:
    """Expand ``~`` and make absolute without resolving symlinks or mapped drives."""
    return Path(os.path.abspath(os.path.expanduser(str(path))))


def normalise_location(value: str, base: Path) -> str:
    """Comparable form of a ``path=``/``archive=`` value (only for comparing, never for disk access)."""
    p = Path(value.replace("\\", "/"))
    if not p.is_absolute():
        p = base / p
    return os.path.normcase(os.path.normpath(str(p)))


def location_on_disk(value: str, base: Path) -> Path:
    """The path a ``path=``/``archive=`` value refers to, for checking it exists."""
    if os.sep == "/":
        value = value.replace("\\", "/")  # a .mod file written on Windows ("mod\\mine")
    p = Path(value)
    return p if p.is_absolute() else base / p


def _is_inside(norm_path: str, norm_dirs: Iterable[str]) -> bool:
    return any(norm_path == d or norm_path.startswith(d.rstrip(os.sep) + os.sep) for d in norm_dirs)


def _exists(path: Path) -> Optional[bool]:
    """``path.exists()``, or None if it could not be checked (permissions, drive errors)."""
    try:
        return path.exists()
    except OSError:
        return None


def describe_os_error(exc: BaseException) -> str:
    msg = str(exc) if isinstance(exc, OSError) else f"{type(exc).__name__}: {exc}"
    if isinstance(exc, PermissionError) and sys.platform.startswith("win"):
        msg += (
            "\n    Windows blocked this. If 'Controlled folder access' (ransomware protection) is on in"
            "\n    Windows Security, allow python.exe through it, or check the file is not read-only."
        )
    return msg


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
        except OSError:
            continue
        if value:
            # SteamPath is usually all lower-case; restore the real spelling.
            return real_case(Path(value))
    return None


def real_case(path: Path) -> Path:
    """The on-disk spelling of each part of ``path``.

    Unlike ``resolve()`` this never follows junctions or symlinks and never
    turns a mapped drive into a network path. Parts that can't be listed are
    kept as given.
    """
    parts = path.parts
    if not parts:
        return path
    current = Path(parts[0])
    for part in parts[1:]:
        try:
            names = os.listdir(str(current))
        except OSError:
            names = []
        if part not in names:
            matches = [n for n in names if n.lower() == part.lower()]
            if len(matches) == 1:
                part = matches[0]
        current = current / part
    return current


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


@dataclass
class Discovery:
    workshop_dirs: List[Path] = field(default_factory=list)
    unreachable_libraries: List[Path] = field(default_factory=list)
    # Reachable libraries whose HOI4 workshop folder is gone (every mod there unsubscribed).
    emptied_workshop_dirs: List[Path] = field(default_factory=list)
    # Every reachable Steam library (used to find the game itself).
    libraries: List[Path] = field(default_factory=list)


def discover(steam_roots: Iterable[Path]) -> Discovery:
    """Find every HOI4 workshop folder, and note Steam libraries that can't be reached."""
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

    result = Discovery()
    seen = set()
    for lib in libraries:
        try:
            if not lib.is_dir():
                if lib not in result.unreachable_libraries:
                    result.unreachable_libraries.append(lib)
                continue
            candidate = lib / "steamapps" / "workshop" / "content" / HOI4_APP_ID
            if not candidate.is_dir():
                if (lib / "steamapps").is_dir() and candidate not in result.emptied_workshop_dirs:
                    result.emptied_workshop_dirs.append(candidate)
                continue
            key = os.path.normcase(str(candidate.resolve()))
        except OSError:
            if lib not in result.unreachable_libraries:
                result.unreachable_libraries.append(lib)
            continue
        if key not in seen:
            seen.add(key)
            result.workshop_dirs.append(candidate)
    for lib in libraries:
        if lib not in result.libraries and lib not in result.unreachable_libraries and _exists(lib):
            result.libraries.append(lib)
    return result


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
    tail = Path("Paradox Interactive") / "Hearts of Iron IV" / "mod"
    if sys.platform.startswith("linux"):
        candidates = [
            home / ".local" / "share" / tail,
            # Flatpak and Snap Steam keep the game's user data inside their sandbox.
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / tail,
            home / "snap" / "steam" / "common" / ".local" / "share" / tail,
        ]
        for c in candidates:
            if c.parent.is_dir():
                return c
        return candidates[0]
    docs = home / "Documents"
    if sys.platform.startswith("win"):
        docs = _windows_documents_dir() or docs
    return docs / tail


# --------------------------------------------------------------------------
# Game version
# --------------------------------------------------------------------------

_VERSION_NUMBERS = re.compile(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?")
_ACF_INSTALLDIR = re.compile(r'"installdir"\s+"((?:[^"\\]|\\.)*)"', re.IGNORECASE)


def library_of(workshop_dir: Path) -> Path:
    """The Steam library folder that contains a ``steamapps/workshop/content/394360`` folder."""
    return absolute(workshop_dir).parents[3]


GAME_FOLDER_NAME = "Hearts of Iron IV"


def is_game_dir(path: Path) -> bool:
    """True if ``path`` looks like a Hearts of Iron IV install (it has the launcher's settings file)."""
    return bool(_exists(path / "launcher-settings.json"))


def _windows_gog_game_dirs() -> List[Path]:
    """HOI4 installs recorded by GOG (GOG Galaxy or the GOG offline installer) in the registry."""
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    found: List[Path] = []
    for subkey in (r"SOFTWARE\WOW6432Node\GOG.com\Games", r"SOFTWARE\GOG.com\Games"):
        try:
            games = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey)
        except OSError:
            continue
        with games:
            index = 0
            while True:
                try:
                    game_id = winreg.EnumKey(games, index)
                except OSError:
                    break
                index += 1
                try:
                    with winreg.OpenKey(games, game_id) as game:
                        title = str(winreg.QueryValueEx(game, "gameName")[0])
                        path = str(winreg.QueryValueEx(game, "path")[0])
                except OSError:
                    continue
                if GAME_FOLDER_NAME.lower() in title.lower() and path and Path(path) not in found:
                    found.append(Path(path))
    return found


def default_game_dirs() -> List[Path]:
    """Likely install folders outside Steam (GOG and other launchers)."""
    home = Path.home()
    if sys.platform.startswith("win"):
        dirs = _windows_gog_game_dirs()
        drive = os.environ.get("SystemDrive", "C:") + "\\"
        dirs.append(Path(drive) / "GOG Games" / GAME_FOLDER_NAME)
        for var in ("PROGRAMFILES(X86)", "PROGRAMFILES"):
            base = os.environ.get(var)
            if base:
                dirs.append(Path(base) / "GOG Galaxy" / "Games" / GAME_FOLDER_NAME)
        return dirs
    if sys.platform == "darwin":
        return [home / "Applications" / GAME_FOLDER_NAME, Path("/Applications") / GAME_FOLDER_NAME]
    return [home / "GOG Games" / GAME_FOLDER_NAME, home / "Games" / "Heroic" / GAME_FOLDER_NAME,
            home / "Games" / GAME_FOLDER_NAME]


def find_game_dirs(libraries: Iterable[Path], extra_dirs: Iterable[Path] = ()) -> List[Path]:
    """Hearts of Iron IV install folders in the given Steam libraries, then in ``extra_dirs``."""
    found: List[Path] = []
    for lib in libraries:
        steamapps = lib / "steamapps"
        names = ["Hearts of Iron IV"]
        try:
            manifest = steamapps / f"appmanifest_{HOI4_APP_ID}.acf"
            if manifest.is_file():
                m = _ACF_INSTALLDIR.search(read_text(manifest))
                if m:
                    names.insert(0, m.group(1))
        except OSError:
            pass
        for name in names:
            game = steamapps / "common" / name
            if is_game_dir(game) and game not in found:
                found.append(game)
                break
    for game in extra_dirs:
        if is_game_dir(game) and game not in found:
            found.append(game)
    return found


def read_game_version(game_dir: Path) -> Optional[str]:
    """The game version from the launcher's own settings file, e.g. ``"1.14.8"``."""
    try:
        data = json.loads(read_text(game_dir / "launcher-settings.json"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("rawVersion", "version"):
        value = data.get(key)
        if isinstance(value, str):
            m = _VERSION_NUMBERS.search(value)
            if m:
                return ".".join(g for g in m.groups() if g is not None)
    return None


_PLATFORM_VALUE = re.compile(rb'("distPlatform"\s*:\s*")([^"\\]*)(")')


def read_launcher_platform(game_dir: Path) -> Optional[str]:
    """The launcher's ``distPlatform`` setting (e.g. ``"steam"`` or ``"gog"``), or None."""
    try:
        data = json.loads(read_text(game_dir / "launcher-settings.json"))
    except (OSError, ValueError):
        return None
    value = data.get("distPlatform") if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def set_launcher_platform(game_dir: Path, platform: str, backup_dir: Path) -> Optional[Path]:
    """Set the launcher's ``distPlatform`` to ``platform``, changing nothing else in the file.

    A copy of the original is saved in ``backup_dir`` first. Returns the backup's
    path, or None when the setting already had that value. Raises ``OSError``
    if the file can't be read or written and ``ValueError`` if it has no
    ``distPlatform`` setting.
    """
    path = game_dir / "launcher-settings.json"
    data = path.read_bytes()
    m = _PLATFORM_VALUE.search(data)
    if not m:
        raise ValueError("launcher-settings.json has no distPlatform setting")
    if m.group(2).decode("utf-8", "replace") == platform:
        return None
    updated = data[:m.start(2)] + platform.encode("utf-8") + data[m.end(2):]
    json.loads(decode(updated))  # never write a file the launcher couldn't read
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = _run_stamp(backup_dir)
    backup = backup_dir / f"launcher-settings.{stamp}.json.bak"
    n = 2
    while backup.exists():
        backup = backup_dir / f"launcher-settings.{stamp}-{n}.json.bak"
        n += 1
    backup.write_bytes(data)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(updated)
        os.replace(str(tmp), str(path))
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return backup


def in_steam_library(game_dir: Path) -> bool:
    """True for a game folder inside a Steam library (…/steamapps/common/…)."""
    parts = [p.lower() for p in absolute(game_dir).parts]
    return any(a == "steamapps" and b == "common" for a, b in zip(parts, parts[1:]))


def detect_game_version(libraries: Iterable[Path],
                        extra_dirs: Optional[Iterable[Path]] = None) -> Optional[Tuple[str, Path]]:
    """``(version, game folder)`` for the first HOI4 install found (Steam, then GOG and others), or None."""
    extra = default_game_dirs() if extra_dirs is None else extra_dirs
    for game in find_game_dirs(libraries, extra):
        version = read_game_version(game)
        if version:
            return version, game
    return None


def version_compat(supported: Optional[str], game: Optional[str]) -> str:
    """Compare a mod's ``supported_version`` with the game version.

    Returns ``"match"``, ``"older"`` (made for an older game), ``"newer"``
    (needs a newer game) or ``"unknown"``. ``*`` and ``x`` match anything,
    so ``1.14.*`` matches ``1.14.8``.
    """
    if not supported or not game:
        return "unknown"
    wanted = re.findall(r"\d+|\*|x", supported.lower().lstrip("v"))
    have = [int(n) for n in re.findall(r"\d+", game)]
    if not wanted or not have:
        return "unknown"
    for i, part in enumerate(wanted):
        if part in ("*", "x") or i >= len(have):
            return "match"
        if int(part) < have[i]:
            return "older"
        if int(part) > have[i]:
            return "newer"
    return "match"


# --------------------------------------------------------------------------
# Descriptor generation and comparison
# --------------------------------------------------------------------------

def _descriptor_from_zip(zip_path: Path) -> Optional[str]:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == "descriptor.mod":
                    return decode(zf.read(info))
    except Exception:  # encrypted entries, unsupported compression, corrupt data, ...
        pass
    return None


def choose_zip(mod_folder: Path) -> Optional[Tuple[Path, Optional[str]]]:
    """For a mod shipped as a zip (older uploads): the zip the game is pointed at, and its
    descriptor text. That is the first zip, by name, with a descriptor.mod inside, else the first zip."""
    zips = sorted(p for p in mod_folder.glob("*.zip") if p.is_file())
    for z in zips:
        inner = _descriptor_from_zip(z)
        if inner is not None:
            return z, inner
    return (zips[0], None) if zips else None


# Folders a mod's game files live in. A lone ``.mod`` file is only taken as the mod's descriptor when
# one of these sits right next to it (otherwise the mod may be the old "X.mod + X/ folder" layout, whose
# files are one level down and which the launcher file would then point at wrongly).
_CONTENT_FOLDERS = frozenset((
    "common", "events", "gfx", "interface", "localisation", "localization", "map", "history", "music",
    "sound", "portraits", "tutorial", "flags", "fonts", "gui", "script", "dlc_metadata"))
MAX_DESCRIPTOR_BYTES = 2_000_000


def only_mod_file(mod_folder: Path) -> Optional[Path]:
    """For a mod whose descriptor isn't called ``descriptor.mod`` (some uploads name it after the mod):
    the one ``.mod`` file in the mod's top folder, or None if there isn't exactly one, it's hidden or
    huge, or the mod has no game folders (common, events, gfx, ...) next to it."""
    try:
        files = [p for p in mod_folder.glob("*.mod") if p.is_file() and not p.name.startswith(".")]
        if len(files) != 1 or files[0].stat().st_size > MAX_DESCRIPTOR_BYTES:
            return None
        if not any(p.is_dir() and p.name.lower() in _CONTENT_FOLDERS for p in mod_folder.iterdir()):
            return None
    except OSError:
        return None
    return files[0]


def build_descriptor(mod_folder: Path, workshop_id: str) -> Optional[Tuple[str, List[str]]]:
    """Build the contents of ``ugc_<id>.mod`` for one downloaded workshop mod.

    Returns ``(text, problems)``, or ``None`` if the folder has neither a
    ``descriptor.mod`` (or a single other ``.mod`` file) nor a zip. ``problems`` lists parts of a malformed
    descriptor that had to be left out. Raises ``OSError`` if the folder can't be read.
    """
    mod_folder = absolute(mod_folder)
    descriptor = mod_folder / "descriptor.mod"

    if descriptor.is_file():
        body = read_text(descriptor)
        location_line = f'path="{mod_folder.as_posix()}"'
    else:
        found = choose_zip(mod_folder)
        if found is not None:
            chosen, inner = found
            body = inner or ""
            location_line = f'archive="{chosen.as_posix()}"'
        else:
            other = only_mod_file(mod_folder)  # a descriptor with another name
            if other is None:
                return None
            body = read_text(other)
            location_line = f'path="{mod_folder.as_posix()}"'

    pairs, problems = parse_pairs(body)
    def keep(p: Pair) -> bool:
        key = p.key.lower()
        if key in _OWNED_KEYS:
            return False
        return key != "name" or bool(p.value and p.value.strip())  # drop blank/block names

    kept = [p for p in pairs if keep(p)]
    lines = [f"{p.key}={p.raw}" for p in kept]
    if not any(p.key.lower() == "name" for p in kept):
        lines.insert(0, f'name="{workshop_id}"')
    lines += [f'remote_file_id="{workshop_id}"', location_line]
    return "\n".join(lines) + "\n", problems


def build_ugc_descriptor(mod_folder: Path, workshop_id: str) -> Optional[str]:
    built = build_descriptor(mod_folder, workshop_id)
    return built[0] if built else None


def mod_name(descriptor_text: str, fallback: str) -> str:
    return parse_descriptor(descriptor_text).get("name") or fallback


def _signature(text: str, base: Path):
    pairs, _ = parse_pairs(text)
    entries = []
    locations: Dict[str, str] = {}
    for p in pairs:
        key = p.key.lower()
        if key in _LOCATION_KEYS:
            if p.value is not None and key not in locations:
                locations[key] = normalise_location(p.value, base)
        else:
            entries.append((key, p.canon))
    return sorted(entries), locations


def descriptors_match(existing: str, expected: str, base: Path) -> bool:
    """True if two descriptors say the same thing, ignoring key order, formatting and comments."""
    return _signature(existing, base) == _signature(expected, base)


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
    problems: List[str] = field(default_factory=list)
    old_location: Optional[str] = None
    supported_version: Optional[str] = None   # the game version the mod says it is made for
    mod_folder: Optional[Path] = None         # the downloaded workshop folder, for workshop mods


def _orphan_status(ugc: Path, wid: str, game_dir: Path, scanned: List[str]) -> ModStatus:
    """Classify a ugc file whose id was not found in the scanned workshop folders.

    It is only an orphan (safe to prune) if it points inside one of the
    workshop folders that was actually scanned and that location is gone.
    Anything else (another library, a disconnected drive, a local mod) is kept.
    """
    try:
        text = read_text(ugc)
    except OSError as exc:
        return ModStatus(wid, wid, "error", ugc, detail=f"cannot read: {describe_os_error(exc)}")
    info = parse_descriptor(text)
    name = info.get("name") or wid
    location = info.get("path") or info.get("archive")
    if not location:
        return ModStatus(wid, name, "kept", ugc, detail="no path= or archive= line")
    if not _is_inside(normalise_location(location, game_dir), scanned):
        return ModStatus(wid, name, "kept", ugc,
                         detail=f"not in a scanned workshop folder: {location}")
    exists = _exists(location_on_disk(location, game_dir))
    if exists is None:
        return ModStatus(wid, name, "kept", ugc, detail=f"could not check {location}")
    if exists:
        return ModStatus(wid, name, "kept", ugc, detail=f"mod still exists at {location}")
    return ModStatus(wid, name, "orphan", ugc, detail=f"{location} no longer exists")


def scan(workshop_dirs: Iterable[Path], mod_dir: Path,
         emptied_dirs: Iterable[Path] = ()) -> List[ModStatus]:
    """Check every downloaded mod and every ugc file.

    ``emptied_dirs`` are workshop folders of reachable libraries that no longer
    exist; ugc files pointing into them may also be reported as ORPHAN.
    """
    mod_dir = absolute(mod_dir)
    game_dir = mod_dir.parent  # relative ugc paths are relative to the game's user folder
    results: List[ModStatus] = []
    downloaded = set()
    scanned: List[str] = []

    for wdir in workshop_dirs:
        wdir = absolute(wdir)
        try:
            folders = sorted(p for p in wdir.iterdir() if _DIGITS.fullmatch(p.name) and p.is_dir())
        except OSError as exc:
            results.append(ModStatus("-", str(wdir), "error", wdir,
                                     detail=f"cannot list folder: {describe_os_error(exc)}"))
            continue
        scanned.append(os.path.normcase(os.path.normpath(str(wdir))))
        for folder in folders:
            wid = folder.name
            if wid in downloaded:
                continue
            downloaded.add(wid)
            ugc_path = mod_dir / f"{UGC_PREFIX}{wid}.mod"
            try:
                built = build_descriptor(folder, wid)
                if built is None:
                    results.append(ModStatus(wid, wid, "broken", ugc_path))
                    continue
                expected, problems = built
                name = mod_name(expected, wid)
                old_location = None
                if not ugc_path.exists():
                    status = "missing"
                elif not ugc_path.is_file():
                    results.append(ModStatus(wid, name, "error", ugc_path, detail="ugc path is not a file"))
                    continue
                else:
                    existing = read_text(ugc_path)
                    if descriptors_match(existing, expected, game_dir):
                        status = "ok"
                    else:
                        status = "outdated"
                        info = parse_descriptor(existing)
                        old_location = info.get("path") or info.get("archive")
                results.append(ModStatus(wid, name, status, ugc_path, expected,
                                         problems=problems, old_location=old_location, mod_folder=folder))
            except Exception as exc:  # one odd mod must never stop the whole run
                results.append(ModStatus(wid, wid, "error", ugc_path, detail=describe_os_error(exc)))

    for d in emptied_dirs:
        if _exists(absolute(d)) is False:
            scanned.append(os.path.normcase(os.path.normpath(str(absolute(d)))))

    if mod_dir.is_dir():
        try:
            candidates = sorted(mod_dir.glob(f"{UGC_PREFIX}*.mod"))
        except OSError:
            candidates = []
        for ugc in candidates:
            wid = ugc.stem[len(UGC_PREFIX):]
            try:
                is_file = ugc.is_file()
            except OSError:
                is_file = False
            if _DIGITS.fullmatch(wid) and wid not in downloaded and is_file:
                results.append(_orphan_status(ugc, wid, game_dir, scanned))
    # Which game version each mod says it is made for.
    for r in results:
        text = r.expected
        if text is None and r.status in ("orphan", "kept"):
            try:
                text = read_text(r.ugc_path)
            except OSError:
                text = None
        if text:
            r.supported_version = parse_descriptor(text).get("supported_version")
    return results


MANIFEST_NAME = "changes.json"
_RUN_ID = re.compile(r"(\d{8})-(\d{6})(?:-(\d+))?")
_UGC_NAME = re.compile(r"ugc_[0-9]+\.mod")


# --------------------------------------------------------------------------
# Your own mods (not from the Workshop): only read, never changed
# --------------------------------------------------------------------------

LOCAL_ID_PREFIX = "local:"


@dataclass
class LocalMod:
    """A mod the launcher loads from a ``.mod`` file that isn't a ugc file, e.g. one you made."""
    file: Path                     # its .mod file in the mod folder
    name: str
    status: str                    # local (its folder or zip is there) | local-missing | local-error
    detail: str = ""
    location: Optional[str] = None  # path= or archive= as written
    folder: Optional[Path] = None   # its folder on disk (None for a zip, or when missing)
    supported_version: Optional[str] = None
    dependencies: List[str] = field(default_factory=list)  # names, lower-case
    workshop_id: Optional[str] = None  # set when it points into a downloaded Workshop mod's folder
    problems: List[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return LOCAL_ID_PREFIX + self.file.name


def is_ugc_name(name: str, windows: bool = os.name == "nt") -> bool:
    """A ugc file's name. Windows ignores case in file names, so there "UGC_5.mod" is one too."""
    return bool(_UGC_NAME.fullmatch(name.lower() if windows else name))


def _real(path: Path) -> str:
    """Comparable real form of a folder (links followed, case folded on Windows)."""
    try:
        return os.path.normcase(os.path.realpath(str(path)))
    except (OSError, ValueError):
        return os.path.normcase(os.path.normpath(str(path)))


def scan_local(mod_dir: Path, workshop_dirs: Iterable[Path] = ()) -> List[LocalMod]:
    """Every ``.mod`` file in the mod folder that isn't a ugc file, and where it points.

    Nothing is ever written: these mods are only shown so you're aware of them.
    """
    mod_dir = absolute(mod_dir)
    base = mod_dir.parent  # relative paths in .mod files are relative to the game's user folder
    try:
        files = sorted(p for p in mod_dir.glob("*.mod") if not is_ugc_name(p.name))
    except OSError:
        return []
    workshop_dirs = list(workshop_dirs)
    workshop = [_real(absolute(d)) for d in workshop_dirs]
    # Folders a mod's path= mustn't cover: reading them for details would mean reading everything.
    must_not_contain = [_real(mod_dir), _real(base)] + workshop
    found: List[LocalMod] = []
    for file in files:
        try:
            if not file.is_file():
                continue
            text = read_text(file)
        except OSError as exc:
            found.append(LocalMod(file, file.stem, "local-error", detail=f"cannot read: {describe_os_error(exc)}"))
            continue
        pairs, problems = parse_pairs(text)
        info = parse_descriptor(text)
        mod = LocalMod(file, mod_name(text, file.stem), "local", problems=problems,
                       supported_version=info.get("supported_version"))
        for pair in pairs:
            if pair.key.lower() == "dependencies" and pair.value is None:
                mod.dependencies += [n for n in _block_names(pair.raw) if n not in mod.dependencies]
        key = "path" if info.get("path") else "archive" if info.get("archive") else None
        if key is None:
            mod.status = "local-missing"
            mod.detail = "Its .mod file has no path= or archive= line, so the launcher can't load it."
            found.append(mod)
            continue
        mod.location = info[key]
        disk = location_on_disk(mod.location, base)
        exists = _exists(disk)
        if exists is None:
            mod.status, mod.detail = "local-error", f"couldn't check {mod.location}"
        elif not exists:
            mod.status = "local-missing"
            mod.detail = f"It points to {mod.location}, which doesn't exist, so the launcher can't load it."
        elif key == "path" and not disk.is_dir():
            mod.status = "local-missing"
            mod.detail = f"path= should be a folder, but {mod.location} is a file."
        else:
            mod.folder = disk if key == "path" else None
            real = _real(disk)
            if key == "path" and (os.path.dirname(real) == real
                                  or any(_is_inside(inner, [real]) for inner in must_not_contain)):
                mod.folder = None  # e.g. path="." or "C:/": details would have to read the whole drive
                mod.detail = (f"It points to {mod.location}, a very broad folder (it holds your mod folder, a "
                              "Workshop folder or a whole drive), so its size, picture and conflicts aren't worked out.")
            # Into a downloaded Workshop mod's folder? (Links and junctions followed.)
            for d in workshop:
                if _is_inside(real, [d]) and real != d:
                    first = os.path.relpath(real, d).split(os.sep)[0]
                    if _DIGITS.fullmatch(first):
                        mod.workshop_id = first
                        break
        found.append(mod)
    return found


class Backup:
    """Keeps a copy of every ugc file before it is overwritten or removed, and a
    record (``changes.json``) of what the run did, so it can be undone later."""

    def __init__(self, mod_dir: Path, dry_run: bool, restore_of: Optional[str] = None):
        self.root = mod_dir / BACKUP_DIR_NAME
        self.stamp = _run_stamp(self.root)
        self.dir: Optional[Path] = None
        self.dry_run = dry_run
        self.used = False
        self.restore_of = restore_of
        self.records: List[Dict[str, Any]] = []

    def _folder(self) -> Path:
        """This run's own backup folder; never shared with another run."""
        if self.dir is None:
            self.root.mkdir(parents=True, exist_ok=True)
            n = 1
            while True:
                candidate = self.root / (self.stamp if n == 1 else f"{self.stamp}-{n}")
                try:
                    candidate.mkdir()
                    break
                except FileExistsError:
                    n += 1
            self.dir = candidate
        return self.dir

    def _target(self, path: Path) -> Path:
        folder = self._folder()
        self.used = True
        # ".bak" so the launcher never mistakes a backup for a real mod descriptor.
        target = folder / (path.name + ".bak")
        n = 2
        while target.exists():  # never overwrite an existing backup
            target = folder / f"{path.name}.{n}.bak"
            n += 1
        return target

    def copy(self, path: Path) -> Optional[Path]:
        if self.dry_run:
            return None
        target = self._target(path)
        shutil.copy2(str(path), str(target))
        return target

    def move(self, path: Path) -> Optional[Path]:
        if self.dry_run:
            return None
        target = self._target(path)
        shutil.move(str(path), str(target))
        return target

    def record(self, action: str, path: Path, name: str, backup: Optional[Path]) -> None:
        """Note one change that has been made (``create``, ``update`` or ``remove``)."""
        if not self.dry_run:
            self.records.append({"file": path.name, "name": name, "action": action,
                                 "backup": backup.name if backup is not None else None})

    def finish(self) -> None:
        """Write this run's record next to its backups. Written whenever the run made a
        backup or a change, so a run folder is never mistaken for an older-style one."""
        if self.dry_run or (not self.records and not self.used):
            return
        folder = self._folder()
        data = {"version": 1, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "changes": self.records}
        if self.restore_of:
            data["restoreOf"] = self.restore_of
        _write_atomic(folder / MANIFEST_NAME, json.dumps(data, indent=2, ensure_ascii=False))


def _write_atomic(path: Path, text: str) -> None:
    """Write via a temporary file so a crash never leaves a half-written ugc file."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(str(tmp), str(path))
    except BaseException:  # also Ctrl+C: never leave a .tmp file behind
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(str(tmp), str(path))
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def apply(results: Iterable[ModStatus], mod_dir: Path, prune: bool, dry_run: bool,
          out: Optional[TextIO] = None) -> int:
    """Write/remove files. Returns the number of failures.

    Progress goes to ``out`` (default: standard output, errors to standard error).
    """
    def say(text: str, error: bool = False) -> None:
        print(text, file=out if out is not None else (sys.stderr if error else sys.stdout))

    mod_dir = absolute(mod_dir)
    backup = Backup(mod_dir, dry_run)
    failures = 0
    if not dry_run:
        try:
            mod_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            say(f"  FAILED  could not create {mod_dir}: {describe_os_error(exc)}", error=True)
            return 1
    try:
        failures += _apply_changes(results, backup, prune, dry_run, say)
    finally:  # even on Ctrl+C: record what was already changed, so it can be undone
        try:
            backup.finish()
        except OSError as exc:
            failures += 1
            say(f"  FAILED  could not write the history record: {describe_os_error(exc)}", error=True)
    if backup.used:
        say(f"\nPrevious versions of changed or removed files were saved in:\n  {backup.dir}")
    return failures


def _apply_changes(results: Iterable[ModStatus], backup: "Backup", prune: bool, dry_run: bool, say) -> int:
    failures = 0
    for r in results:
        try:
            if r.status in ("missing", "outdated") and r.expected is not None:
                action = "create" if r.status == "missing" else "update"
                say(f"  {action:7} {r.ugc_path.name}  ({r.name})")
                if r.status == "outdated":
                    new_location = (parse_descriptor(r.expected).get("path")
                                    or parse_descriptor(r.expected).get("archive"))
                    if r.old_location and r.old_location != new_location:
                        say(f"          location: {r.old_location}")
                        say(f"                 -> {new_location}")
                saved = None
                if r.ugc_path.exists():
                    # Also for "missing": the file may have appeared since the scan.
                    saved = backup.copy(r.ugc_path)
                if not dry_run:
                    _write_atomic(r.ugc_path, r.expected)
                    backup.record("update" if saved is not None else "create", r.ugc_path, r.name, saved)
            elif r.status == "orphan" and prune:
                say(f"  remove  {r.ugc_path.name}  ({r.name})")
                saved = backup.move(r.ugc_path)
                if saved is not None:
                    backup.record("remove", r.ugc_path, r.name, saved)
        except OSError as exc:
            failures += 1
            say(f"  FAILED  {r.ugc_path.name}: {describe_os_error(exc)}", error=True)
    return failures


@dataclass
class HistoryChange:
    file: str                 # ugc_<id>.mod
    name: str                 # mod name (or the file name for older backups)
    action: str               # create | update | remove | changed (older backups: unknown kind of change)
    backup: Optional[str]     # backup file name inside the run folder, if any


@dataclass
class HistoryRun:
    id: str                   # backup folder name, e.g. 20261128-131944 or 20261128-131944-2
    time: str                 # e.g. 2026-11-28T13:19:44
    changes: List[HistoryChange]
    restore_of: Optional[str] = None
    legacy: bool = False      # made before runs kept a record (only backups, no created files)


def _run_sort_key(run_id: str) -> Tuple[str, int]:
    m = _RUN_ID.fullmatch(run_id)
    return (m.group(1) + m.group(2), int(m.group(3) or 1)) if m else ("", 0)


_STAMP_IN_NAME = re.compile(r"(?<!\d)(\d{8}-\d{6})(?!\d)")
STAMP_MAX_AHEAD = 2 * 24 * 3600   # seconds: a name further ahead than this is ignored (a wrong clock, or not ours)


def _run_stamp(folder: Path) -> str:
    """Now, as ``YYYYMMDD-HHMMSS``, for naming a backup or run: but never earlier than the newest one
    already in ``folder``. (When the clock is set back, for example when daylight saving ends, a plain
    "now" would sort before older backups, so history would be in the wrong order and the "keep the newest
    10" clean-up could delete the newest copies.) Names that aren't real times, or are more than two days
    ahead, are ignored, so one odd file can't hold every later name in the far future."""
    import datetime
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    limit = time.strftime("%Y%m%d-%H%M%S", time.localtime(now + STAMP_MAX_AHEAD))
    try:
        found = (m.group(1) for m in (_STAMP_IN_NAME.search(p.name) for p in folder.iterdir()) if m)
        newest = max((f for f in found if f <= limit), default="")
    except OSError:
        return stamp  # no folder yet, or it can't be listed
    if newest > stamp:
        try:
            datetime.datetime.strptime(newest, "%Y%m%d-%H%M%S")  # a real date and time
        except ValueError:
            return stamp
        return newest
    return stamp


def _really_in(path: Path, parent: str) -> bool:
    """``path`` is directly inside the real folder ``parent``, not reached through a link or junction."""
    try:
        return not path.is_symlink() and os.path.dirname(os.path.realpath(path)) == parent
    except (OSError, ValueError):
        return False


def _real_backup_root(root: Path) -> bool:
    """``ugc_backups`` is a real folder in the mod folder, not a link or junction to somewhere else."""
    return _really_in(root, os.path.realpath(root.parent))


def _read_run(folder: Path) -> Optional[HistoryRun]:
    m = _RUN_ID.fullmatch(folder.name)
    if not m or not folder.is_dir() or not _really_in(folder, os.path.realpath(folder.parent)):
        return None
    real = os.path.realpath(folder)
    d, t = m.group(1), m.group(2)
    when = f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}"
    manifest = folder / MANIFEST_NAME
    changes: List[HistoryChange] = []
    try:
        data = json.loads(read_text(manifest)) if manifest.is_file() else None
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and isinstance(data.get("changes"), list):
        seen: Set[str] = set()
        for c in data["changes"]:
            if not isinstance(c, dict):
                continue
            file, action, bak = c.get("file"), c.get("action"), c.get("backup")
            if not (isinstance(file, str) and is_ugc_name(file)) or action not in ("create", "update", "remove"):
                continue
            if file in seen:
                continue  # the first entry for a file holds what was there before the run
            seen.add(file)
            if bak is not None and not (isinstance(bak, str) and Path(bak).name == bak and (folder / bak).is_file()
                                        and _really_in(folder / bak, real)):
                bak = None
            if action != "create" and bak is None:
                continue  # its "before" backup is gone; a later one would be the wrong version
            name = c.get("name") if isinstance(c.get("name"), str) else file
            changes.append(HistoryChange(file, name, action, bak))
        restore_of = data.get("restoreOf") if isinstance(data.get("restoreOf"), str) else None
        return HistoryRun(folder.name, when, changes, restore_of)
    # Older run (v1.0/v1.1): only backups, no record of what happened.
    # name.bak is the first backup of a file in a run (what was there before); name.2.bak etc. came later.
    try:
        baks = [p.name for p in folder.iterdir() if p.name.endswith(".bak") and p.is_file() and _really_in(p, real)]
    except OSError:
        baks = []
    first: Dict[str, Tuple[int, str]] = {}
    for bak in baks:
        m2 = re.fullmatch(r"(ugc_[0-9]+\.mod)(?:\.(\d+))?\.bak", bak, re.IGNORECASE if os.name == "nt" else 0)
        if m2:
            n = int(m2.group(2) or 1)
            if m2.group(1) not in first or n < first[m2.group(1)][0]:
                first[m2.group(1)] = (n, bak)
    for file in sorted(first):
        changes.append(HistoryChange(file, file, "changed", first[file][1]))
    return HistoryRun(folder.name, when, changes, legacy=True)


def list_history(mod_dir: Path) -> List[HistoryRun]:
    """Every run that changed files in ``mod_dir``, newest first."""
    root = absolute(mod_dir) / BACKUP_DIR_NAME
    if not _real_backup_root(root):
        return []
    try:
        folders = [p for p in root.iterdir() if _RUN_ID.fullmatch(p.name)]
    except OSError:
        return []
    runs = [run for run in (_read_run(f) for f in folders) if run is not None and run.changes]
    return sorted(runs, key=lambda r: _run_sort_key(r.id), reverse=True)


def restore(mod_dir: Path, run_id: str, files: Optional[Iterable[str]] = None,
            out: Optional[TextIO] = None) -> Tuple[int, List[str], Optional[Path]]:
    """Undo a run (or just some of its files): put back what was there before it.

    Files the run updated or removed get their backed-up version back; files it
    created are moved away. The current files are backed up first, as a new run,
    so a restore can itself be undone. Returns ``(failures, restored files,
    folder of the new backups)``. Raises ``ValueError`` for an unknown run.
    """
    def say(text: str) -> None:
        print(text, file=out if out is not None else sys.stdout)

    mod_dir = absolute(mod_dir)
    if not _RUN_ID.fullmatch(run_id or ""):
        raise ValueError("unknown history entry")
    folder = mod_dir / BACKUP_DIR_NAME / run_id
    run = _read_run(folder) if _real_backup_root(folder.parent) else None
    if run is None:
        raise ValueError("unknown history entry")
    wanted = None if files is None else set(files)
    chosen = [c for c in run.changes if wanted is None or c.file in wanted]
    backup = Backup(mod_dir, dry_run=False, restore_of=run_id)
    failures = 0
    restored: List[str] = []
    try:
        failures = _restore_changes(chosen, folder, mod_dir, backup, restored, say)
    finally:  # even on Ctrl+C: record what was already restored, so it can be undone
        try:
            backup.finish()
        except OSError as exc:
            failures += 1
            say(f"  FAILED  could not write the history record: {describe_os_error(exc)}")
    return failures, restored, backup.dir


def _restore_changes(chosen: List[HistoryChange], folder: Path, mod_dir: Path, backup: "Backup",
                     restored: List[str], say) -> int:
    failures = 0
    for c in chosen:
        target = mod_dir / c.file
        try:
            if c.action == "create":
                if target.exists():
                    saved = backup.move(target)
                    backup.record("remove", target, c.name, saved)
                    say(f"  remove  {c.file}  ({c.name}): it was created by that run")
                    restored.append(c.file)
            else:
                data = (folder / c.backup).read_bytes()  # type: ignore[operator]
                if target.is_file() and target.read_bytes() == data:
                    say(f"  ok      {c.file}  ({c.name}): already as it was")
                    continue
                saved = backup.copy(target) if target.exists() else None
                _write_bytes_atomic(target, data)
                backup.record("update" if saved is not None else "create", target, c.name, saved)
                say(f"  restore {c.file}  ({c.name})")
                restored.append(c.file)
        except OSError as exc:
            failures += 1
            say(f"  FAILED  {c.file}: {describe_os_error(exc)}")
    return failures


# --------------------------------------------------------------------------
# Mod details: size, date, thumbnail, conflicts
# --------------------------------------------------------------------------

THUMBNAIL_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
                   ".gif": "image/gif"}
THUMBNAIL_MAX_BYTES = 5 * 1024 * 1024
MAX_CONFLICT_FILES = 500_000  # above this many game files in total, conflicts aren't worked out
MAX_CONFLICT_WORK = 5_000_000  # nor when comparing them would take more steps than this
_LINK_TAGS = (0xA000000C, 0xA0000003)  # Windows reparse tags of symlinks and junctions (mount points)


@dataclass
class ModFiles:
    size: int = 0                  # bytes on disk (files in the mod folder, the zip included)
    count: int = 0                 # number of files (for a zip mod: the files inside the zip)
    newest: Optional[float] = None  # newest file time (roughly: when it was downloaded or updated)
    game_files: Set[str] = field(default_factory=set)  # paths the game loads, lower-case, "/"-separated
    replaces: List[str] = field(default_factory=list)  # replace_path folders, lower-case
    dependencies: List[str] = field(default_factory=list)  # names of mods it's made for, lower-case
    too_many: bool = False         # more game files than MAX_CONFLICT_FILES; game_files is left empty
    error: Optional[str] = None    # parts of the mod that couldn't be read


def _game_path(rel: str) -> Optional[str]:
    """Normalised path of a file the game would load, or None for files at the top of the mod
    (descriptor.mod, thumbnail, readme, ...), which the game doesn't load as content."""
    rel = rel.replace("\\", "/").strip("/")
    return rel.lower() if "/" in rel else None


def _long_path(path: str) -> str:
    """On Windows, the \\\\?\\ form of a path, so folders deeper than 260 characters can be read."""
    if os.name != "nt" or path.startswith("\\\\?\\"):
        return path
    path = os.path.abspath(path)
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def _block_names(raw: str) -> List[str]:
    """The names listed in a ``{ "A" "B" }`` block, lower-case."""
    toks, _ = _tokenize(raw.strip()[1:-1]) if raw.strip().startswith("{") and raw.strip().endswith("}") else ([], [])
    names = [(_unescape(t.text) if t.kind == "str" else t.text).strip().lower() for t in toks
             if t.kind in ("str", "word")]
    return [n for n in names if n]


def mod_files(folder: Path, max_game_files: int = MAX_CONFLICT_FILES) -> ModFiles:
    """Size, newest file time and game files of one downloaded workshop mod (folder or zip).

    Links and junctions inside the mod are not followed. Folders that can't be read are
    skipped and noted in ``error``; the rest is still counted.
    """
    info = ModFiles()
    problems: List[str] = []
    descriptor = folder / "descriptor.mod"
    text: Optional[str] = None
    archive: Optional[Path] = None
    try:
        if descriptor.is_file():
            text = read_text(descriptor)
        else:
            found = choose_zip(folder)
            if found is not None:
                archive, text = found
            else:
                other = only_mod_file(folder)
                if other is not None:
                    text = read_text(other)
    except OSError as exc:
        problems.append(f"descriptor.mod: {describe_os_error(exc)}")
    latest_ok = time.time() + 2 * 86400  # ignore file times far in the future (a wrong clock)

    unreadable = 0
    first_error: Optional[OSError] = None
    stack = [(_long_path(str(folder)), "")]
    while stack:
        path, rel = stack.pop()
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError as exc:
            unreadable += 1
            first_error = first_error or exc
            continue
        for entry in entries:
            sub = f"{rel}/{entry.name}" if rel else entry.name
            try:
                st = entry.stat(follow_symlinks=False)  # from the folder listing on Windows: no file opened
            except OSError as exc:
                unreadable += 1
                first_error = first_error or exc
                continue
            if getattr(st, "st_reparse_tag", 0) in _LINK_TAGS or stat.S_ISLNK(st.st_mode):
                continue  # (other reparse points, e.g. OneDrive placeholders, are ordinary files here)
            if stat.S_ISDIR(st.st_mode):
                stack.append((entry.path, sub))
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            info.size += st.st_size
            if archive is None:
                info.count += 1
            if 0 < st.st_mtime < latest_ok:
                info.newest = st.st_mtime if info.newest is None else max(info.newest, st.st_mtime)
            if archive is None and not info.too_many:
                game = _game_path(sub)
                if game:
                    info.game_files.add(game)
                    if len(info.game_files) > max_game_files:
                        info.too_many = True
                        info.game_files = set()
    if unreadable:
        problems.append(f"{unreadable} file(s) or folder(s) couldn't be read"
                        + (f" ({describe_os_error(first_error)})" if first_error else ""))

    if archive is not None:
        try:
            with zipfile.ZipFile(archive) as zf:
                for n in zf.namelist():
                    if n.endswith("/"):
                        continue
                    info.count += 1
                    game = _game_path(n)
                    if game and not info.too_many:
                        info.game_files.add(game)
                        if len(info.game_files) > max_game_files:
                            info.too_many = True
                            info.game_files = set()
        except Exception as exc:  # corrupt or unsupported zip
            problems.append(f"{archive.name} couldn't be read ({exc.__class__.__name__})")

    if text:
        for p in parse_pairs(text)[0]:
            key = p.key.lower()
            if key == "replace_path" and p.value:
                folder_path = p.value.replace("\\", "/").strip("/").lower()
                if folder_path and folder_path not in info.replaces:
                    info.replaces.append(folder_path)
            elif key == "dependencies" and p.value is None:
                info.dependencies += [n for n in _block_names(p.raw) if n not in info.dependencies]
    info.error = "; ".join(problems) or None
    return info


@dataclass
class Conflict:
    other: str                     # the other mod's workshop id
    files: int                     # how many files both change
    examples: List[str]            # a few of them
    replaced: List[str] = field(default_factory=list)  # folders the other mod replaces (replace_path)
    replacing: List[str] = field(default_factory=list)  # folders this mod replaces that the other changes
    intended: bool = False         # one of the two lists the other as a dependency (a submod or patch)


def find_conflicts(mods: Dict[str, ModFiles], names: Optional[Dict[str, str]] = None,
                   examples: int = 3) -> Optional[Dict[str, List[Conflict]]]:
    """Mods that change the same game files, or replace a folder another mod has files in.

    Returns, for each mod id with conflicts, one entry per other mod; or None when
    there are too many files to compare in reasonable time. ``names`` (mod id ->
    name) lets a submod or patch that lists the other mod in ``dependencies`` be
    marked ``intended``.
    """
    if any(m.too_many for m in mods.values()) or sum(len(m.game_files) for m in mods.values()) > MAX_CONFLICT_FILES:
        return None
    owners: Dict[str, List[str]] = {}
    for wid in sorted(mods):
        for f in mods[wid].game_files:
            owners.setdefault(f, []).append(wid)
    # Files with the same set of owners are handled together, so 100 mods sharing the
    # same 3,000 files is one group (10,000 pairs), not 3,000 x 10,000 steps.
    groups: Dict[Tuple[str, ...], List[str]] = {}
    for f, ids in owners.items():
        if len(ids) > 1:
            groups.setdefault(tuple(ids), []).append(f)
    if sum(len(ids) * len(ids) for ids in groups) > MAX_CONFLICT_WORK:
        return None
    counts: Dict[Tuple[str, str], int] = {}
    samples: Dict[Tuple[str, str], List[str]] = {}
    for ids in sorted(groups):
        files = groups[ids]
        few = sorted(files)[:examples]
        for a in ids:
            for b in ids:
                if a != b:
                    counts[(a, b)] = counts.get((a, b), 0) + len(files)
                    got = samples.setdefault((a, b), [])
                    if len(got) < examples:  # groups come in sorted order, so these are the first few
                        got.extend(few[:examples - len(got)])
    # replace_path empties one folder of the game (not its subfolders) before the mod's files load.
    folders_of = {wid: {f.rsplit("/", 1)[0] for f in m.game_files} for wid, m in mods.items()}
    replacing: Dict[Tuple[str, str], List[str]] = {}
    for a, ma in mods.items():
        for folder in ma.replaces:
            for b in mods:
                if a != b and folder in folders_of[b]:
                    replacing.setdefault((a, b), []).append(folder)
    named = {wid: (names or {}).get(wid, "").strip().lower() for wid in mods}

    def made_for(a: str, b: str) -> bool:
        return bool(named[b]) and named[b] in mods[a].dependencies

    result: Dict[str, List[Conflict]] = {}
    for a, b in sorted(set(counts) | set(replacing) | {(b, a) for a, b in replacing}):
        result.setdefault(a, []).append(Conflict(
            other=b, files=counts.get((a, b), 0), examples=sorted(samples.get((a, b), []))[:examples],
            replaced=sorted(replacing.get((b, a), [])), replacing=sorted(replacing.get((a, b), [])),
            intended=made_for(a, b) or made_for(b, a)))
    return result


def based_on(mine: ModFiles, dependencies: Iterable[str], workshop: Dict[str, ModFiles],
             names: Dict[str, str]) -> Optional[Tuple[str, str]]:
    """Which downloaded Workshop mod one of your own mods is based on: ``(id, how)``.

    ``how`` is "dependencies" when your mod lists it by name, or "files" when at
    least half of your mod's game files are also in it (the one sharing most wins).
    """
    wanted = set(dependencies)
    for wid in sorted(workshop):
        if names.get(wid, "").strip().lower() in wanted:
            return wid, "dependencies"
    if not mine.game_files:
        return None
    best, shared = None, 0
    for wid in sorted(workshop):
        n = len(mine.game_files & workshop[wid].game_files)
        if n > shared:
            best, shared = wid, n
    if best is not None and shared * 2 >= len(mine.game_files):
        return best, "files"
    return None


def find_thumbnail(folder: Path) -> Optional[Path]:
    """The mod's preview picture (its descriptor's ``picture``, else thumbnail.png), if safe to show."""
    names: List[str] = []
    try:
        descriptor = folder / "descriptor.mod"
        if not descriptor.is_file():
            descriptor = only_mod_file(folder) or descriptor
        if descriptor.is_file():
            picture = parse_descriptor(read_text(descriptor)).get("picture")
            if picture:
                names.append(picture)
    except OSError:
        pass
    names.append("thumbnail.png")
    for name in names:
        if Path(name).name != name or "\\" in name or ":" in name:
            continue  # only a plain file name right inside the mod folder
        path = folder / name
        try:
            if (path.suffix.lower() in THUMBNAIL_TYPES and path.is_file() and not path.is_symlink()
                    and 0 < path.stat().st_size <= THUMBNAIL_MAX_BYTES):
                return path
        except OSError:
            continue
    return None


_IMAGE_MAGIC = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
                (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"))


def image_type(data: bytes) -> Optional[str]:
    """The image type from the file's first bytes (not its name), or None if it isn't a known image."""
    for magic, kind in _IMAGE_MAGIC:
        if data.startswith(magic):
            return kind
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


# --------------------------------------------------------------------------
# The Paradox launcher's playsets (read only)
# --------------------------------------------------------------------------

LAUNCHER_DATABASES = ("launcher-v2.sqlite", "launcher-v2_openbeta.sqlite")
# The tables and columns this reads. If the launcher's database doesn't have them all,
# nothing is read (and nothing could ever be written) rather than guessing.
_PLAYSET_SCHEMA = {
    "playsets": ("id", "name", "isActive"),
    "playsets_mods": ("playsetId", "modId", "enabled", "position"),
    "mods": ("id", "gameRegistryId"),
}


@dataclass
class PlaysetEntry:
    file: str                  # the .mod file the game loads, e.g. "ugc_123.mod" or "mymod.mod"
    name: str
    enabled: bool              # switched on in the playset
    load_order: Optional[int]  # 1 for the first mod that's turned on, 2 for the next...; None when off


@dataclass
class PlaysetListing:
    id: str
    name: str
    active: bool
    entries: List[PlaysetEntry] = field(default_factory=list)  # in load order


@dataclass
class LauncherPlaysets:
    database: Optional[Path] = None   # the launcher database that was read
    active: Optional[str] = None      # the active playset's name
    active_id: Optional[str] = None   # and its id in the launcher's database
    playsets: List[str] = field(default_factory=list)  # every playset's name
    entries: List[PlaysetEntry] = field(default_factory=list)  # the active playset's mods
    listings: List[PlaysetListing] = field(default_factory=list)  # every playset, with its mods
    error: Optional[str] = None       # why it couldn't be read (None when it was, or there's no launcher yet)
    found: Optional[str] = None       # what the database looked like, when its layout was unexpected


def find_launcher_database(user_dir: Path) -> Optional[Path]:
    """The launcher's database in the game's user folder (the one next to ``mod``); the newest if both exist.

    "Newest" counts its -wal journal too: while the launcher runs, recent changes may
    only be there, and the main file changes only when they're merged in.
    """
    found = []
    for name in LAUNCHER_DATABASES:
        path = user_dir / name
        try:
            if not path.is_file():
                continue
            times = [path.stat().st_mtime]
            wal = path.with_name(name + "-wal")
            if wal.is_file():
                times.append(wal.stat().st_mtime)
            found.append((max(times), path))
        except OSError:
            continue
    return max(found)[1] if found else None


SNAPSHOT_TRIES = 6        # attempts to copy the database while the launcher isn't saving
SNAPSHOT_WAIT = 0.25      # seconds between attempts


def _same_bytes(a: Path, b: Path) -> bool:
    """Whether two files have exactly the same contents (read again, so it doesn't rely on timestamps)."""
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(1 << 20), fb.read(1 << 20)
            if x != y:
                return False
            if not x:
                return True


def _save_in_progress(journal: Path) -> bool:
    """A rollback journal that holds a save in progress (not an empty or zeroed leftover)."""
    try:
        with open(journal, "rb") as fh:
            head = fh.read(8)
    except FileNotFoundError:
        return False
    return any(head)


def _file_state(path: Path) -> Optional[Tuple[int, int]]:
    """(size, change time) of a file, or None if it doesn't exist."""
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return st.st_size, st.st_mtime_ns


def _mod_file(registry_id: Any) -> Optional[str]:
    """``mod/ugc_123.mod`` -> ``ugc_123.mod``: the .mod file name the launcher's entry stands for."""
    if not isinstance(registry_id, str):
        return None
    name = registry_id.replace("\\", "/").rsplit("/", 1)[-1]
    return name if name.lower().endswith(".mod") and name not in (".mod",) else None


def _snapshot(database: Path, copy: Path) -> bool:
    """Copy the database and its -wal journal into ``copy``; False if the launcher was saving meanwhile.

    A copy taken while the launcher writes could mix old and new pages. So a save in
    progress (a "-journal" with content) means "try again", and after copying, the files'
    sizes and change times are compared with before and their contents are read again and
    compared with the copy (timestamps alone can lag behind for a file kept open). Raises
    OSError if the files can't be read.
    """
    wal = database.with_name(database.name + "-wal")
    journal = database.with_name(database.name + "-journal")

    def states() -> Tuple[Any, ...]:
        return _file_state(database), _file_state(wal), _file_state(journal)

    before = states()
    if before[0] is None or _save_in_progress(journal):
        return False
    shutil.copyfile(database, copy)
    copy_wal = copy.with_name(copy.name + "-wal")
    if copy_wal.exists():
        copy_wal.unlink()
    if before[1] is not None:
        # Changes the launcher hasn't merged into the main file yet. (Its "-shm" index isn't
        # copied: SQLite rebuilds that itself.)
        try:
            shutil.copyfile(wal, copy_wal)
        except FileNotFoundError:
            return False  # merged and removed while copying
    if states() != before or _save_in_progress(journal):
        return False
    try:
        return _same_bytes(database, copy) and (before[1] is None or _same_bytes(wal, copy_wal))
    except FileNotFoundError:
        return False


def _read_copy(copy: Path, result: LauncherPlaysets) -> None:
    """Fill ``result`` from a copy of the launcher's database. Raises sqlite3.DatabaseError if it can't be read."""
    import sqlite3
    connection = sqlite3.connect(str(copy))
    try:
        columns = {}
        for table in _PLAYSET_SCHEMA:
            columns[table] = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
        missing = [f"{t}.{c}" for t, wanted in _PLAYSET_SCHEMA.items() for c in wanted if c not in columns[t]]
        if missing:
            tables = [r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            result.error = "the launcher's database is laid out differently than expected"
            result.found = (f"missing {', '.join(missing)}; tables: {', '.join(tables) or 'none'}; "
                            + "; ".join(f"{t}({', '.join(c)})" for t, c in columns.items() if c))
            return
        playsets = connection.execute("SELECT id, name, isActive FROM playsets ORDER BY rowid").fetchall()
        result.playsets = [str(name) for _, name, _ in playsets if name is not None]
        display = "displayName" in columns["mods"]
        rows = connection.execute(
            "SELECT pm.playsetId, m.gameRegistryId, " + ("m.displayName" if display else "NULL") + ", pm.enabled, pm.position"
            " FROM playsets_mods AS pm JOIN mods AS m ON m.id = pm.modId").fetchall()
    finally:
        connection.close()

    def place(row: Tuple[Any, ...]) -> Tuple[int, int]:
        try:
            return 0, int(row[3])
        except (TypeError, ValueError):
            return 1, 0  # no usable position: after the others, in database order

    def entries_of(playset_rows: List[Tuple[Any, ...]]) -> List[PlaysetEntry]:
        entries: List[PlaysetEntry] = []
        load_order = 0
        for registry_id, name, enabled, _ in sorted(playset_rows, key=place):
            file = _mod_file(registry_id)
            if file is None:
                continue
            on = _as_bool(enabled)
            if on:
                load_order += 1
            entries.append(PlaysetEntry(file, str(name) if name else file, on, load_order if on else None))
        return entries

    by_playset: Dict[str, List[Tuple[Any, ...]]] = {}
    for playset_id, *rest in rows:
        by_playset.setdefault(str(playset_id), []).append(tuple(rest))
    first_active = True
    for pid, name, is_active in playsets:
        active = _truthy(is_active)
        listing = PlaysetListing(str(pid), str(name) if name is not None else "Unnamed playset", active,
                                 entries_of(by_playset.get(str(pid), [])))
        result.listings.append(listing)
        if active and first_active:  # with several marked active, the first counts (as before)
            first_active = False
            result.active, result.active_id, result.entries = listing.name, listing.id, listing.entries


def read_playsets(user_dir: Path) -> LauncherPlaysets:
    """Which mods are in the launcher's active playset, switched on or off, in load order.

    Only reads: the database (and its -wal journal) is copied to a temporary folder and
    the copy is read, so the launcher's own files are never written or locked. (On Windows
    the launcher can't delete or rename a file during the few milliseconds it's being
    copied; SQLite retries that for about a second, so it isn't disturbed.) If the
    launcher is saving at that moment, the copy is retried, so a half-saved state is
    never shown.
    """
    import sqlite3
    import tempfile

    result = LauncherPlaysets()
    database = find_launcher_database(user_dir)
    if database is None:
        return result  # no launcher database yet: nothing to show
    problem = "the launcher was busy saving; press Check again in a moment"
    with tempfile.TemporaryDirectory(prefix="hoi4-mod-manager-playsets-") as tmp:
        for attempt in range(SNAPSHOT_TRIES):
            if attempt:
                time.sleep(SNAPSHOT_WAIT)
            copy = Path(tmp) / f"{attempt}-{database.name}"
            try:
                if not _snapshot(database, copy):
                    problem = "the launcher was busy saving; press Check again in a moment"
                    continue
            except OSError as exc:
                problem = f"couldn't copy the launcher's database: {describe_os_error(exc)}"
                continue
            result = LauncherPlaysets(database=database)
            try:
                _read_copy(copy, result)
            except sqlite3.Error as exc:
                problem = f"couldn't read the launcher's database: {exc}"
                if "not a database" in str(exc):
                    break  # it's not a half-saved copy: trying again won't help
                continue
            return result
    return LauncherPlaysets(database=database, error=problem)


# --------------------------------------------------------------------------
# Turning mods on and off in the launcher's active playset
# --------------------------------------------------------------------------

PLAYSET_HISTORY_DIR = "playsets"   # inside ugc_backups: a record per change, and launcher database backups
MAX_PLAYSET_DB_BACKUPS = 10        # older full copies of the launcher database are removed
BACKUP_TIME_LIMIT = 20.0           # seconds; a backup that takes longer is abandoned (nothing is changed)
# Names the Paradox launcher runs under (any case; Linux "ps" cuts names to 15 characters).
LAUNCHER_PROCESSES = ("paradox launcher", "paradoxlauncher", "paradox-launcher", "paradox launche", "dowser")
_PLAYSET_RECORD = re.compile(r"(\d{8})-(\d{6})(?:-(\d+))?")


class PlaysetError(Exception):
    """Why a playset change wasn't made (nothing was changed). ``code`` lets the window react."""

    def __init__(self, message: str, code: str = "playset"):
        super().__init__(message)
        self.code = code


@dataclass
class PlaysetChange:
    file: str        # the mod's .mod file, e.g. "ugc_123.mod"
    name: str
    before: bool     # on before the change
    after: bool      # on after it


@dataclass
class PlaysetRecord:
    id: str
    time: str
    playset: str
    changes: List[PlaysetChange]
    undo_of: Optional[str] = None
    backup: Optional[str] = None     # file name of the full database copy taken first
    playset_id: str = ""             # the playset's id in the launcher's database
    database: str = ""               # which launcher database (normal or open beta)
    skipped: List[str] = field(default_factory=list)  # undo: mods left alone because they were changed since
    warning: Optional[str] = None    # the change was made, but something after it went wrong


_WIN_PROCESS = None   # (kernel32, ProcessEntry class), set up on first use


def _windows_process_names() -> Optional[List[str]]:
    """The program name of every running process, asked of Windows directly (no other program is run).

    Returns None unless the whole list was read: a partly read list could hide the launcher."""
    global _WIN_PROCESS
    try:
        import ctypes
        from ctypes import wintypes
        if _WIN_PROCESS is None:
            class ProcessEntry(ctypes.Structure):
                _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                            ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                            ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                            ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                            ("szExeFile", ctypes.c_wchar * 260)]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            for name in ("Process32FirstW", "Process32NextW"):
                getattr(kernel32, name).argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry)]
                getattr(kernel32, name).restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            _WIN_PROCESS = (kernel32, ProcessEntry)
        kernel32, ProcessEntry = _WIN_PROCESS
        snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
        if snapshot is None or snapshot == ctypes.c_void_p(-1).value:
            return None
        names: List[str] = []
        complete = False
        try:
            entry = ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            ctypes.set_last_error(0)
            more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                names.append(entry.szExeFile)
                more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            complete = ctypes.get_last_error() == 18  # ERROR_NO_MORE_FILES: the normal end of the list
        finally:
            kernel32.CloseHandle(snapshot)
        return names if complete and names else None
    except Exception:  # anything unexpected: "unknown" is safe (switching is refused)
        return None


def _program_names() -> Optional[List[str]]:
    """The program name of every running process (lower-case file names), or None if unknown."""
    import subprocess
    names: List[str] = []
    try:
        if os.name == "nt":
            names = _windows_process_names() or []
            if not names:  # asking Windows directly failed: try the tasklist program, from the system folder
                try:
                    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "tasklist.exe")
                    done = subprocess.run([exe, "/FO", "CSV", "/NH"], capture_output=True, timeout=15,
                                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    if done.returncode == 0:
                        names = [line.split('","')[0].strip('"') for line in done.stdout.decode("mbcs", "replace").splitlines()]
                except (OSError, subprocess.SubprocessError):
                    names = []
        elif Path("/proc/self/cmdline").is_file():
            # Linux: the program each process was started as (argv[0], which may contain spaces, e.g.
            # ".../Paradox Launcher" or a Windows path under Proton), plus the kernel's short name.
            for entry in os.scandir("/proc"):
                if not entry.name.isdigit():
                    continue
                try:
                    argv0 = Path(entry.path, "cmdline").read_bytes().split(b"\0", 1)[0].decode("utf-8", "replace")
                    comm = Path(entry.path, "comm").read_text(encoding="utf-8", errors="replace").strip()
                except OSError:
                    continue  # ended meanwhile, or not ours to read
                names += [argv0, comm]
        else:
            out = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, timeout=15).stdout  # macOS: full paths
            names = out.decode("utf-8", "replace").splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    names = [re.split(r"[\\/]", n.strip())[-1].lower() for n in names if n.strip()]
    return names or None


def launcher_running() -> Optional[bool]:
    """Is the Paradox launcher running? None if that couldn't be found out.

    Only program names are compared (not their arguments), so a file or folder that merely
    mentions the launcher doesn't count.
    """
    names = _program_names()
    if names is None:
        return None
    return any(name.startswith(prefix) for name in names for prefix in LAUNCHER_PROCESSES)


def _truthy(value: Any) -> bool:
    """Is a value from the launcher's database "on"? (1, true, "1" or "true", in any letter case.)"""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true")
    return value is not None and value == 1


# --------------------------------------------------------------------------
# Launcher health: can the app read the launcher, and did the launcher's own update fail?
# --------------------------------------------------------------------------

LAUNCHER_LOG_FILES = 2          # the newest launcher logs that are looked at
LAUNCHER_LOG_DAYS = 3           # a failed update older than this isn't mentioned
MAX_LAUNCHER_LOG_BYTES = 3_000_000
_LOG_NAME = re.compile(r"launcher-(\d{4})-(\d{2})-(\d{2})\.log")
_LOG_LINE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})\S*\s+\(pid:(\d+)\)")
MAX_LOG_LINE = 4000   # longer lines aren't looked at (keeps the search fast)
_UPDATE_CODE = re.compile(r'Code:\s*"([^"]+)"')
_PATCHED_FILE = re.compile(r"applying patch to file '([^']+)'")


@dataclass
class LauncherUpdateProblem:
    time: str                   # when it last failed, e.g. "2026-12-01 14:08" (the log's own clock, UTC)
    code: Optional[str] = None  # the launcher's own error code, e.g. "xdelta-patch-failure"
    file: Optional[str] = None  # the file its patch failed on (just the name), if the log says


def launcher_logs_dir() -> Optional[Path]:
    """Where the Paradox launcher keeps its daily logs (Windows only), or None."""
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "Paradox Interactive" / "launcher-v2" / "logs" if base else None


def find_launcher_update_problem(logs_dir: Optional[Path] = None, today: Optional[Any] = None) -> Optional[LauncherUpdateProblem]:
    """Did the launcher's own self-update fail the last time it tried? Only reads its newest log files.

    Looks at the launcher's "[LauncherUpdateHandler]" lines: a failure is reported only if the most
    recent of those lines (the launcher's latest start) says the update failed, and it is within
    ``LAUNCHER_LOG_DAYS`` days. If Paradox changes that wording, this simply finds nothing.
    """
    import datetime
    logs_dir = logs_dir if logs_dir is not None else launcher_logs_dir()
    if logs_dir is None:
        return None
    today = today or datetime.date.today()
    try:
        logs = sorted((p for p in logs_dir.iterdir() if _LOG_NAME.fullmatch(p.name) and p.is_file()),
                      key=lambda p: p.name, reverse=True)[:LAUNCHER_LOG_FILES]
    except OSError:
        return None
    last: Optional[Tuple[Any, LauncherUpdateProblem, bool]] = None  # (date, details, failed) of the latest update line
    patched: Optional[str] = None
    for path in reversed(logs):  # oldest of the newest files first, so the last update line seen is the latest
        try:
            with open(path, "rb") as fh:
                size = fh.seek(0, 2)
                fh.seek(max(0, size - MAX_LAUNCHER_LOG_BYTES))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            continue
        for line in text.splitlines():
            if len(line) > MAX_LOG_LINE:
                continue
            if "applying patch to file" in line:
                m = _PATCHED_FILE.search(line)
                if m:
                    patched = re.split(r"[\\/]", m.group(1))[-1]
            if "[LauncherUpdateHandler]" not in line:
                continue
            m = _LOG_LINE.match(line)
            if not m:
                continue
            try:
                when = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            lowered = line.lower()
            failed = "launcher update" in lowered and "failed" in lowered
            code = _UPDATE_CODE.search(line) if failed else None
            problem = LauncherUpdateProblem(f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}",
                                            code.group(1) if code else None, patched if failed else None)
            last = (when, problem, failed)
            if failed:
                patched = None  # the next failure needs its own patch line
    if last is None or not last[2] or (today - last[0]).days > LAUNCHER_LOG_DAYS:
        return None
    return last[1]


@dataclass
class HealthItem:
    key: str
    label: str
    status: str   # ok | warn | info
    detail: str


_PATHISH = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|/(?:home|Users|root|mnt|tmp)/)[^'\"\s,;)]*")


def _without_paths(text: str) -> str:
    """Text for a bug report: folder and file paths (they often contain a user name) become <path>."""
    return _PATHISH.sub("<path>", text or "")


def check_launcher_setup(user_dir: Path, logs_dir: Optional[Path] = None) -> List[HealthItem]:
    """Read-only checks of everything the app needs from the Paradox launcher.

    The wording is safe to copy into a bug report: no playset or mod names, and paths are masked.
    """
    items: List[HealthItem] = []
    info = read_playsets(user_dir)
    if info.database is None:
        items.append(HealthItem("database", "Launcher database", "info",
                                "Not found yet. Start the Paradox launcher once, then check again."))
    elif info.error:
        layout = f" What it looks like: {_without_paths(info.found)}." if info.found else ""
        items.append(HealthItem("database", "Launcher database", "warn",
                                f"{info.database.name} was found, but couldn't be read: {_without_paths(info.error)}.{layout} "
                                "The app won't change anything while this is the case."))
    else:
        total = sum(len(l.entries) for l in info.listings)
        items.append(HealthItem("database", "Launcher database", "ok",
                                f"{info.database.name}: {len(info.listings)} playset(s), {total} mod entries, "
                                f"{'an active playset found' if info.active else 'no active playset'}."))
    running = launcher_running()
    if running:
        items.append(HealthItem("running", "Paradox launcher", "info",
                                "It's open right now. Close it before switching mods (the app refuses while it's open)."))
    elif running is None:
        items.append(HealthItem("running", "Paradox launcher", "warn",
                                "Couldn't tell whether it's open, so the app won't switch mods until that works."))
    else:
        items.append(HealthItem("running", "Paradox launcher", "ok", "It's closed, so switching mods is allowed."))
    folder = logs_dir if logs_dir is not None else launcher_logs_dir()
    problem = find_launcher_update_problem(folder)
    if problem is not None:
        what = ""
        if problem.code:
            what += f" Code: {problem.code}."
        if problem.file:
            what += f" Its patch failed on the file {problem.file}."
        why = (" This usually means a file in the launcher's own folder was changed (for example a custom "
               "steam_api64.dll).") if problem.code == "xdelta-patch-failure" else ""
        items.append(HealthItem("update", "Launcher self-update", "warn",
                                f"The Paradox launcher couldn't update itself the last time it tried "
                                f"({problem.time} UTC).{what}{why} Your launcher may keep working on its current version."))
    elif folder is None:
        items.append(HealthItem("update", "Launcher self-update", "info", "Only checked on Windows."))
    else:
        try:
            has_logs = folder.is_dir() and any(_LOG_NAME.fullmatch(p.name) for p in folder.iterdir())
        except OSError:
            has_logs = False
        items.append(HealthItem("update", "Launcher self-update", "ok" if has_logs else "info",
                                "The launcher's last update attempt didn't fail." if has_logs
                                else "The launcher's log folder wasn't found, so this couldn't be checked."))
    return items


def check_launcher_closed() -> None:
    """Raise PlaysetError unless the Paradox launcher is known to be closed. The launcher keeps its own
    copy of the playsets while it's open (and writes it back when it closes), so changes made meanwhile are lost."""
    running = launcher_running()
    if running:
        raise PlaysetError("Close the Paradox launcher first, then try again. "
                           "(It keeps its own copy of your playsets while it's open.)", "launcherRunning")
    if running is None:
        raise PlaysetError("Couldn't check whether the Paradox launcher is running, so nothing was changed. "
                           "Make sure it's closed and try again.", "launcherUnknown")


def _as_bool(value: Any) -> bool:
    """A mod's on/off value; the launcher's default for a missing value is "on"."""
    return value is None or _truthy(value)


def _like(current: Any, on: bool) -> Any:
    """The value to store for ``on``, written the same way as the value already there."""
    if isinstance(current, str):
        if current.lower() in ("true", "false"):
            return "true" if on else "false"
        return "1" if on else "0"
    return 1 if on else 0


def _playset_dir(mod_dir: Path) -> Path:
    return absolute(mod_dir) / BACKUP_DIR_NAME / PLAYSET_HISTORY_DIR


def _backup_database(database: Path, target: Path) -> None:
    """A consistent full copy of the database, taken by SQLite (through a separate connection,
    while ours holds the write lock, so it's exactly the state just before the change)."""
    import sqlite3
    deadline = time.monotonic() + BACKUP_TIME_LIMIT

    def give_up_if_slow(status: int, remaining: int, total: int) -> None:
        if time.monotonic() > deadline:
            raise PlaysetError("Backing up the launcher's database took too long, so nothing was changed.", "busy")

    source = sqlite3.connect(str(database), timeout=2)
    try:
        source.execute("PRAGMA query_only = ON")
        copy = sqlite3.connect(str(target))
        try:
            source.backup(copy, pages=256, progress=give_up_if_slow)
        finally:
            copy.close()
    finally:
        source.close()


def set_playset_mods(user_dir: Path, mod_dir: Path, wanted: Dict[str, Tuple[bool, bool]], playset_id: str,
                     database_name: Optional[str] = None, undo_of: Optional[str] = None,
                     skip_changed: bool = False) -> PlaysetRecord:
    """Turn mods on or off in one launcher playset; returns the record of what changed.

    ``wanted`` maps a mod's .mod file name to (on now, as the user saw it; on after).
    ``playset_id`` is the playset the user saw: any playset, active or not (a change in a
    playset that isn't active only matters once it is made active in the launcher). Only the
    "enabled" value of those mods in that playset is changed, in one transaction; nothing
    else in the database is touched. Inside that transaction, before changing anything, a
    full copy of the database is saved; afterwards a record is written so it can be undone.

    Refuses (PlaysetError, nothing changed) when: the launcher's database is missing, isn't
    the one the user saw (``database_name``) or is laid out differently than expected, the
    playset isn't there (any more), a mod isn't in it,
    or a mod's state differs from what the user saw (unless ``skip_changed``, which leaves
    those mods out and lists them in ``skipped``), or unless the Paradox launcher is known to
    be closed (codes ``launcherRunning`` and ``launcherUnknown``).
    """
    import sqlite3
    check_launcher_closed()
    database = find_launcher_database(absolute(user_dir))
    if database is None:
        raise PlaysetError("The launcher's database wasn't found. Start the Paradox launcher once, then try again.", "missing")
    if database_name is not None and database.name != database_name:
        raise PlaysetError("The launcher's database isn't the one this was made in (normal vs open beta launcher), "
                           "so nothing was changed.", "changed")
    folder = _playset_dir(mod_dir)
    backup_name = ""
    skipped: List[str] = []
    try:
        connection = sqlite3.connect(str(database), timeout=2, isolation_level=None)
    except sqlite3.Error as exc:
        raise PlaysetError(f"The launcher's database couldn't be opened: {exc}")
    try:
        try:
            for table, wanted_columns in _PLAYSET_SCHEMA.items():
                have = [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
                if any(c not in have for c in wanted_columns):
                    raise PlaysetError("The launcher's database is laid out differently than expected, so nothing was "
                                       "changed. (A launcher update may have changed it.)", "layout")
            if connection.execute("SELECT count(*) FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'playsets_mods'"
                                  ).fetchone()[0]:
                raise PlaysetError("The launcher's database has rules (triggers) this app doesn't know, so to be safe "
                                   "nothing was changed.", "layout")
            connection.execute("BEGIN IMMEDIATE")  # waits up to 2 s for the launcher to finish a save
            try:
                playsets = connection.execute("SELECT id, name, isActive FROM playsets").fetchall()
                target = [(pid, name, flag) for pid, name, flag in playsets if str(pid) == playset_id]
                if len(target) != 1:
                    raise PlaysetError("That playset isn't in the launcher any more, so nothing was changed.", "changed")
                playset_name = str(target[0][1])
                has_names = any(row[1] == "displayName" for row in connection.execute("PRAGMA table_info(mods)"))
                rows = connection.execute(
                    "SELECT pm.modId, m.gameRegistryId, pm.enabled, " + ("m.displayName" if has_names else "NULL") +
                    " FROM playsets_mods AS pm JOIN mods AS m ON m.id = pm.modId WHERE pm.playsetId = ?",
                    (target[0][0],)).fetchall()
                by_file: Dict[str, List[Tuple[Any, Any]]] = {}
                names: Dict[str, str] = {}
                for mod_id, registry_id, enabled, display in rows:
                    file = _mod_file(registry_id)
                    if file:
                        by_file.setdefault(file.lower(), []).append((mod_id, enabled))
                        if display:
                            names[file.lower()] = str(display)
                updates = []
                for file, (seen, after) in wanted.items():
                    found = by_file.get(file.lower(), [])
                    problem = None
                    if len(found) != 1:
                        problem = f"{file} isn't in that playset (any more), so nothing was changed."
                    elif _as_bool(found[0][1]) != seen:
                        problem = ("A mod was turned on or off in the launcher meanwhile, so nothing was changed. "
                                   "Press Check again to see it as it is now.")
                    if problem:
                        if skip_changed:
                            skipped.append(file)
                            continue
                        raise PlaysetError(problem, "changed")
                    if seen != after:
                        updates.append((file, found[0][0], found[0][1], seen, after))
                changes: List[PlaysetChange] = []
                if updates:
                    # The exact state just before the change (we hold the write lock, so nothing can save in between).
                    folder.mkdir(parents=True, exist_ok=True)
                    stamp = _run_stamp(folder)
                    record_id, n = stamp, 1
                    while (folder / f"{record_id}.json").exists() or (folder / f"{record_id}.sqlite.bak").exists():
                        n += 1
                        record_id = f"{stamp}-{n}"
                    backup_name = f"{record_id}.sqlite.bak"
                    _backup_database(database, folder / backup_name)
                for file, mod_id, current, seen, after in updates:
                    cursor = connection.execute("UPDATE playsets_mods SET enabled = ? WHERE playsetId = ? AND modId = ?",
                                                (_like(current, after), target[0][0], mod_id))
                    if cursor.rowcount != 1:
                        raise PlaysetError("The launcher's database didn't change as expected, so nothing was changed.")
                    changes.append(PlaysetChange(file, names.get(file.lower(), file), seen, after))
                connection.execute("COMMIT")
            except BaseException:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass  # already rolled back
                raise
        except BaseException as exc:
            # Nothing was changed: the copy taken first isn't needed.
            if backup_name:
                try:
                    (folder / backup_name).unlink()
                except OSError:
                    pass
            if isinstance(exc, OSError):
                raise PlaysetError(f"Couldn't save a backup of the launcher's database ({describe_os_error(exc)}), "
                                   "so nothing was changed.", "backup")
            if not isinstance(exc, sqlite3.Error):
                raise
            if "locked" in str(exc) or "busy" in str(exc):
                raise PlaysetError("The launcher's database is busy. Make sure the Paradox launcher is closed, then try again.",
                                   "busy")
            raise PlaysetError(f"The launcher's database couldn't be changed: {exc}")
    finally:
        connection.close()

    # The change is made. From here on, problems only become a warning: the change stands.
    record = PlaysetRecord(record_id if changes else "", time.strftime("%Y-%m-%dT%H:%M:%S"), playset_name, changes,
                           undo_of, backup_name or None, str(target[0][0]), database.name, skipped)
    if not changes:
        return record
    try:
        _write_bytes_atomic(folder / f"{record.id}.json", json.dumps({
            "version": 1, "time": record.time, "playset": record.playset, "playsetId": record.playset_id,
            "database": record.database, "undoOf": undo_of, "backup": backup_name,
            "changes": [{"file": c.file, "name": c.name, "before": c.before, "after": c.after} for c in changes],
        }, ensure_ascii=False, indent=1).encode("utf-8"))
    except OSError as exc:
        record.warning = (f"The change was made, but it couldn't be added to History ({describe_os_error(exc)}). "
                          f"A copy of the launcher's database from before it is in {folder / backup_name}.")
        return record
    try:
        backups = sorted((p for p in folder.glob("*.sqlite.bak") if _PLAYSET_RECORD.fullmatch(p.name[:-len(".sqlite.bak")])),
                         key=lambda p: _run_sort_key(p.name[:-len(".sqlite.bak")]))
        for old in backups[:-MAX_PLAYSET_DB_BACKUPS]:
            old.unlink()
    except OSError:
        pass  # old copies only take space
    return record


def list_playset_history(mod_dir: Path) -> List[PlaysetRecord]:
    """Playset changes made from the app, newest first."""
    folder = _playset_dir(mod_dir)
    records: List[PlaysetRecord] = []
    try:
        files = [p for p in folder.glob("*.json") if _PLAYSET_RECORD.fullmatch(p.stem) and not p.is_symlink()]
    except OSError:
        return []
    for path in files:
        try:
            data = json.loads(read_text(path))
            changes = [PlaysetChange(str(c["file"]), str(c.get("name") or c["file"]), bool(c["before"]), bool(c["after"]))
                       for c in data["changes"] if isinstance(c, dict) and _mod_file("mod/" + str(c.get("file", "")))]
            playset_id = data["playsetId"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if changes and isinstance(playset_id, str):
            records.append(PlaysetRecord(path.stem, str(data.get("time", "")), str(data.get("playset", "")), changes,
                                         data.get("undoOf") if isinstance(data.get("undoOf"), str) else None,
                                         data.get("backup") if isinstance(data.get("backup"), str) else None,
                                         playset_id, str(data.get("database", ""))))
    return sorted(records, key=lambda r: _run_sort_key(r.id), reverse=True)


def undo_playset_change(user_dir: Path, mod_dir: Path, record_id: str) -> PlaysetRecord:
    """Put the mods of one recorded change back as they were, in the playset it changed.
    Mods changed again since (or no longer in that playset) are left alone and listed in ``skipped``."""
    record = next((r for r in list_playset_history(mod_dir) if r.id == record_id), None)
    if record is None:
        raise PlaysetError("That change isn't in the history any more.", "unknown")
    return set_playset_mods(user_dir, mod_dir, {c.file: (c.after, c.before) for c in record.changes},
                            record.playset_id, record.database or None, undo_of=record_id, skip_changed=True)


# --------------------------------------------------------------------------
# Optional online checks (only when switched on in the app)
# --------------------------------------------------------------------------

STEAM_DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
REPO = "ohjayp3/HOI4-Mod-Manager"
GITHUB_LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
WORKSHOP_PAGE = "https://steamcommunity.com/sharedfiles/filedetails/?id="
ONLINE_TIMEOUT = 15            # seconds per request
ONLINE_MAX_BYTES = 5_000_000   # largest reply read
STEAM_BATCH = 100              # workshop ids per request


class OnlineError(Exception):
    """A plain-English reason an online check didn't work (``status``: the HTTP error code, if any)."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def _test_url(env: str, default: str) -> str:
    """Tests may point the online checks at a local fake server, never anywhere else."""
    from urllib.parse import urlsplit
    value = os.environ.get(env, "")
    try:
        parts = urlsplit(value)
        local = (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost") and parts.port
                 and "@" not in parts.netloc)
    except ValueError:
        local = False
    return value if local else default


def _fetch_json(url: str, data: Optional[bytes] = None) -> Any:
    import http.client
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, data=data, headers={
        "User-Agent": "HOI4ModManager", "Accept": "application/json",
        **({"Content-Type": "application/x-www-form-urlencoded"} if data is not None else {})})
    try:
        with urllib.request.urlopen(request, timeout=ONLINE_TIMEOUT) as res:
            body = res.read(ONLINE_MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise OnlineError(f"the server answered with error {exc.code}", exc.code)
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise OnlineError(f"couldn't connect ({reason})")
    except (http.client.HTTPException, ValueError) as exc:  # a broken or cut-off answer (proxy, captive portal, ...)
        raise OnlineError(f"the connection broke off ({exc.__class__.__name__})")
    if len(body) > ONLINE_MAX_BYTES:
        raise OnlineError("the answer was unexpectedly large")
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise OnlineError("the answer wasn't in the expected format")


def fetch_workshop_details(ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """Steam's public Workshop details for these mods: ``{id: {"result", "time_updated", "title"}}``.

    Only the workshop ids are sent. ``result`` 1 means the item exists; anything
    else means it was removed or made private. Raises ``OnlineError``.
    """
    from urllib.parse import urlencode
    wanted = [i for i in dict.fromkeys(ids) if _DIGITS.fullmatch(i)]
    url = _test_url("HOI4_CHECKER_STEAM_API", STEAM_DETAILS_URL)
    found: Dict[str, Dict[str, Any]] = {}
    for start in range(0, len(wanted), STEAM_BATCH):
        batch = wanted[start:start + STEAM_BATCH]
        form = [("itemcount", str(len(batch)))] + [(f"publishedfileids[{n}]", wid) for n, wid in enumerate(batch)]
        data = _fetch_json(url, urlencode(form).encode("ascii"))
        items = data.get("response", {}).get("publishedfiledetails") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise OnlineError("Steam's answer wasn't in the expected format")
        for item in items:
            if not isinstance(item, dict):
                continue
            wid = str(item.get("publishedfileid", ""))
            if wid not in batch:
                continue
            updated = item.get("time_updated")
            found[wid] = {
                "result": item.get("result") if isinstance(item.get("result"), int) else 0,
                "time_updated": updated if isinstance(updated, int) and updated > 0 else None,
                "title": item.get("title") if isinstance(item.get("title"), str) else None,
            }
    return found


_ACF_ITEM_TIME = re.compile(r'"(\d+)"\s*\{[^{}]*?"timeupdated"\s*"(\d+)"', re.IGNORECASE)


def read_workshop_acf(library: Path) -> Dict[str, int]:
    """When Steam last updated each installed workshop item (from Steam's own record), if available."""
    path = library / "steamapps" / "workshop" / f"appworkshop_{HOI4_APP_ID}.acf"
    try:
        text = read_text(path)
    except OSError:
        return {}
    start = text.lower().find('"workshopitemsinstalled"')
    if start < 0:
        return {}
    depth, begin, end = 0, -1, -1
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
            if begin < 0:
                begin = i
        elif text[i] == "}":
            depth -= 1
            if depth == 0 and begin >= 0:
                end = i
                break
    section = text[begin:end] if begin >= 0 and end > begin else ""
    return {m.group(1): int(m.group(2)) for m in _ACF_ITEM_TIME.finditer(section)}


def update_state(remote: Optional[Dict[str, Any]], steam_time: Optional[int],
                 file_time: Optional[float]) -> Tuple[str, Optional[float], str]:
    """``(state, local time, source)``: state is update / maybe / current / gone / unknown.

    Steam's own record of the installed version is used when there is one. Otherwise
    the newest file time in the mod folder stands in for "when it was downloaded";
    that isn't reliable (downloaders and unpacked zips can keep the author's file
    times), so a newer Workshop version then only counts as "maybe".
    """
    if remote is None:
        return "unknown", None, ""
    if remote["result"] != 1:
        return "gone", None, ""
    published = remote["time_updated"]
    if published is None:
        return "unknown", None, ""
    if steam_time:
        return ("update" if published > steam_time else "current"), float(steam_time), "steam"
    if file_time is not None:
        # A minute's leeway for clocks and for files being written during a download.
        return ("maybe" if published > file_time + 60 else "current"), file_time, "files"
    return "unknown", None, ""


def version_numbers(text: str) -> Tuple[int, ...]:
    """(1, 2) for "v1.2" or "1.2.0"; for a pre-release like "1.2-rc1", the release it leads to: (1, 2)."""
    text = re.split(r"[-+ ]", (text or "").strip(), maxsplit=1)[0]
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    while numbers and numbers[-1] == 0:
        numbers.pop()  # 1.1 == 1.1.0
    return tuple(numbers)


def is_newer_version(candidate: str, current: str) -> bool:
    """Is ``candidate`` a later version than ``current``? A pre-release comes just before its release."""
    a, b = version_numbers(candidate), version_numbers(current)
    if not a or not b:
        return False

    def final(text: str) -> int:
        # "-rc1" marks a pre-release; "+build" info (even with a "-" in it) and spaces don't.
        return 0 if re.search(r"\d-", (text or "").strip().split("+", 1)[0]) else 1

    return (a, final(candidate)) > (b, final(current))


def fetch_latest_release() -> Dict[str, str]:
    """The newest published release of this app: ``{"version", "url"}``. Raises ``OnlineError``."""
    try:
        data = _fetch_json(_test_url("HOI4_CHECKER_GITHUB_API", GITHUB_LATEST_URL))
    except OnlineError as exc:
        if exc.status == 404:  # GitHub says this for private projects and for ones with no release yet
            raise OnlineError("GitHub has no public release of the app to compare with "
                              "(its project page may be private)", 404)
        raise
    if not isinstance(data, dict):
        raise OnlineError("GitHub's answer wasn't in the expected format")
    tag = data.get("tag_name")
    if not isinstance(tag, str) or not re.fullmatch(r"[vV]?\d+(\.\d+)*", tag) or not version_numbers(tag):
        raise OnlineError("GitHub's answer wasn't in the expected format")
    # The link is built here, not taken from the answer: only ever this project's own release page.
    return {"version": tag, "url": f"{RELEASES_PAGE}/tag/{tag}"}


def apply_if_unchanged(agreed: Dict[str, Tuple[str, Optional[str]]], workshop_dirs: Iterable[Path],
                       mod_dir: Path, emptied: Iterable[Path] = (), prune: bool = False,
                       out: Optional[TextIO] = None) -> Tuple[int, List[ModStatus]]:
    """Apply changes, but only to mods that are still exactly as the user saw them.

    ``agreed`` maps each ugc file path (as a string) to the ``(status, expected)``
    pair from the check the user looked at. The folders are scanned again right
    before writing; anything that changed since then is skipped and returned.
    Returns ``(failures, skipped)``.
    """
    workshop_dirs = list(workshop_dirs)
    fresh = scan(workshop_dirs, mod_dir, emptied)
    todo: List[ModStatus] = []
    skipped: List[ModStatus] = []
    for r in fresh:
        wanted = r.status in ("missing", "outdated") or (prune and r.status == "orphan")
        if not wanted:
            continue
        if agreed.get(str(r.ugc_path)) == (r.status, r.expected):
            todo.append(r)
        else:
            skipped.append(r)
    for r in skipped:
        print(f"  skipped {r.ugc_path.name}  ({r.name}): changed since the check",
              file=out if out is not None else sys.stdout)
    failures = apply(todo, mod_dir, prune=prune, dry_run=False, out=out) if todo else 0
    return failures, skipped


_LABELS = {
    "ok": "OK",
    "missing": "MISSING  (no ugc file yet)",
    "outdated": "OUTDATED (ugc file differs from the workshop mod)",
    "orphan": "ORPHAN   (mod folder is gone, e.g. unsubscribed; --prune / option P removes these)",
    "kept": "KEPT     (not a mod in the scanned workshop folders; always left alone)",
    "broken": "BROKEN   (workshop folder has no descriptor.mod, other .mod file or zip; still downloading?)",
    "error": "ERROR    (could not be read or checked)",
}


def summary_line(results: List[ModStatus]) -> str:
    counts = {k: sum(1 for r in results if r.status == k) for k in _LABELS}
    parts = [f"{counts['ok']} OK"]
    words = {"missing": "missing", "outdated": "outdated", "orphan": "orphaned (removed by P / --prune)",
             "kept": "kept", "broken": "broken", "error": "errors"}
    parts += [f"{counts[k]} {w}" for k, w in words.items() if counts[k]]
    return "Summary: " + ", ".join(parts)


def print_report(results: List[ModStatus], verbose: bool = False, brief: bool = False) -> None:
    """Full report, or with ``brief`` only errors, notes and the summary."""
    ok = [r for r in results if r.status == "ok"]
    if ok and not brief:
        print(f"\nOK: {len(ok)}" + ("" if verbose else "  (use --verbose to list them)"))
        if verbose:
            for r in ok:
                print(f"  {r.workshop_id:>12}  {r.name}")
    for key in (("error",) if brief else ("broken", "kept", "error", "missing", "outdated", "orphan")):
        group = [r for r in results if r.status == key]
        if not group:
            continue
        print(f"\n{_LABELS[key]}: {len(group)}")
        for r in group:
            line = f"  {r.workshop_id:>12}  {r.name}"
            if r.detail and key in ("error", "orphan", "kept"):
                line += f"  - {r.detail}"
            print(line)
    noted = [r for r in results if r.problems]
    if noted:
        print(f"\nNOTE: {len(noted)} mod(s) have a malformed descriptor.mod; unreadable parts were left out:")
        for r in noted:
            print(f"  {r.workshop_id:>12}  {r.name}: {'; '.join(r.problems[:3])}")
    print("\n" + summary_line(results))


def print_local(mods: List[LocalMod]) -> None:
    """Your own (non-Workshop) mods: listed so you're aware of them, never changed."""
    if not mods:
        return
    print(f"\nYOUR OWN MODS (not from the Workshop; only listed, never changed): {len(mods)}")
    for m in mods:
        line = f"  {m.file.name}  {m.name}"
        if m.status != "local":
            line += f"  - PROBLEM: {m.detail}"
        elif m.workshop_id:
            line += f"  - points into the downloaded Workshop mod {m.workshop_id}"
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


def _parse_args(argv: Optional[List[str]]) -> argparse.Namespace:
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
                        help="Remove ugc files whose mod folder in a scanned workshop folder is gone "
                             "(a backup copy is kept).")
    parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing.")
    parser.add_argument("--create-mod-dir", action="store_true",
                        help="Create the HOI4 mod folder if it does not exist yet.")
    parser.add_argument("--verbose", action="store_true", help="Also list every mod that is OK.")
    parser.add_argument("--brief", action="store_true",
                        help="Print only errors, notes and the summary, not the full report.")
    args = parser.parse_args(argv)
    if args.check and (args.prune or args.dry_run or args.create_mod_dir):
        parser.error("--check only reports, so it cannot be combined with --prune, --dry-run or --create-mod-dir")
    return args


def _run(args: argparse.Namespace) -> int:
    unreachable: List[Path] = []
    emptied: List[Path] = []
    if args.workshop_dir:
        workshop_dirs = [absolute(d) for d in args.workshop_dir]
    else:
        roots = [absolute(d) for d in args.steam_dir] if args.steam_dir else default_steam_roots()
        found = discover(roots)
        workshop_dirs, unreachable = found.workshop_dirs, found.unreachable_libraries
        emptied = found.emptied_workshop_dirs
    for d in workshop_dirs:
        if not d.is_dir():
            print(f"Warning: workshop folder not found: {d}", file=sys.stderr)
    workshop_dirs = [d for d in workshop_dirs if d.is_dir()]
    if not workshop_dirs:
        print(f"Could not find a HOI4 workshop folder (steamapps/workshop/content/{HOI4_APP_ID}).\n"
              "Pass it with --workshop-dir.", file=sys.stderr)
        return EXIT_NO_WORKSHOP

    mod_dir = absolute(args.mod_dir) if args.mod_dir else default_mod_dir()
    print("Workshop folder(s):")
    for d in workshop_dirs:
        print(f"  {d}")
    for lib in unreachable:
        print(f"Warning: Steam library not reachable (drive disconnected?): {lib}\n"
              "  ugc files for mods there are left alone.")
    print(f"Mod folder:\n  {mod_dir}")
    if mod_dir.exists() and not mod_dir.is_dir():
        print("That mod folder path is a file, not a folder. Pass the right one with --mod-dir.",
              file=sys.stderr)
        return EXIT_FAILED
    mod_dir_exists = mod_dir.is_dir()
    if not mod_dir_exists:
        print("  This folder does not exist yet. Usually that means the HOI4 launcher has never been\n"
              "  started, or this is the wrong folder (use --mod-dir to choose another).")

    results = scan(workshop_dirs, mod_dir, emptied)
    print_report(results, verbose=args.verbose, brief=args.brief)
    if not args.brief and mod_dir_exists:
        print_local(scan_local(mod_dir, workshop_dirs))
    had_errors = any(r.status == "error" for r in results)

    if args.check:
        if not mod_dir_exists:
            return EXIT_NO_MOD_DIR
        needs_work = any(r.status in ("missing", "outdated") for r in results)
        return EXIT_ATTENTION if (needs_work or had_errors) else EXIT_OK

    pending = [r for r in results if r.status in ("missing", "outdated") or (args.prune and r.status == "orphan")]
    if not pending:
        print("\nNothing to do - all downloaded mods have up-to-date ugc files.")
        return EXIT_ATTENTION if had_errors else EXIT_OK
    if not mod_dir_exists and not args.create_mod_dir and not args.dry_run:
        print("\nNot creating the mod folder. Start the HOI4 launcher once, or run again with "
              "--create-mod-dir.", file=sys.stderr)
        return EXIT_NO_MOD_DIR
    print("\nDry run - would:" if args.dry_run else "\nApplying:")
    failures = apply(results, mod_dir, prune=args.prune, dry_run=args.dry_run)
    if failures:
        print(f"\n{failures} file(s) could not be changed - see the messages above.", file=sys.stderr)
    return EXIT_ATTENTION if (failures or had_errors) else EXIT_OK


def main(argv: Optional[List[str]] = None) -> int:
    _safe_console_output()
    args = _parse_args(argv)
    try:
        return _run(args)
    except OSError as exc:
        print(f"\nStopped: a file or folder could not be read or written.\n  {describe_os_error(exc)}",
              file=sys.stderr)
        return EXIT_FAILED
    except Exception as exc:  # never let a crash look like an ordinary exit code
        print(f"\nStopped unexpectedly because of an internal error:\n  {describe_os_error(exc)}\n"
              "  No further files were changed. Please report this with the messages above.",
              file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
