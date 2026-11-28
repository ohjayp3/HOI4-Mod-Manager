#!/usr/bin/env python3
"""HOI4 Workshop Checker - the app window.

Double-click this file. It opens the checker in its own app-style window
(Microsoft Edge or Google Chrome in "app" mode, or your normal browser if
neither is found). Behind the window runs a tiny web server that:

* listens only on this computer (127.0.0.1), never on the network,
* refuses every request that does not carry this run's secret token,
* uses the same code as ``hoi4_ugc.py``, so backups and the safe-removal
  rules are exactly the same,
* closes itself shortly after the window is closed.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import hoi4_ugc as core  # noqa: E402

UI_FILE = HERE / "ui" / "index.html"
HEARTBEAT_TIMEOUT = 20   # seconds without a heartbeat (window closed) before quitting
STARTUP_TIMEOUT = 120    # seconds to wait for the window to load at all
QUIT_GRACE = 4           # after the page says goodbye, wait this long for a reload

DETAILS = {
    "missing": "No ugc file yet. It will be created.",
    "outdated": "The ugc file differs from the workshop mod. It will be updated.",
    "broken": "The workshop folder has no descriptor.mod or zip. Steam may still be downloading it.",
    "ok": "Up to date.",
}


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


def mod_json(r: core.ModStatus) -> Dict[str, Any]:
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
    }


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Session:
    """Everything one window needs. Checks and changes run one at a time."""

    def __init__(self, workshop_dirs: Optional[List[Path]] = None, mod_dir: Optional[Path] = None):
        self.token = secrets.token_urlsafe(32)
        self.work_lock = threading.Lock()
        self.check_id = 0
        self.checked: Optional[Dict[str, Any]] = None
        self.last_seen = time.monotonic()
        self.page_loaded = False
        self.goodbye_at: Optional[float] = None
        self.started = time.monotonic()

        if workshop_dirs is None:
            found = core.discover(core.default_steam_roots())
            self.auto_dirs = found.workshop_dirs
            self.emptied = found.emptied_workshop_dirs
            self.unreachable = found.unreachable_libraries
        else:
            self.auto_dirs, self.emptied, self.unreachable = list(workshop_dirs), [], []
        self.default_mod_dir = mod_dir if mod_dir is not None else core.default_mod_dir()

    # -- heartbeat ----------------------------------------------------------

    def seen(self) -> None:
        self.page_loaded = True
        self.last_seen = time.monotonic()
        self.goodbye_at = None

    def should_quit(self) -> bool:
        now = time.monotonic()
        if self.work_lock.locked():
            return False  # never quit in the middle of writing files
        if not self.page_loaded:
            return now - self.started > STARTUP_TIMEOUT
        if self.goodbye_at is not None and now - self.goodbye_at > QUIT_GRACE:
            return True
        return now - self.last_seen > HEARTBEAT_TIMEOUT

    # -- API ------------------------------------------------------------------

    def state(self) -> Dict[str, Any]:
        return {
            "workshopDirs": [str(d) for d in self.auto_dirs],
            "modDir": str(self.default_mod_dir),
            "modDirExists": self.default_mod_dir.is_dir(),
            "unreachable": [str(d) for d in self.unreachable],
            "platform": sys.platform,
        }

    def _folders(self, body: Dict[str, Any]):
        raw_dirs = body.get("workshopDirs")
        if not isinstance(raw_dirs, list) or not raw_dirs:
            raise ApiError(400, "workshop", "Choose your workshop folder first. "
                           "It ends in steamapps\\workshop\\content\\394360.")
        dirs = [full_path(d) for d in raw_dirs]
        if any(d is None for d in dirs):
            raise ApiError(400, "workshop", "Enter the full path of the workshop folder, or use Browse.")
        missing = [str(d) for d in dirs if d is not None and not d.is_dir()]
        if missing:
            raise ApiError(400, "workshop", "This workshop folder was not found: " + "; ".join(missing))
        mod_dir = full_path(body.get("modDir"))
        if mod_dir is None:
            raise ApiError(400, "moddir", "Enter the full path of your HOI4 mod folder, or use Browse. "
                           "It is usually Documents\\Paradox Interactive\\Hearts of Iron IV\\mod.")
        if mod_dir.exists() and not mod_dir.is_dir():
            raise ApiError(400, "moddir", f"This is a file, not a folder: {mod_dir}")
        return [d for d in dirs if d is not None], mod_dir

    def _result(self, results: List[core.ModStatus], mod_dir: Path, dirs: List[Path],
                emptied: List[Path]) -> Dict[str, Any]:
        self.check_id += 1
        self.checked = {
            "id": self.check_id,
            "dirs": dirs,
            "modDir": mod_dir,
            "emptied": emptied,
            "agreed": {str(r.ugc_path): (r.status, r.expected) for r in results},
            "orphans": [r.name for r in results if r.status == "orphan"],
        }
        counts: Dict[str, int] = {}
        for r in results:
            counts[r.status] = counts.get(r.status, 0) + 1
        return {
            "checkId": self.check_id,
            "mods": [mod_json(r) for r in results],
            "counts": counts,
            "modDir": str(mod_dir),
            "modDirExists": mod_dir.is_dir(),
            "backupDir": str(mod_dir / core.BACKUP_DIR_NAME),
        }

    def check(self, body: Dict[str, Any]) -> Dict[str, Any]:
        dirs, mod_dir = self._folders(body)
        auto = [str(d) for d in self.auto_dirs]
        emptied = self.emptied if [str(d) for d in dirs] == auto else []
        with self.work_lock:
            results = core.scan(dirs, mod_dir, emptied)
            return self._result(results, mod_dir, dirs, emptied)

    def apply(self, body: Dict[str, Any]) -> Dict[str, Any]:
        checked = self.checked
        if checked is None or body.get("checkId") != checked["id"]:
            raise ApiError(409, "stale", "Something changed since that check. Press Check mods again.")
        dirs, mod_dir = self._folders(body)
        if dirs != checked["dirs"] or mod_dir != checked["modDir"]:
            raise ApiError(409, "stale", "The folders changed since the check. Press Check mods again.")
        prune = bool(body.get("prune"))
        if not mod_dir.is_dir() and not body.get("createModDir"):
            raise ApiError(409, "needModDir", f"Your HOI4 mod folder does not exist yet: {mod_dir}")
        with self.work_lock:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                failures, skipped = core.apply_if_unchanged(
                    checked["agreed"], dirs, mod_dir, checked["emptied"], prune=prune)
                results = core.scan(dirs, mod_dir, checked["emptied"])
            result = self._result(results, mod_dir, dirs, checked["emptied"])
        result.update({
            "failures": failures,
            "skipped": [r.name for r in skipped],
            "log": out.getvalue(),
        })
        return result

    def browse(self, body: Dict[str, Any]) -> Dict[str, Any]:
        title = ("Choose steamapps/workshop/content/394360" if body.get("kind") == "workshop"
                 else "Choose the Hearts of Iron IV 'mod' folder")
        start = full_path(body.get("current"))
        initial = str(start) if start is not None and start.is_dir() else ""
        return {"path": pick_folder(title, initial)}

    def open_folder(self, body: Dict[str, Any]) -> Dict[str, Any]:
        folder = full_path(body.get("path"))
        if folder is None or not folder.is_dir():
            raise ApiError(400, "nofolder", "That folder does not exist yet.")
        open_in_file_manager(folder)
        return {"ok": True}


# --------------------------------------------------------------------------
# Desktop helpers
# --------------------------------------------------------------------------

_PICKER = (
    "import sys, tkinter as tk\n"
    "from tkinter import filedialog\n"
    "r = tk.Tk(); r.withdraw()\n"
    "try:\n"
    "    r.attributes('-topmost', True)\n"
    "except Exception:\n"
    "    pass\n"
    "p = filedialog.askdirectory(title=sys.argv[1], initialdir=sys.argv[2] or None, mustexist=True)\n"
    "sys.stdout.write(p or '')\n"
)


def pick_folder(title: str, initial: str) -> Optional[str]:
    """Show the system folder picker in a separate process and return the chosen path."""
    try:
        done = subprocess.run([sys.executable, "-c", _PICKER, title, initial],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, timeout=3600)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ApiError(500, "picker", f"The folder picker could not be opened ({exc}). Type the path instead.")
    if done.returncode != 0:
        raise ApiError(500, "picker", "The folder picker could not be opened. Type the path instead.")
    chosen = done.stdout.decode("utf-8", "replace").strip()
    return str(Path(chosen)) if chosen else None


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


def open_window(url: str) -> Optional[str]:
    """Open the app window. Returns a temporary profile folder to delete later, if any."""
    exe = find_app_browser()
    if exe:
        profile = tempfile.mkdtemp(prefix="hoi4-workshop-checker-")
        try:
            subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={profile}",
                              "--window-size=1180,860", "--no-first-run",
                              "--no-default-browser-check", "--disable-extensions"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return profile
        except OSError:
            shutil.rmtree(profile, ignore_errors=True)
    webbrowser.open(url)
    return None


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

def make_handler(session: Session):
    class Handler(BaseHTTPRequestHandler):
        server_version = "HOI4WorkshopChecker"
        sys_version = ""

        def log_message(self, *_args) -> None:  # keep the console quiet
            pass

        def _host_ok(self) -> bool:
            port = self.server.server_address[1]
            return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if content_type.startswith("text/html"):
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                    "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                    "frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Dict[str, Any]) -> None:
            self._send(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            token = parse_qs(url.query).get("t", [""])[0]
            if not self._host_ok() or not secrets.compare_digest(token, session.token):
                self._send(403, b"Forbidden", "text/plain; charset=utf-8")
                return
            if url.path == "/":
                try:
                    page = UI_FILE.read_bytes()
                except OSError:
                    self._send(500, b"The ui/index.html file is missing. Keep the ui folder next to "
                                    b"hoi4_ugc_app.pyw.", "text/plain; charset=utf-8")
                    return
                session.seen()
                self._send(200, page, "text/html; charset=utf-8")
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")

        def do_POST(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            if not self._host_ok():
                self._json(403, {"error": "forbidden", "message": "Forbidden"})
                return
            # sendBeacon (used when the window closes) can't set headers, so
            # the goodbye call carries the token in the URL instead.
            token = self.headers.get("X-Token", "") or parse_qs(url.query).get("t", [""])[0]
            if not secrets.compare_digest(token, session.token):
                self._json(403, {"error": "forbidden", "message": "Forbidden"})
                return
            if url.path == "/api/goodbye":
                session.goodbye_at = time.monotonic()
                self._json(200, {"ok": True})
                return
            if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                self._json(415, {"error": "type", "message": "JSON expected"})
                return
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 1_000_000)
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("JSON object expected")
            except (ValueError, json.JSONDecodeError):
                self._json(400, {"error": "json", "message": "Bad request"})
                return
            session.seen()
            routes = {
                "/api/ping": lambda b: {"ok": True},
                "/api/state": lambda b: session.state(),
                "/api/check": session.check,
                "/api/apply": session.apply,
                "/api/browse": session.browse,
                "/api/open-folder": session.open_folder,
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


def start_server(session: Session, port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(session))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Open the HOI4 Workshop Checker window.")
    parser.add_argument("--workshop-dir", type=Path, action="append", help="Workshop folder (repeatable).")
    parser.add_argument("--mod-dir", type=Path, help="HOI4 mod folder.")
    parser.add_argument("--port", type=int, default=0, help="Port to listen on (default: any free port).")
    parser.add_argument("--no-window", action="store_true",
                        help="Don't open a window; print the address instead (for testing).")
    args = parser.parse_args(argv)

    session = Session([core.absolute(d) for d in args.workshop_dir] if args.workshop_dir else None,
                      core.absolute(args.mod_dir) if args.mod_dir else None)
    server = start_server(session, args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/?t={session.token}"
    profile = None
    if args.no_window:
        print(url, flush=True)
    else:
        profile = open_window(url)
    try:
        while not session.should_quit():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        if profile:
            time.sleep(1)  # let the browser let go of its files
            shutil.rmtree(profile, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
