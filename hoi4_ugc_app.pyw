#!/usr/bin/env python3
"""HOI4 Mod Manager - the app window.

Double-click this file. It opens HOI4 Mod Manager in its own app-style window
(Microsoft Edge or Google Chrome in "app" mode, or your normal browser if
neither works). Behind the window runs a tiny web server that:

* listens only on this computer (127.0.0.1), never on the network,
* is opened with a one-time link that is swapped for a private cookie on
  first load, and refuses every request without that cookie,
* uses the same code as ``hoi4_ugc.py``, so backups and the safe-removal
  rules are exactly the same (that code also reads and changes the Paradox
  launcher's playsets, only while the launcher is closed, with a backup first),
* stays running while the window is open (even minimised or hidden) and
  stops a few seconds after it is closed.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import glob
import hashlib
import io
import json
import os
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlparse

APP_FILE = Path(__file__).resolve()
HERE = APP_FILE.parent
FROZEN = bool(getattr(sys, "frozen", False))          # running as a packaged .exe
RESOURCES = Path(getattr(sys, "_MEIPASS", HERE))       # where ui/ lives
sys.path.insert(0, str(HERE))

import hoi4_ugc as core  # noqa: E402

UI_FILE = RESOURCES / "ui" / "index.html"


def _app_version() -> str:
    """The release this .exe was built for; "source" when running the script."""
    try:
        version = json.loads((RESOURCES / "app_version.json").read_text(encoding="utf-8")).get("version")
        if isinstance(version, str) and core.version_numbers(version):
            return version  # "0.0.0" (a test build, not a release) counts as no version
    except (OSError, ValueError, AttributeError):
        pass
    return os.environ.get("HOI4_CHECKER_VERSION", "source")


APP_VERSION = _app_version()
PROFILE_PREFIX = "hoi4-mod-manager-"
OLD_PROFILE_PREFIX = "hoi4-workshop-checker-"  # from before the rename; still cleaned up
LAUNCH_TIMEOUT = 30      # seconds for the app window to load before using the default browser
STARTUP_TIMEOUT = 300    # give up if no window ever connects
PRESENCE_GRACE = 10      # seconds with no open window (e.g. during a reload) before quitting
PRESENCE_ROUND = 50      # each presence request is answered after this long, then renewed
MAX_BODY = 1_000_000
MAX_HISTORY = 200        # history entries shown
CUSTOM_HEADER = "X-HOI4-Checker"   # forces a CORS preflight for any cross-site request

DETAILS = {
    "missing": "No launcher file yet. It will be created.",
    "outdated": "The launcher file differs from the workshop mod. It will be updated.",
    "broken": "The workshop folder has no descriptor.mod (or other .mod file) or zip. Steam may still be downloading it, or the mod may be built in an unusual way.",
    "ok": "Up to date.",
}


# --------------------------------------------------------------------------
# Diagnostic log (only with --log-file; never contains the keys)
# --------------------------------------------------------------------------

_log_lock = threading.Lock()
_log_path: Optional[Path] = None
_log_start = time.monotonic()


def log(message: str) -> None:
    if _log_path is None:
        return
    line = f"{time.monotonic() - _log_start:8.2f}s  {message}\n"
    with _log_lock:
        try:
            with open(_log_path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


# --------------------------------------------------------------------------
# Session state
# --------------------------------------------------------------------------

def full_path(text: Any) -> Optional[Path]:
    """An absolute path from user input, or None if it is empty or not a full path."""
    if not isinstance(text, str):
        return None
    text = text.strip().strip('"')
    if not text:
        return None
    p = Path(os.path.expanduser(text))
    return core.absolute(p) if p.is_absolute() else None


def same_secret(given: Any, expected: str) -> bool:
    if not isinstance(given, str) or not given:
        return False
    return secrets.compare_digest(given.encode("utf-8", "replace"), expected.encode("utf-8"))


def local_iso(when: Optional[float]) -> Optional[str]:
    """A file time as local "YYYY-MM-DDTHH:MM:SS", or None if it's missing or can't be shown."""
    if not when:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(when))
    except (OSError, OverflowError, ValueError):  # e.g. a negative time or a far-future year on Windows
        return None


def picture_version(folder: Path) -> Optional[str]:
    """For a mod with a picture: its file time in nanoseconds (part of the picture's address)."""
    path = core.find_thumbnail(folder)
    try:
        return str(max(path.stat().st_mtime_ns, 0)) if path is not None else None
    except OSError:
        return None


def mod_json(r: core.ModStatus, game_version: Optional[str] = None) -> Dict[str, Any]:
    if r.status == "orphan":
        details = f"The mod's folder is gone (usually an unsubscribed mod). {r.detail}."
    elif r.status == "kept":
        details = f"Left alone: {r.detail}."
    elif r.status == "error":
        details = f"Could not be checked: {r.detail}"
    else:
        details = DETAILS.get(r.status, r.detail)
    return {
        "id": r.workshop_id,
        "name": r.name,
        "status": r.status,
        "details": details,
        "problems": list(r.problems),
        "file": r.ugc_path.name,
        "oldLocation": r.old_location,
        "supportedVersion": r.supported_version,
        "compat": core.version_compat(r.supported_version, game_version),
    }


def local_json(m: core.LocalMod, game_version: Optional[str] = None) -> Dict[str, Any]:
    """One of your own mods (not from the Workshop). The app only reads these."""
    if m.status == "local-missing":
        details = m.detail
    elif m.status == "local-error":
        details = f"Could not be checked: {m.detail}"
    elif m.workshop_id:
        details = (f"Not from the Workshop: its .mod file points into the downloaded Workshop mod {m.workshop_id}'s "
                   f"folder ({m.location}). Steam can change or remove those files, so a copy of your own is safer.")
    else:
        details = f"Your own mod (not from the Workshop), loaded from {m.location}. The app never changes it."
        if m.detail:
            details += f" {m.detail}"
    return {
        "id": m.id,
        "name": m.name,
        "status": m.status,
        "details": details,
        "problems": list(m.problems),
        "file": m.file.name,
        "oldLocation": None,
        "supportedVersion": m.supported_version,
        "compat": core.version_compat(m.supported_version, game_version),
        "local": True,
    }


def settings_folders() -> Tuple[Path, Path]:
    """(the settings folder, the one used before the app was renamed from HOI4 Workshop Checker)."""
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        return base / "HOI4 Mod Manager", base / "HOI4 Workshop Checker"
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
        return base / "HOI4 Mod Manager", base / "HOI4 Workshop Checker"
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "hoi4-mod-manager", base / "hoi4-workshop-checker"


def _merge_folder(src: Path, dst: Path) -> None:
    """Move everything in ``src`` into ``dst`` (merging subfolders, never overwriting), then remove ``src``."""
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir() and not item.is_symlink() and target.is_dir():
            _merge_folder(item, target)
        elif not target.exists():
            item.rename(target)
    src.rmdir()  # raises if something couldn't be moved; the caller then keeps using what it can


def default_settings_path() -> Path:
    """Where the folders you used last time are remembered (and the launcher backups are kept).

    The folder from before the rename is moved to the new name the first time, so
    remembered folders, switches and backups carry over. If it can't be moved
    (e.g. it's in use), it's simply used where it is.
    """
    new, old = settings_folders()
    if new.exists() and not new.is_dir():
        return old / "settings.json"  # something else has the new name: keep the old folder
    if (new / "settings.json").exists() or not (old / "settings.json").is_file():
        return new / "settings.json"  # already moved, or nothing to carry over
    try:
        if new.is_dir():
            # A new folder exists already: move the old folder's contents into it (backups too).
            _merge_folder(old, new)
        else:
            old.rename(new)
    except OSError:
        # In use, or another copy of the app moved it a moment ago: use whichever holds the settings.
        if (new / "settings.json").exists():
            return new / "settings.json"
        return old / "settings.json"
    return new / "settings.json"


def load_settings(path: Optional[Path]) -> Dict[str, Any]:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(path: Optional[Path], data: Dict[str, Any]) -> Optional[str]:
    """Write the settings; returns why it couldn't, or None when saved (or nothing to save to)."""
    if path is None:
        return None
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")  # one per writer
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(path))
        return None
    except OSError as exc:
        log(f"could not save settings: {exc}")
        try:
            tmp.unlink()
        except OSError:
            pass
        return core.describe_os_error(exc)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Session:
    """Everything one window needs. Checks and changes run one at a time."""

    def __init__(self, workshop_dirs: Optional[List[Path]] = None, mod_dir: Optional[Path] = None,
                 settings_file: Optional[Path] = None):
        self.launch_code = secrets.token_urlsafe(32)   # one-time, travels in the start-up URL
        self.cookie_value = secrets.token_urlsafe(32)  # the real key, kept in an HttpOnly cookie
        self.cookie_name = "hoi4checker"
        self.code_used = False
        self.work_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.stopping = threading.Event()
        self.check_id = 0
        self.checked: Optional[Dict[str, Any]] = None
        self.started = time.monotonic()
        self.presence = 0
        self.ever_present = False
        self.last_absent = time.monotonic()
        self.pickers: Set[subprocess.Popen] = set()
        self.settings_file = settings_file
        self.explicit_folders = workshop_dirs is not None or mod_dir is not None
        self.prefs: Dict[str, Any] = load_settings(settings_file)  # also used when nothing is saved to disk
        self.settings_lock = threading.Lock()  # so two changes at once can't undo each other
        self.details_cache: Optional[Dict[str, Any]] = None
        self.details_lock = threading.Lock()  # one details computation at a time; others reuse it
        # Workshop folder -> ModFiles, reused by the re-check after Fix or Undo (which don't touch
        # workshop folders). Emptied by every Check, so a mod Steam updated is always read again.
        self.files_cache: Dict[str, core.ModFiles] = {}
        self.picture_folders: Dict[str, Path] = {}  # mod id -> workshop folder, from the latest check
        self.updates_cache: Optional[Dict[str, Any]] = None
        self.updates_lock = threading.Lock()  # one Steam request per check, not one per click
        # Steam's answer, reused after Fix or Undo (same mods); asked again on every Check.
        self.remote_cache: Optional[Tuple[Set[str], Dict[str, Dict[str, Any]]]] = None
        self.latest_release: Optional[Dict[str, str]] = None
        self.release_lock = threading.Lock()

        if workshop_dirs is None:
            found = core.discover(core.default_steam_roots())
            self.auto_dirs = found.workshop_dirs
            self.libraries = found.libraries
            self.emptied = found.emptied_workshop_dirs
            self.unreachable = found.unreachable_libraries
        else:
            self.auto_dirs, self.emptied, self.unreachable = list(workshop_dirs), [], []
            self.libraries = []
        self.default_mod_dir = mod_dir if mod_dir is not None else core.default_mod_dir()

    # -- lifetime ------------------------------------------------------------

    def window_opened(self) -> None:
        with self.state_lock:
            self.presence += 1
            self.ever_present = True
            log(f"window connected (open connections: {self.presence})")

    def window_closed(self, reason: str = "") -> None:
        with self.state_lock:
            self.presence -= 1
            if self.presence <= 0:
                self.presence = 0
                self.last_absent = time.monotonic()
            log(f"window connection ended: {reason} (open connections: {self.presence})")

    def should_quit(self) -> bool:
        now = time.monotonic()
        if self.work_lock.locked():
            return False  # never quit in the middle of writing files
        with self.state_lock:
            if self.presence > 0:
                return False
            if not self.ever_present:
                return now - self.started > STARTUP_TIMEOUT
            return now - self.last_absent > PRESENCE_GRACE

    def close_pickers(self) -> None:
        for p in list(self.pickers):
            kill_tree(p)

    # -- API ------------------------------------------------------------------

    def state(self) -> Dict[str, Any]:
        dirs = [str(d) for d in self.auto_dirs]
        mod_dir = self.default_mod_dir
        game_dir = ""
        remembered = False
        saved = {} if self.explicit_folders else load_settings(self.settings_file)
        saved_dirs = [full_path(d) for d in saved.get("workshopDirs") or []] if isinstance(
            saved.get("workshopDirs"), list) else []
        if saved_dirs and all(d is not None and d.is_dir() for d in saved_dirs):
            dirs = [str(d) for d in saved_dirs]
            remembered = True
        saved_mod = full_path(saved.get("modDir"))
        if saved_mod is not None and (saved_mod.is_dir() or saved_mod.parent.is_dir()):
            mod_dir = saved_mod
            remembered = True
        saved_game = full_path(saved.get("gameDir"))
        if saved_game is not None and core.is_game_dir(saved_game):
            game_dir = str(saved_game)
        with self.work_lock:
            launcher = self._launcher(Path(game_dir) if game_dir else self._known_game_dir())
        return {
            "workshopDirs": dirs,
            "modDir": str(mod_dir),
            "modDirExists": mod_dir.is_dir(),
            "gameDir": game_dir,
            "remembered": remembered,
            "launcher": launcher,
            "online": self._online(),
            "unreachable": [str(d) for d in self.unreachable],
        }

    # -- remembered settings --------------------------------------------------

    def _settings(self) -> Dict[str, Any]:
        return dict(load_settings(self.settings_file) if self.settings_file else self.prefs)

    def _save(self, **updates: Any) -> Optional[str]:
        """Change some settings (read, merge and write as one step). Returns why saving failed, if it did."""
        with self.settings_lock:
            merged = self._settings()
            merged.update(updates)
            problem = save_settings(self.settings_file, merged)
            if problem is None:
                self.prefs = merged  # only what was really saved
            return problem

    # -- "keep the launcher set to GOG" -----------------------------------------

    def _backup_dir(self) -> Path:
        if self.settings_file is not None:
            return self.settings_file.parent / "backups"
        return self.default_mod_dir / core.BACKUP_DIR_NAME

    def _launcher(self, game_dir: Optional[Path]) -> Optional[Dict[str, Any]]:
        """Check the launcher's distPlatform and, if wanted, put "gog" back after a game update."""
        if game_dir is None:
            return None
        platform = core.read_launcher_platform(game_dir)
        if platform is None:
            return None
        keep = self._settings().get("keepGog")
        if keep is None and platform == "gog" and core.in_steam_library(game_dir):
            # A Steam install set to "gog": the user did that on purpose, so keep it that way.
            keep = True
            self._save(keepGog=True)
        status: Dict[str, Any] = {"folder": str(game_dir), "platform": platform, "keepGog": bool(keep),
                                  "changed": False, "was": None, "backup": None, "error": None}
        if keep and platform != "gog":
            try:
                backup = core.set_launcher_platform(game_dir, "gog", self._backup_dir())
                status.update(platform="gog", changed=True, was=platform, backup=str(backup) if backup else None)
                log(f"launcher distPlatform was {platform!r}; set back to 'gog' (backup: {backup})")
            except (OSError, ValueError) as exc:
                status["error"] = (core.describe_os_error(exc) if isinstance(exc, OSError) else str(exc))
                log(f"could not set the launcher back to gog: {status['error']}")
        return status

    def _known_game_dir(self) -> Optional[Path]:
        saved = full_path(self._settings().get("gameDir"))
        if saved is not None and core.is_game_dir(saved):
            return saved
        libraries = list(self.libraries)
        for d in self.auto_dirs:
            try:
                libraries.append(core.library_of(d))
            except IndexError:
                pass
        found = core.detect_game_version(libraries)
        return found[1] if found else None

    def _online(self) -> Dict[str, Any]:
        prefs = self._settings()
        return {"modUpdates": bool(prefs.get("checkModUpdates")), "appUpdates": bool(prefs.get("checkAppUpdates")),
                "version": APP_VERSION}

    def settings(self, body: Dict[str, Any]) -> Dict[str, Any]:
        for key, pref in (("modUpdates", "checkModUpdates"), ("appUpdates", "checkAppUpdates")):
            if key in body:
                problem = self._save(**{pref: bool(body.get(key))})
                if key == "modUpdates":
                    self.updates_cache = None
                if problem:
                    raise ApiError(500, "settings", f"Couldn't save that setting ({problem}). "
                                                    "Check that your user folder isn't full or read-only.")
        if "keepGog" not in body and "gameDir" not in body:
            return {"online": self._online()}
        if "keepGog" in body:
            self._save(keepGog=bool(body.get("keepGog")))
        game_dir = self._game_dir(body) or self._known_game_dir()
        with self.work_lock:
            return {"launcher": self._launcher(game_dir), "online": self._online()}

    def _game_dir(self, body: Dict[str, Any]) -> Optional[Path]:
        """The game folder the user chose, if any (only used for the version check)."""
        raw = body.get("gameDir")
        if raw in (None, ""):
            return None
        game = full_path(raw)
        if game is None or not core.is_game_dir(game):
            raise ApiError(400, "game", "That isn't a Hearts of Iron IV game folder. Choose the folder that "
                           "contains hoi4.exe and launcher-settings.json, or leave it empty.")
        return game

    def _folders(self, body: Dict[str, Any]) -> Tuple[List[Path], Path]:
        raw_dirs = body.get("workshopDirs")
        if not isinstance(raw_dirs, list) or not raw_dirs:
            raise ApiError(400, "workshop", "Choose your workshop folder first. "
                           "It ends in steamapps\\workshop\\content\\394360.")
        dirs = [full_path(d) for d in raw_dirs]
        if any(d is None for d in dirs):
            raise ApiError(400, "workshop", "Enter the full path of the workshop folder, or use Browse.")
        missing = [str(d) for d in dirs if d is not None and not d.is_dir()]
        if missing:
            raise ApiError(400, "workshop", "This workshop folder was not found: " + " | ".join(missing))
        mod_dir = full_path(body.get("modDir"))
        if mod_dir is None:
            raise ApiError(400, "moddir", "Enter the full path of your HOI4 mod folder, or use Browse. "
                           "It is usually Documents\\Paradox Interactive\\Hearts of Iron IV\\mod.")
        if mod_dir.exists() and not mod_dir.is_dir():
            raise ApiError(400, "moddir", f"This is a file, not a folder: {mod_dir}")
        return [d for d in dirs if d is not None], mod_dir

    def _game(self, dirs: List[Path], chosen: Optional[Path] = None) -> Optional[Tuple[str, Path]]:
        """The installed game's version: the chosen folder, else the checked folders' Steam
        libraries, then all Steam libraries, then GOG and other usual places."""
        if chosen is not None:
            version = core.read_game_version(chosen)
            return (version, chosen) if version else None
        libraries: List[Path] = []
        for d in dirs:
            try:
                libraries.append(core.library_of(d))
            except IndexError:
                pass
        libraries += [lib for lib in self.libraries if lib not in libraries]
        return core.detect_game_version(libraries)

    def _result(self, results: List[core.ModStatus], mod_dir: Path, dirs: List[Path],
                emptied: List[Path], game_dir: Optional[Path] = None) -> Dict[str, Any]:
        self.check_id += 1
        locals_ = core.scan_local(mod_dir, dirs)  # only read: never in "agreed", so never changed
        self.checked = {
            "id": self.check_id,
            "dirs": dirs,
            "modDir": mod_dir,
            "emptied": emptied,
            "gameDir": game_dir,
            "agreed": {str(r.ugc_path): (r.status, r.expected) for r in results},
            # Workshop folders of this check: the only places details and thumbnails are read from.
            "folders": {r.workshop_id: r.mod_folder for r in results if r.mod_folder is not None},
            "names": {r.workshop_id: r.name for r in results},
            "dependencies": {m.id: m.dependencies for m in locals_},
            # The .mod file of each listed mod, to match it with the launcher's playset.
            "files": {**{r.workshop_id: r.ugc_path.name for r in results}, **{m.id: m.file.name for m in locals_}},
        }
        # Your own mods' folders are read for details, pictures and conflicts too (only read).
        for m in locals_:
            self.checked["names"][m.id] = m.name
            if m.folder is not None and m.workshop_id is None:
                self.checked["folders"][m.id] = m.folder
        self.picture_folders = dict(self.checked["folders"])
        counts: Dict[str, int] = {}
        for status in [r.status for r in results] + [m.status for m in locals_]:
            counts[status] = counts.get(status, 0) + 1
        game = self._game(dirs, game_dir)
        version = game[0] if game else None
        return {
            "checkId": self.check_id,
            "mods": [mod_json(r, version) for r in results] + [local_json(m, version) for m in locals_],
            "game": {"version": game[0], "folder": str(game[1])} if game else None,
            "counts": counts,
            "modDir": str(mod_dir),
            "modDirExists": mod_dir.is_dir(),
        }

    def check(self, body: Dict[str, Any]) -> Dict[str, Any]:
        dirs, mod_dir = self._folders(body)
        game_dir = self._game_dir(body)
        auto = [str(d) for d in self.auto_dirs]
        emptied = self.emptied if [str(d) for d in dirs] == auto else []
        with self.work_lock:
            results = core.scan(dirs, mod_dir, emptied)
            # The old check ends first, so a details reading still in progress for it can't be stored
            # in the new (empty) cache below; it only stores while its own check is current.
            self.checked = None
            self.files_cache = {}  # read every workshop folder afresh after a Check
            self.remote_cache = None
            result = self._result(results, mod_dir, dirs, emptied, game_dir)
            found = Path(result["game"]["folder"]) if result["game"] else game_dir
            result["launcher"] = self._launcher(found)
        # Remember the folders you chose for next time. Folders that were simply found automatically
        # aren't saved, so they're looked for again (e.g. a Steam library added later is picked up).
        chosen_dirs = [] if [str(d) for d in dirs] == auto else [str(d) for d in dirs]
        chosen_mod = "" if mod_dir == self.default_mod_dir else str(mod_dir)
        self._save(workshopDirs=chosen_dirs, modDir=chosen_mod, gameDir=str(game_dir) if game_dir else "")
        return result

    def apply(self, body: Dict[str, Any]) -> Dict[str, Any]:
        dirs, mod_dir = self._folders(body)
        prune = bool(body.get("prune"))
        with self.work_lock:
            checked = self.checked
            if checked is None or body.get("checkId") != checked["id"]:
                raise ApiError(409, "stale", "Something changed since that check. Press Check mods again.")
            if dirs != checked["dirs"] or mod_dir != checked["modDir"]:
                raise ApiError(409, "stale", "The folders changed since the check. Press Check mods again.")
            if not mod_dir.is_dir() and not body.get("createModDir"):
                raise ApiError(409, "needModDir", f"Your HOI4 mod folder does not exist yet: {mod_dir}")
            out = io.StringIO()
            failures, skipped = core.apply_if_unchanged(
                checked["agreed"], dirs, mod_dir, checked["emptied"], prune=prune, out=out)
            results = core.scan(dirs, mod_dir, checked["emptied"])
            result = self._result(results, mod_dir, dirs, checked["emptied"], checked["gameDir"])
        result.update({"failures": failures, "skipped": [r.name for r in skipped], "log": out.getvalue()})
        return result

    def browse(self, body: Dict[str, Any]) -> Dict[str, Any]:
        title = {
            "workshop": "Choose the workshop folder (…/workshop/content/394360)",
            "game": "Choose your Hearts of Iron IV game folder (the one with hoi4.exe)",
        }.get(body.get("kind"), "Choose the Hearts of Iron IV 'mod' folder")
        start = full_path(body.get("current"))
        initial = str(start) if start is not None and start.is_dir() else ""
        return {"path": pick_folder(title, initial, self)}

    # -- mod details --------------------------------------------------------------------

    def details(self, body: Dict[str, Any]) -> Dict[str, Any]:
        with self.details_lock:  # a second request for the same check waits for the first one's answer
            checked = self.checked
            if checked is None or body.get("checkId") != checked["id"]:
                raise ApiError(409, "stale", "Press Check mods again.")
            cached = self.details_cache
            if cached is not None and cached["checkId"] == checked["id"]:
                return cached
            cache = self.files_cache  # the one this check's readings are kept in (a Check replaces it)
            files = self._mod_files(checked, cache=cache)
            steam_times = self._steam_times(checked)
            # Your mod's own .mod file can list dependencies too. Added to a copy: the cached reading of the
            # folder is shared (two .mod files can point at one folder) and reused after Fix or Undo.
            for mid, deps in checked["dependencies"].items():
                if mid in files:
                    files[mid] = dataclasses.replace(
                        files[mid], dependencies=files[mid].dependencies + [d for d in deps if d not in files[mid].dependencies])
            conflicts = core.find_conflicts(files, checked["names"])
            if conflicts is None:  # too many to compare: don't keep millions of paths around until the next Check
                for info in list(files.values()) + list(cache.values()):
                    if info.game_files:
                        info.game_files = set()
                        info.too_many = True
            mods: Dict[str, Any] = {}
            for wid, info in files.items():
                updated = steam_times.get(wid) or info.newest  # Steam's own record first
                mods[wid] = {
                    "size": info.size,
                    "files": info.count,
                    "updated": local_iso(updated),
                    "updatedFrom": "steam" if steam_times.get(wid) else "files",
                    "thumb": picture_version(checked["folders"][wid]),
                    "error": info.error,
                    "conflicts": [{"id": c.other, "name": checked["names"].get(c.other, c.other), "files": c.files,
                                   "examples": c.examples, "replaced": c.replaced, "replacing": c.replacing,
                                   "intended": c.intended}
                                  for c in (conflicts or {}).get(wid, [])],
                }
            workshop = {w: f for w, f in files.items() if not w.startswith(core.LOCAL_ID_PREFIX)}
            for mid, info in files.items():
                if mid in workshop:
                    continue
                base = core.based_on(info, info.dependencies, workshop, checked["names"])
                if base is None:
                    continue
                wid, how = base
                base_time = steam_times.get(wid) or workshop[wid].newest
                newer = bool(base_time and info.newest and base_time > info.newest + 60)
                mods[mid]["basedOn"] = {"id": wid, "name": checked["names"].get(wid, wid), "how": how,
                                        "updated": local_iso(base_time), "newer": newer}
            result = {"checkId": checked["id"], "mods": mods, "conflictsSkipped": conflicts is None}
            self.details_cache = result
            return result

    def _mod_files(self, checked: Dict[str, Any], workshop_only: bool = False,
                   cache: Optional[Dict[str, core.ModFiles]] = None) -> Dict[str, core.ModFiles]:
        """Size, files and times of each mod of a check (call with details_lock held)."""
        if cache is None:
            cache = self.files_cache  # a Check replaces it; results read before that mustn't go in the new one
        files: Dict[str, core.ModFiles] = {}
        budget = core.MAX_CONFLICT_FILES  # game file paths kept for the whole library, not per mod
        for wid, folder in sorted(checked["folders"].items()):
            if workshop_only and wid.startswith(core.LOCAL_ID_PREFIX):
                continue
            if self.checked is not checked:
                raise ApiError(409, "stale", "Press Check mods again.")  # a newer check started
            key = str(folder)
            info = cache.get(key)
            if info is None:
                info = core.mod_files(folder, max_game_files=max(budget, 0))
                if self.checked is checked:
                    cache[key] = info
            budget -= len(info.game_files)
            files[wid] = info
        if self.checked is not checked:
            raise ApiError(409, "stale", "Press Check mods again.")
        return files

    @staticmethod
    def _steam_times(checked: Dict[str, Any]) -> Dict[str, int]:
        """When Steam installed each mod's current version, from Steam's own records (no internet)."""
        times: Dict[str, int] = {}
        for d in checked["dirs"]:
            try:
                times.update(core.read_workshop_acf(core.library_of(d)))
            except IndexError:
                pass
        return times

    def playset(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Which listed mods are on in the launcher's active playset (only reads; see core.read_playsets)."""
        checked = self.checked
        if checked is None or body.get("checkId") != checked["id"]:
            raise ApiError(409, "stale", "Press Check mods again.")
        info = core.read_playsets(checked["modDir"].parent)
        by_file = {name.lower(): mid for mid, name in checked["files"].items()}
        def match(entries: List[Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
            found: Dict[str, Any] = {}
            missing: List[Dict[str, Any]] = []
            for entry in entries:
                mid = by_file.get(entry.file.lower())
                if mid is None:
                    missing.append({"name": entry.name, "file": entry.file, "enabled": entry.enabled})
                else:
                    found[mid] = {"enabled": entry.enabled, "order": entry.load_order}
            return found, missing

        mods, not_listed = match(info.entries)
        listings = []
        for listing in info.listings:
            listed, unlisted = match(listing.entries)
            listings.append({"id": listing.id, "name": listing.name, "active": listing.active,
                             "mods": listed, "notListed": unlisted})
        if info.error:
            log(f"playset: {info.error}" + (f" ({info.found})" if info.found else ""))
        return {
            "checkId": checked["id"],
            "found": info.database is not None,
            "playset": info.active,
            "playsetId": info.active_id,
            "database": info.database.name if info.database else None,
            "playsets": info.playsets,
            "listings": listings,
            "mods": mods,
            "notListed": not_listed,
            "error": info.error,
            "detail": info.found,
        }

    def launcher_health(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Read-only checks of the Paradox launcher setup, and a text to copy when reporting a problem."""
        mod_dir = self._history_mod_dir(body)
        items = core.check_launcher_setup(mod_dir.parent)
        import platform
        lines = [f"HOI4 Mod Manager {APP_VERSION}",
                 f"{platform.system()} {platform.release()}, Python {platform.python_version()}",
                 "Launcher setup check (no mod or playset names are included, and paths are masked):"]
        lines += [f"- [{i.status.upper()}] {i.label}: {i.detail}" for i in items]
        update = next((i for i in items if i.key == "update" and i.status == "warn"), None)
        log("launcher setup checked: " + ", ".join(f"{i.key}={i.status}" for i in items))
        return {"items": [{"key": i.key, "label": i.label, "status": i.status, "detail": i.detail} for i in items],
                "text": "\n".join(lines), "updateProblem": update.detail if update else None}

    def playset_set(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Turn one mod on or off in one of the launcher's playsets (with a backup, and undo in History)."""
        mid, enabled, expected = body.get("id"), body.get("enabled"), body.get("expected")
        playset_id, database = body.get("playsetId"), body.get("database")
        if not (isinstance(mid, str) and isinstance(enabled, bool) and isinstance(expected, bool)
                and isinstance(playset_id, str) and isinstance(database, str)):
            raise ApiError(400, "request", "Bad request")
        with self.work_lock:
            checked = self.checked
            if checked is None or body.get("checkId") != checked["id"]:
                raise ApiError(409, "stale", "Press Check mods again.")
            file = checked["files"].get(mid)
            if file is None:
                raise ApiError(404, "unknown", "That mod isn't in the list any more. Press Check mods again.")
            mod_dir = checked["modDir"]  # (the core code refuses while the launcher is open)
            try:
                record = core.set_playset_mods(mod_dir.parent, mod_dir, {file: (expected, enabled)}, playset_id, database)
            except core.PlaysetError as exc:
                raise ApiError(409, exc.code, str(exc))
        log(f"playset {record.playset!r}: {file} turned {'on' if enabled else 'off'}"
            + (f" (warning: {record.warning})" if record.warning else ""))
        return {"record": record.id, "playset": record.playset, "warning": record.warning,
                "changes": [{"file": c.file, "name": c.name, "after": c.after} for c in record.changes]}

    def playset_undo(self, body: Dict[str, Any]) -> Dict[str, Any]:
        mod_dir = self._history_mod_dir(body)
        record_id = body.get("id")
        if not isinstance(record_id, str):
            raise ApiError(400, "request", "Bad request")
        with self.work_lock:
            try:
                record = core.undo_playset_change(mod_dir.parent, mod_dir, record_id)
            except core.PlaysetError as exc:
                raise ApiError(409 if exc.code != "unknown" else 404, exc.code, str(exc))
        return {"record": record.id, "warning": record.warning, "skipped": record.skipped,
                "changes": [{"file": c.file, "name": c.name, "after": c.after} for c in record.changes]}

    def thumbnail(self, wid: str) -> Optional[Tuple[bytes, str]]:
        """A mod's picture as (bytes, type), only for mods from the latest check."""
        folder = self.picture_folders.get(wid)
        path = core.find_thumbnail(folder) if folder is not None else None
        if path is None:
            return None
        try:
            with open(path, "rb") as fh:
                data = fh.read(core.THUMBNAIL_MAX_BYTES + 1)
        except OSError:
            return None
        kind = core.image_type(data)
        if kind is None or len(data) > core.THUMBNAIL_MAX_BYTES:
            return None
        return data, kind

    # -- optional online checks -------------------------------------------------------

    def updates(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Ask Steam's public Workshop service which mods have a newer version (opt-in)."""
        if not self._settings().get("checkModUpdates"):
            raise ApiError(409, "off", "Checking for mod updates is switched off.")
        with self.updates_lock:
            checked = self.checked
            if checked is None or body.get("checkId") != checked["id"]:
                raise ApiError(409, "stale", "Press Check mods again.")
            cached = self.updates_cache
            if cached is not None and cached["checkId"] == checked["id"]:
                return cached
            # Only Workshop mods: your own mods aren't on Steam (and their folders needn't be read here).
            folders: Dict[str, Path] = {w: f for w, f in checked["folders"].items()
                                        if not w.startswith(core.LOCAL_ID_PREFIX)}
            steam_times = self._steam_times(checked)
            ids = set(folders)
            if self.remote_cache is not None and self.remote_cache[0] == ids:
                remote = self.remote_cache[1]
            else:
                try:
                    remote = core.fetch_workshop_details(sorted(ids))  # sends only the workshop ids
                except core.OnlineError as exc:
                    raise ApiError(502, "online", f"Couldn't check the Steam Workshop: {exc}. Try again later.")
                if self.checked is checked:  # a Check started meanwhile wants a fresh answer
                    self.remote_cache = (ids, remote)
            missing = [wid for wid in folders if wid not in steam_times]
            files: Dict[str, core.ModFiles] = {}
            if missing:
                with self.details_lock:
                    files = self._mod_files(checked, workshop_only=True)
            mods: Dict[str, Any] = {}
            for wid in folders:
                file_time = files[wid].newest if wid in files else None
                state, local, source = core.update_state(remote.get(wid), steam_times.get(wid), file_time)
                published = remote.get(wid, {}).get("time_updated")
                mods[wid] = {"state": state, "source": source, "remote": local_iso(published), "local": local_iso(local)}
            log(f"workshop update check: {sum(1 for m in mods.values() if m['state'] == 'update')} update(s), "
                f"{sum(1 for m in mods.values() if m['state'] == 'maybe')} possible")
            result = {"checkId": checked["id"], "mods": mods}
            if self.checked is checked and self._settings().get("checkModUpdates"):
                self.updates_cache = result
            return result

    def app_update(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Is a newer release of this app out? (opt-in; asks GitHub once per run)"""
        if not self._settings().get("checkAppUpdates"):
            return {"update": None, "current": APP_VERSION}
        with self.release_lock:  # asks GitHub at most once per run
            if self.latest_release is None:
                try:
                    self.latest_release = core.fetch_latest_release()
                except core.OnlineError as exc:
                    log(f"app update check failed: {exc}")
                    return {"update": None, "current": APP_VERSION, "error": str(exc)}
            latest = self.latest_release
        newer = core.is_newer_version(latest["version"], APP_VERSION)
        return {"update": latest if newer else None, "current": APP_VERSION}

    def open_url(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """Open a Workshop page or this project's release page in the normal browser. Nothing else."""
        kind = body.get("kind")
        if kind == "workshop" and isinstance(body.get("id"), str) and core._DIGITS.fullmatch(body["id"]):
            url = core.WORKSHOP_PAGE + body["id"]
        elif kind == "release":
            url = self.latest_release["url"] if self.latest_release else core.RELEASES_PAGE
        else:
            raise ApiError(400, "url", "Bad request")
        webbrowser.open(url)
        return {"ok": True}

    # -- history and undo -------------------------------------------------------------

    def _history_mod_dir(self, body: Dict[str, Any]) -> Path:
        mod_dir = full_path(body.get("modDir"))
        if mod_dir is None:
            raise ApiError(400, "moddir", "Enter the full path of your HOI4 mod folder first.")
        return mod_dir

    def history(self, body: Dict[str, Any]) -> Dict[str, Any]:
        mod_dir = self._history_mod_dir(body)
        runs = core.list_history(mod_dir)[:MAX_HISTORY]
        launcher = []
        pattern = re.compile(r"launcher-settings\.(\d{8})-(\d{6})(?:-(\d+))?\.json\.bak")

        def newest_first(path: Path) -> Tuple[str, int]:
            m = pattern.fullmatch(path.name)
            return (m.group(1) + m.group(2), int(m.group(3) or 1)) if m else ("", 0)

        for path in sorted(self._backup_dir().glob("launcher-settings.*.json.bak"), key=newest_first,
                           reverse=True)[:MAX_HISTORY]:
            m = pattern.fullmatch(path.name)
            if m and not path.is_symlink():
                d, t = m.group(1), m.group(2)
                launcher.append({"time": f"{d[:4]}-{d[4:6]}-{d[6:]}T{t[:2]}:{t[2:4]}:{t[4:]}", "backup": str(path)})
        return {
            "runs": [{"id": r.id, "time": r.time, "restoreOf": r.restore_of, "legacy": r.legacy,
                      "changes": [{"file": c.file, "name": c.name, "action": c.action} for c in r.changes]}
                     for r in runs],
            "launcher": launcher,
            "playsets": [{"id": r.id, "time": r.time, "playset": r.playset, "database": r.database, "undoOf": r.undo_of,
                          "changes": [{"file": c.file, "name": c.name, "after": c.after} for c in r.changes]}
                         for r in core.list_playset_history(mod_dir)[:MAX_HISTORY]],
            "backupDir": str(mod_dir / core.BACKUP_DIR_NAME),
        }

    def restore(self, body: Dict[str, Any]) -> Dict[str, Any]:
        mod_dir = self._history_mod_dir(body)
        run_id = body.get("runId")
        files = body.get("files")
        if files is not None and not (isinstance(files, list) and all(isinstance(f, str) for f in files)):
            raise ApiError(400, "files", "Bad request")
        if not isinstance(run_id, str):
            raise ApiError(400, "history", "Bad request")
        with self.work_lock:
            out = io.StringIO()
            try:
                failures, restored, folder = core.restore(mod_dir, run_id, files, out=out)
            except ValueError:
                raise ApiError(404, "history", "That history entry no longer exists. Open History again.")
            self.checked = None  # any earlier check is out of date now
        log(f"restored {len(restored)} file(s) from {run_id} ({failures} failed)")
        return {"failures": failures, "restored": restored, "log": out.getvalue(),
                "backupDir": str(folder) if folder else None}

    def open_folder(self, body: Dict[str, Any]) -> Dict[str, Any]:
        folder = full_path(body.get("path"))
        if folder is None or not folder.is_dir():
            raise ApiError(400, "nofolder", "That folder does not exist yet.")
        open_in_file_manager(folder)
        return {"ok": True}


# --------------------------------------------------------------------------
# Desktop helpers
# --------------------------------------------------------------------------

def run_folder_picker(title: str, initial: str, result_file: str) -> int:
    """Runs in its own process: show the system folder picker, write the choice to a file."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        root.lift()
        root.focus_force()
    except tk.TclError:
        pass
    chosen = filedialog.askdirectory(parent=root, title=title, initialdir=initial or None, mustexist=True)
    Path(result_file).write_text(chosen or "", encoding="utf-8")
    root.destroy()
    return 0


def picker_command(title: str, initial: str, result_file: str) -> List[str]:
    if FROZEN:  # the .exe runs itself in picker mode
        return [sys.executable, "--pick-folder", title, initial, result_file]
    # -I: isolated mode, so nothing in the current folder can be imported by mistake
    return [sys.executable, "-I", str(APP_FILE), "--pick-folder", title, initial, result_file]


def pick_folder(title: str, initial: str, session: Optional[Session] = None) -> Optional[str]:
    """Show the system folder picker in a separate process and return the chosen path."""
    fd, result_file = tempfile.mkstemp(prefix=PROFILE_PREFIX + "pick-", suffix=".txt")
    os.close(fd)
    try:
        try:
            proc = subprocess.Popen(picker_command(title, initial, result_file),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise ApiError(500, "picker", f"The folder picker could not be opened ({exc}). Type the path instead.")
        if session is not None:
            session.pickers.add(proc)
        try:
            code = proc.wait()
        finally:
            if session is not None:
                session.pickers.discard(proc)
        if code != 0:
            raise ApiError(500, "picker", "The folder picker could not be opened. Type the path instead.")
        chosen = Path(result_file).read_text(encoding="utf-8").strip()
        return str(Path(chosen)) if chosen else None
    finally:
        try:
            os.unlink(result_file)
        except OSError:
            pass


def open_in_file_manager(folder: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(folder))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
    except Exception as exc:
        raise ApiError(500, "open", f"Could not open the folder: {exc}")


def find_app_browser() -> Optional[str]:
    """A Chromium-based browser that supports --app windows (Edge first, then Chrome)."""
    candidates: List[Optional[str]] = []
    if sys.platform.startswith("win"):
        for var in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    elif sys.platform == "darwin":
        candidates += ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                       "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for name in ("msedge", "microsoft-edge", "microsoft-edge-stable", "google-chrome",
                 "google-chrome-stable", "chromium", "chromium-browser"):
        candidates.append(shutil.which(name))
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def open_window(url: str) -> Tuple[Optional[subprocess.Popen], Optional[str]]:
    """Open the app window. Returns (browser process, temporary profile folder) when app mode is used."""
    exe = find_app_browser()
    if exe:
        profile = tempfile.mkdtemp(prefix=PROFILE_PREFIX)
        try:
            proc = subprocess.Popen(
                [exe, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1180,860",
                 "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                 "--disable-sync", "--hide-crash-restore-bubble"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return proc, profile
        except OSError:
            remove_profile(profile)
    webbrowser.open(url)
    return None, None


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop a process and its children (a packaged .exe runs as a launcher plus a child)."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            proc.terminate()
    except OSError:
        pass


def remove_profile(profile: str, attempts: int = 5) -> None:
    for _ in range(attempts):
        shutil.rmtree(profile, ignore_errors=True)
        if not os.path.exists(profile):
            return
        time.sleep(1)  # Windows: the browser may still hold some files


def clean_old_profiles(max_age: float = 24 * 3600) -> None:
    """Remove temporary browser profiles left behind by earlier runs."""
    now = time.time()
    for prefix in (PROFILE_PREFIX, OLD_PROFILE_PREFIX):
        for path in glob.glob(os.path.join(tempfile.gettempdir(), prefix + "*")):
            try:
                if now - os.path.getmtime(path) > max_age:
                    if os.path.isdir(path):
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        os.unlink(path)
            except OSError:
                pass


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

_SCRIPT_RE = re.compile(rb"<script>(.*?)</script>", re.DOTALL)
_GONE_PAGE = (b"<!doctype html><meta charset=utf-8><title>HOI4 Mod Manager</title>"
              b"<body style='font:16px system-ui;padding:40px;background:#0b1020;color:#eef'>"
              b"<h1>This window has expired</h1><p>Close it and start the HOI4 Mod Manager again.</p>")


_INCLUDE_RE = re.compile(rb"^[ \t]*(?://|/\*) @include ([A-Za-z0-9_./-]+?)(?: \*/)?[ \t]*$\n?", re.M)
_INCLUDE_ANY = re.compile(rb"^[ \t]*(?://|/\*)[ \t]*@include", re.M)


def _lf(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def assemble_page(index_file: Path) -> bytes:
    """The page as served: ``index.html`` with every ``@include <file>`` line replaced by that file.

    The page is kept in small files (ui/css/*.css, ui/js/*.js) that are joined here, so it is still
    served as one page with one inline script (which the Content-Security-Policy hash needs).
    Included files must be inside the ui folder.
    """
    base = index_file.parent.resolve()

    def include(match) -> bytes:
        relative = match.group(1).decode("ascii")
        target = (base / relative).resolve()
        if base not in target.parents or not target.is_file():
            raise OSError(f"ui file missing or outside the ui folder: {relative}")
        data = _lf(target.read_bytes())
        return data if data.endswith(b"\n") else data + b"\n"

    page = _INCLUDE_RE.sub(include, _lf(index_file.read_bytes()))  # (line endings first, so a CRLF copy still works)
    if _INCLUDE_ANY.search(page):
        raise OSError("an @include line in ui/index.html wasn't understood (no spaces, one file name per line)")
    return page


def page_and_csp() -> Tuple[bytes, str]:
    # Browsers turn CRLF/CR into LF before hashing an inline script, so do the
    # same; otherwise a Windows checkout (CRLF) would have its script blocked.
    page = assemble_page(UI_FILE).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(m.group(1)).digest()).decode() + "'"
                      for m in _SCRIPT_RE.finditer(page))
    csp = (f"default-src 'none'; script-src {hashes}; style-src 'unsafe-inline'; img-src 'self' data:; "
           "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return page, csp


def make_handler(session: Session):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HOI4ModManager"
        sys_version = ""
        timeout = 30  # seconds to receive a request; stops half-open connections piling up

        def log_message(self, *_args) -> None:  # keep the console quiet
            pass

        def handle_one_request(self) -> None:
            try:
                super().handle_one_request()
            except (ConnectionError, TimeoutError, OSError):
                self.close_connection = True

        def _host_ok(self) -> bool:
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _cookie_ok(self) -> bool:
            jar = SimpleCookie()
            try:
                jar.load(self.headers.get("Cookie", ""))
            except Exception:
                return False
            morsel = jar.get(session.cookie_name)
            return morsel is not None and same_secret(morsel.value, session.cookie_value)

        def _send(self, status: int, body: bytes, content_type: str,
                  extra: Optional[Dict[str, str]] = None) -> None:
            headers = {"Content-Type": content_type, "Content-Length": str(len(body)),
                       "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                       "Referrer-Policy": "no-referrer"}
            headers.update(extra or {})  # e.g. thumbnails may be cached
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Dict[str, Any]) -> None:
            self._send(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

        def _send_thumbnail(self, url) -> None:
            if not self._cookie_ok():
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            query = parse_qs(url.query)
            # "v" is the picture's file time: it only makes the address change when the picture does,
            # so the window can keep pictures cached across checks.
            wid, version = query.get("id", [""])[0], query.get("v", [""])[0]
            plain = wid.isdigit() or (wid.startswith(core.LOCAL_ID_PREFIX) and len(wid) < 300)
            found = session.thumbnail(wid) if plain and version.isdigit() else None
            if found is None:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
                return
            data, kind = found
            self._send(200, data, kind, {"Cache-Control": "private, max-age=3600",
                                         "Content-Security-Policy": "default-src 'none'; sandbox"})

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if self._host_ok() and url.path == "/thumb":
                self._send_thumbnail(url)
                return
            if not self._host_ok() or url.path != "/":
                self._send(404 if self._host_ok() else 403, b"Not found", "text/plain; charset=utf-8")
                return
            code = parse_qs(url.query).get("t", [""])[0]
            if code:
                with session.state_lock:
                    fresh = not session.code_used and same_secret(code, session.launch_code)
                    if fresh:
                        session.code_used = True
                        log("window opened the start-up link")
                if fresh or self._cookie_ok():
                    # Swap the one-time link for a private cookie and drop the code from the address.
                    cookie = (f"{session.cookie_name}={session.cookie_value}; HttpOnly; SameSite=Strict; "
                              "Path=/")
                    self._send(303, b"", "text/plain; charset=utf-8", {"Location": "/", "Set-Cookie": cookie})
                else:
                    self._send(403, _GONE_PAGE, "text/html; charset=utf-8")
                return
            if not self._cookie_ok():
                self._send(403, _GONE_PAGE, "text/html; charset=utf-8")
                return
            try:
                page, csp = page_and_csp()
            except OSError:
                self._send(500, b"The ui folder (ui/index.html and its css and js files) is missing. Keep it next to "
                                b"hoi4_ugc_app.pyw.", "text/plain; charset=utf-8")
                return
            self._send(200, page, "text/html; charset=utf-8", {"Content-Security-Policy": csp})

        def _read_json(self) -> Dict[str, Any]:
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise ApiError(415, "type", "JSON expected")
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                raise ApiError(411, "length", "Content-Length required")
            if length < 0 or length > MAX_BODY:
                raise ApiError(413, "length", "Request too large")
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                raise ApiError(400, "json", "Bad request")
            if not isinstance(body, dict):
                raise ApiError(400, "json", "Bad request")
            return body

        def _hold_presence(self) -> None:
            """Keep this request open while the window is open; notice when it closes."""
            session.window_opened()
            reason = "renewal"
            try:
                deadline = time.monotonic() + PRESENCE_ROUND
                while not session.stopping.is_set() and time.monotonic() < deadline:
                    readable, _, errored = select.select([self.connection], [], [self.connection], 0.5)
                    if readable or errored:
                        try:
                            if not self.connection.recv(1, socket.MSG_PEEK):
                                reason = "window closed the connection"
                                return
                        except OSError as exc:
                            reason = f"connection lost ({type(exc).__name__})"
                            return
                if session.stopping.is_set():
                    reason = "app stopping"
                self._json(200, {"bye": session.stopping.is_set()})
            except OSError as exc:
                reason = f"could not answer ({type(exc).__name__})"
            finally:
                session.window_closed(reason)

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if not self._host_ok() or not self._cookie_ok() or self.headers.get(CUSTOM_HEADER) != "1":
                self._json(403, {"error": "forbidden", "message": "Forbidden"})
                return
            try:
                body = self._read_json()
            except ApiError as exc:
                self._json(exc.status, {"error": exc.code, "message": exc.message})
                return
            if url.path == "/api/presence":
                self._hold_presence()
                return
            routes = {
                "/api/state": lambda b: session.state(),
                "/api/check": session.check,
                "/api/apply": session.apply,
                "/api/browse": session.browse,
                "/api/open-folder": session.open_folder,
                "/api/settings": session.settings,
                "/api/history": session.history,
                "/api/launcher-health": session.launcher_health,
                "/api/details": session.details,
                "/api/playset": session.playset,
                "/api/playset/set": session.playset_set,
                "/api/playset/undo": session.playset_undo,
                "/api/updates": session.updates,
                "/api/app-update": session.app_update,
                "/api/open-url": session.open_url,
                "/api/restore": session.restore,
            }
            handler = routes.get(url.path)
            if handler is None:
                self._json(404, {"error": "notfound", "message": "Not found"})
                return
            try:
                self._json(200, handler(body))
            except ApiError as exc:
                self._json(exc.status, {"error": exc.code, "message": exc.message})
            except OSError as exc:
                self._json(500, {"error": "os", "message": core.describe_os_error(exc)})
            except Exception as exc:  # never crash the server; tell the window
                self._json(500, {"error": "internal",
                                 "message": f"Unexpected error: {type(exc).__name__}: {exc}"})

    return Handler


class _Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        pass  # never print tracebacks (there is no console, and they could end up in logs)


def start_server(session: Session, port: int = 0) -> ThreadingHTTPServer:
    server = _Server(("127.0.0.1", port), make_handler(session))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Open the HOI4 Mod Manager window.")
    parser.add_argument("--workshop-dir", type=Path, action="append", help="Workshop folder (repeatable).")
    parser.add_argument("--mod-dir", type=Path, help="HOI4 mod folder.")
    parser.add_argument("--port", type=int, default=0, help="Port to listen on (default: any free port).")
    parser.add_argument("--no-window", action="store_true",
                        help="Don't open a window; print the address instead (for testing).")
    parser.add_argument("--url-file", type=Path, help="Also write the start-up address to this file.")
    parser.add_argument("--no-remember", action="store_true",
                        help="Don't remember the chosen folders between runs.")
    parser.add_argument("--log-file", type=Path,
                        help="Write a diagnostic log (start, window open/close, stop) to this file.")
    parser.add_argument("--pick-folder", nargs=3, metavar=("TITLE", "INITIAL", "RESULT_FILE"),
                        help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.pick_folder:
        return run_folder_picker(*args.pick_folder)

    global _log_path
    if args.log_file:
        _log_path = args.log_file
        log(f"starting (frozen={FROZEN}, python={sys.version.split()[0]}, platform={sys.platform})")
    clean_old_profiles()
    session = Session([core.absolute(d) for d in args.workshop_dir] if args.workshop_dir else None,
                      core.absolute(args.mod_dir) if args.mod_dir else None,
                      # Folders given on the command line are a one-off: don't remember anything.
                      settings_file=None if (args.no_remember or args.workshop_dir or args.mod_dir)
                      else default_settings_path())
    server = start_server(session, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/?t={session.launch_code}"
    if args.url_file:
        tmp = args.url_file.with_name(args.url_file.name + ".tmp")
        tmp.write_text(url, encoding="utf-8")
        os.replace(str(tmp), str(args.url_file))  # readers never see a half-written address
    proc: Optional[subprocess.Popen] = None
    profile: Optional[str] = None
    if args.no_window:
        if sys.stdout is not None:
            print(url, flush=True)
    else:
        proc, profile = open_window(url)
        log(f"opened window: {'app mode, browser pid ' + str(proc.pid) if proc else 'default browser'}")
    launched = time.monotonic()
    fell_back = proc is None
    try:
        while not session.should_quit():
            if not fell_back and not session.code_used and (
                    proc.poll() is not None or time.monotonic() - launched > LAUNCH_TIMEOUT):
                log("app window did not load the page; falling back to the default browser")
                webbrowser.open(url)  # the app window didn't appear; use the normal browser
                fell_back = True
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        log("stopping")
        session.stopping.set()
        session.close_pickers()
        server.shutdown()
        if proc is not None and proc.poll() is None:
            log("waiting for the browser to finish closing")
            try:
                proc.wait(timeout=15)  # the window is closing; let the browser finish
            except subprocess.TimeoutExpired:
                log("browser still running; leaving its profile for a later clean-up")
        if profile and (proc is None or proc.poll() is not None):
            remove_profile(profile)
            log(f"browser profile removed: {not os.path.exists(profile)}")
        log("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
