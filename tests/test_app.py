"""Tests for the app window's local server (hoi4_ugc_app.pyw)."""

import base64
import hashlib
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))  # tests/fake_api.py

import hoi4_ugc as core  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("hoi4_ugc_app", str(ROOT / "hoi4_ugc_app.pyw"))
_spec = importlib.util.spec_from_loader("hoi4_ugc_app", _loader)
app = importlib.util.module_from_spec(_spec)
_loader.exec_module(app)


class ServerTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workshop = root / "steamapps" / "workshop" / "content" / "394360"
        self.mod_dir = root / "game" / "mod"
        self.workshop.mkdir(parents=True)
        self.mod_dir.mkdir(parents=True)
        self.session = app.Session([self.workshop], self.mod_dir)
        self.server = app.start_server(self.session)
        self.port = self.server.server_address[1]
        self.cookie = f"{self.session.cookie_name}={self.session.cookie_value}"

    def tearDown(self):
        self.session.stopping.set()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def add_mod(self, wid, descriptor):
        folder = self.workshop / wid
        folder.mkdir()
        (folder / "descriptor.mod").write_text(descriptor, encoding="utf-8")
        return folder

    def request(self, method, path, body=None, cookie=True, host=None, content_type="application/json",
                custom=True, raw_body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        data = raw_body
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        if data is not None:
            h["Content-Type"] = content_type
        if cookie:
            h["Cookie"] = self.cookie if cookie is True else cookie
        if custom:
            h[app.CUSTOM_HEADER] = "1"
        h.update(headers or {})
        conn.request(method, path, body=data, headers=h)
        res = conn.getresponse()
        raw = res.read()
        conn.close()
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = raw
        return res.status, payload, res

    def post(self, path, body=None, **kw):
        status, payload, _ = self.request("POST", path, body if body is not None else {}, **kw)
        return status, payload

    def folders(self, **extra):
        return {"workshopDirs": [str(self.workshop)], "modDir": str(self.mod_dir), **extra}

    def check(self):
        status, result = self.post("/api/check", self.folders())
        self.assertEqual(status, 200, result)
        return result


class SecurityTests(ServerTestCase):
    def test_launch_code_works_once_and_becomes_a_cookie(self):
        status, _, res = self.request("GET", f"/?t={self.session.launch_code}", cookie=False, custom=False)
        self.assertEqual(status, 303)
        self.assertEqual(res.getheader("Location"), "/")
        set_cookie = res.getheader("Set-Cookie")
        self.assertIn(self.session.cookie_value, set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        # Used up: someone who copied the start-up link gets nothing.
        status, page, _ = self.request("GET", f"/?t={self.session.launch_code}", cookie=False, custom=False)
        self.assertEqual(status, 403)
        self.assertIn(b"expired", page)
        # The window itself (with its cookie) can still reload.
        status, _, _ = self.request("GET", f"/?t={self.session.launch_code}", custom=False)
        self.assertEqual(status, 303)

    def test_page_needs_cookie_and_has_strict_csp(self):
        self.assertEqual(self.request("GET", "/", cookie=False, custom=False)[0], 403)
        self.assertEqual(self.request("GET", "/?t=wrong", cookie=False, custom=False)[0], 403)
        status, page, res = self.request("GET", "/", custom=False)
        self.assertEqual(status, 200)
        csp = res.getheader("Content-Security-Policy")
        script = re.search(rb"<script>(.*?)</script>", page, re.DOTALL).group(1)
        digest = base64.b64encode(hashlib.sha256(script).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest}'", csp)
        self.assertNotIn("unsafe-inline';", csp.split("script-src")[1].split(";")[0] + ";")
        self.assertEqual(res.getheader("Cache-Control"), "no-store")

    def test_the_page_is_joined_from_its_files(self):
        ui = Path(self.tmp.name) / "ui_join"
        (ui / "js").mkdir(parents=True)
        (ui / "js" / "a.js").write_text("const a = 1;\n", encoding="utf-8")
        (ui / "js" / "b.js").write_text("const b = 2;", encoding="utf-8")  # no final newline: one is added
        (ui / "index.html").write_text("<script>\n// @include js/a.js\n// @include js/b.js\n</script>\n", encoding="utf-8")
        self.assertEqual(app.assemble_page(ui / "index.html"), b"<script>\nconst a = 1;\nconst b = 2;\n</script>\n")
        for bad in ("js/missing.js", "../outside.js"):
            (ui / "index.html").write_text(f"<script>\n// @include {bad}\n</script>\n", encoding="utf-8")
            (Path(self.tmp.name) / "outside.js").write_text("evil();", encoding="utf-8")
            with self.assertRaises(OSError):
                app.assemble_page(ui / "index.html")

    def test_a_marker_that_is_not_understood_is_an_error_not_a_silent_gap(self):
        ui = Path(self.tmp.name) / "ui_bad"
        (ui / "js").mkdir(parents=True)
        (ui / "js" / "a.js").write_text("const a = 1;\n", encoding="utf-8")
        for marker in ("// @include js/a.js and more", "// @include js/a js", "//@include js/a.js"):
            (ui / "index.html").write_text(f"<script>\n{marker}\n</script>\n", encoding="utf-8")
            with self.assertRaises(OSError):
                app.assemble_page(ui / "index.html")
        (ui / "index.html").write_bytes(b"<script>\r\n// @include js/a.js\r\n</script>\r\n")  # CRLF markers work
        self.assertEqual(app.assemble_page(ui / "index.html"), b"<script>\nconst a = 1;\n</script>\n")

    def test_every_real_include_exists_and_none_is_left_over(self):
        page = app.assemble_page(app.UI_FILE)
        self.assertIsNone(re.search(rb"^[ \t]*(?://|/\*) @include", page, re.M))  # no marker line is left over
        files = {p.relative_to(app.UI_FILE.parent).as_posix() for p in app.UI_FILE.parent.rglob("*") if p.is_file()}
        included = [i.decode() for i in re.findall(rb"^[ \t]*(?://|/\*) @include ([\w./-]+?)(?: \*/)?\s*$", app.UI_FILE.read_bytes(), re.M)]
        self.assertEqual(sorted(included), sorted(files - {"index.html"}))  # every file once: none forgotten, none twice

    def test_script_hash_matches_browser_for_windows_line_endings(self):
        # A Windows checkout may give ui/index.html CRLF line endings; browsers hash the
        # script after turning CRLF into LF, so the served page and hash must use LF too.
        copy = Path(self.tmp.name) / "ui_crlf"
        for source in app.UI_FILE.parent.rglob("*"):
            if source.is_file():
                target = copy / source.relative_to(app.UI_FILE.parent)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        crlf = copy / "index.html"
        with mock.patch.object(app, "UI_FILE", crlf):
            status, page, res = self.request("GET", "/", custom=False)
        self.assertEqual(status, 200)
        self.assertNotIn(b"\r", page)
        self.assertIn(b"function check", page)  # the app's code really is in the page, not just left-over include lines
        self.assertIn(b"--bg:", page)  # and so are the styles
        script = re.search(rb"<script>(.*?)</script>", page, re.DOTALL).group(1)
        digest = base64.b64encode(hashlib.sha256(script).digest()).decode()
        self.assertIn(f"'sha256-{digest}'", res.getheader("Content-Security-Policy"))

    def test_api_needs_cookie_and_custom_header(self):
        self.assertEqual(self.post("/api/state", cookie=False)[0], 403)
        self.assertEqual(self.post("/api/state", cookie=f"{self.session.cookie_name}=wrong")[0], 403)
        self.assertEqual(self.post("/api/state", custom=False)[0], 403)
        self.assertEqual(self.post("/api/state")[0], 200)

    def test_launch_code_is_not_accepted_for_api_calls(self):
        status, _ = self.post(f"/api/state?t={self.session.launch_code}", cookie=False)
        self.assertEqual(status, 403)

    def test_foreign_host_header_is_rejected(self):
        self.assertEqual(self.post("/api/state", host="evil.example:80")[0], 403)
        self.assertEqual(self.request("GET", "/", host="evil.example", custom=False)[0], 403)

    def test_bad_requests(self):
        self.assertEqual(self.post("/api/check", self.folders(), content_type="text/plain")[0], 415)
        self.assertEqual(self.request("POST", "/api/state", raw_body=b"{}",
                                      headers={"Content-Length": "-1"})[0], 413)
        self.assertEqual(self.request("POST", "/api/state", raw_body=b"[1]")[0], 400)
        self.assertEqual(self.request("POST", "/api/state", raw_body=b"not json")[0], 400)

    def test_odd_cookie_values_do_not_crash(self):
        for value in (f"{self.session.cookie_name}=éé", "garbage;;==", "a" * 5000):
            with self.subTest(value=value[:20]):
                self.assertEqual(self.post("/api/state", cookie=value.encode("utf-8").decode("latin-1"))[0], 403)
        self.assertEqual(self.post("/api/state")[0], 200)

    def test_stalled_connection_does_not_block_others(self):
        stalled = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        stalled.sendall(b"POST /api/state HTTP/1.1\r\nHost: x\r\nContent-Length: 50\r\n")  # never finishes
        try:
            self.assertEqual(self.post("/api/state")[0], 200)
        finally:
            stalled.close()
        self.assertLessEqual(app.make_handler(self.session).timeout, 60)  # and it is dropped eventually

    def test_server_listens_only_on_this_computer(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")


class ApiTests(ServerTestCase):
    def test_state(self):
        status, s = self.post("/api/state")
        self.assertEqual(status, 200)
        self.assertEqual(s["workshopDirs"], [str(self.workshop)])
        self.assertEqual(s["modDir"], str(self.mod_dir))

    def test_check_reports_mods(self):
        self.add_mod("1", 'name="Alpha"\n')
        (self.mod_dir / "ugc_9.mod").write_text(f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n',
                                                encoding="utf-8")
        result = self.check()
        self.assertEqual(result["counts"], {"missing": 1, "orphan": 1})
        self.assertEqual({m["name"]: m["status"] for m in result["mods"]}, {"Alpha": "missing", "Gone": "orphan"})
        self.assertTrue(all(m["details"] for m in result["mods"]))

    def test_game_version_and_mod_compatibility(self):
        self.add_mod("1", 'name="New"\nsupported_version="1.14.*"\n')
        self.add_mod("2", 'name="Old"\nsupported_version="1.13.*"\n')
        self.add_mod("3", 'name="None"\n')
        self.assertIsNone(self.check()["game"])  # no game installed yet
        game = core.library_of(self.workshop) / "steamapps" / "common" / "Hearts of Iron IV"
        game.mkdir(parents=True)
        (game / "launcher-settings.json").write_text('{"rawVersion": "v1.14.8"}', encoding="utf-8")
        result = self.check()
        self.assertEqual(result["game"]["version"], "1.14.8")
        compat = {m["name"]: (m["supportedVersion"], m["compat"]) for m in result["mods"]}
        self.assertEqual(compat, {"New": ("1.14.*", "match"), "Old": ("1.13.*", "older"), "None": (None, "unknown")})

    def test_chosen_game_folder(self):
        self.add_mod("1", 'name="A"\nsupported_version="1.20.*"\n')
        gog = Path(self.tmp.name) / "GOG Games" / "Hearts of Iron IV"
        gog.mkdir(parents=True)
        (gog / "launcher-settings.json").write_text('{"rawVersion": "1.20.1.0", "distPlatform": "gog"}',
                                                    encoding="utf-8")
        status, result = self.post("/api/check", self.folders(gameDir=str(gog)))
        self.assertEqual(status, 200)
        self.assertEqual(result["game"], {"version": "1.20.1.0", "folder": str(gog)})
        self.assertEqual(result["mods"][0]["compat"], "match")
        status, payload = self.post("/api/check", self.folders(gameDir=str(self.mod_dir)))
        self.assertEqual((status, payload["error"]), (400, "game"))
        status, payload = self.post("/api/check", self.folders(gameDir="relative"))
        self.assertEqual((status, payload["error"]), (400, "game"))

    def test_folders_are_remembered(self):
        settings = Path(self.tmp.name) / "config" / "settings.json"
        self.session.settings_file = settings
        gog = Path(self.tmp.name) / "GOG" / "Hearts of Iron IV"
        gog.mkdir(parents=True)
        (gog / "launcher-settings.json").write_text('{"rawVersion": "1.20.1.0"}', encoding="utf-8")
        # Folders the user chose (not the ones found automatically).
        self.session.auto_dirs = [Path(self.tmp.name) / "found" / "394360"]
        self.session.default_mod_dir = Path(self.tmp.name) / "found" / "mod"
        self.post("/api/check", self.folders(gameDir=str(gog)))
        saved = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"workshopDirs": [str(self.workshop)], "modDir": str(self.mod_dir), "gameDir": str(gog)})
        self.session.explicit_folders = False  # as when started by double-clicking
        self.session.auto_dirs = []
        state = self.post("/api/state")[1]
        self.assertEqual((state["workshopDirs"], state["modDir"], state["gameDir"], state["remembered"]),
                         ([str(self.workshop)], str(self.mod_dir), str(gog), True))
        # A remembered folder that no longer exists is ignored.
        settings.write_text(json.dumps({"workshopDirs": [str(self.workshop / "gone")], "gameDir": "/nope"}))
        state = self.post("/api/state")[1]
        self.assertEqual((state["workshopDirs"], state["gameDir"], state["remembered"]), ([], "", False))

    def test_folders_found_automatically_are_not_saved(self):
        settings = Path(self.tmp.name) / "config" / "settings.json"
        self.session.settings_file = settings
        self.post("/api/check", self.folders())  # the same folders the checker found itself
        saved = json.loads(settings.read_text(encoding="utf-8"))
        self.assertEqual((saved["workshopDirs"], saved["modDir"]), ([], ""))  # looked for again next time
        self.session.explicit_folders = False
        state = self.post("/api/state")[1]
        self.assertEqual((state["workshopDirs"], state["modDir"], state["remembered"]),
                         ([str(self.workshop)], str(self.mod_dir), False))

    def steam_game(self, platform):
        game = core.library_of(self.workshop) / "steamapps" / "common" / "Hearts of Iron IV"
        game.mkdir(parents=True, exist_ok=True)
        (game / "launcher-settings.json").write_text(
            '{\n\t"gameId": "hoi4",\n\t"rawVersion": "1.20.1.0",\n\t"distPlatform": "%s"\n}\n' % platform,
            encoding="utf-8")
        return game

    def test_keep_gog_is_switched_on_when_user_set_it_and_survives_updates(self):
        self.session.settings_file = Path(self.tmp.name) / "config" / "settings.json"
        game = self.steam_game("gog")  # the user changed it by hand
        launcher = self.post("/api/state")[1]["launcher"]
        self.assertEqual((launcher["platform"], launcher["keepGog"], launcher["changed"]), ("gog", True, False))
        self.steam_game("steam")  # a game update put "steam" back
        launcher = self.post("/api/state")[1]["launcher"]
        self.assertEqual((launcher["platform"], launcher["changed"], launcher["was"]), ("gog", True, "steam"))
        self.assertIn('"distPlatform": "gog"', (game / "launcher-settings.json").read_text(encoding="utf-8"))
        self.assertIn('"steam"', Path(launcher["backup"]).read_text(encoding="utf-8"))
        self.assertEqual(Path(launcher["backup"]).parent, self.session.settings_file.parent / "backups")
        self.steam_game("steam")  # pressing Check mods also fixes it
        self.add_mod("1", 'name="A"\n')
        self.assertTrue(self.check()["launcher"]["changed"])

    def test_keep_gog_off_leaves_the_file_alone(self):
        game = self.steam_game("steam")
        launcher = self.post("/api/state")[1]["launcher"]
        self.assertEqual((launcher["platform"], launcher["keepGog"]), ("steam", False))  # off by default
        status, result = self.post("/api/settings", {"keepGog": True})
        self.assertEqual((result["launcher"]["platform"], result["launcher"]["changed"]), ("gog", True))
        status, result = self.post("/api/settings", {"keepGog": False})
        self.steam_game("steam")
        launcher = self.post("/api/state")[1]["launcher"]
        self.assertEqual((launcher["platform"], launcher["changed"]), ("steam", False))
        self.assertIn('"steam"', (game / "launcher-settings.json").read_text(encoding="utf-8"))

    def test_real_gog_install_is_not_switched_on_automatically(self):
        gog = Path(self.tmp.name) / "GOG Games" / "Hearts of Iron IV"
        gog.mkdir(parents=True)
        (gog / "launcher-settings.json").write_text('{"rawVersion": "1.20.1.0", "distPlatform": "gog"}')
        status, result = self.post("/api/settings", {"gameDir": str(gog)})
        self.assertEqual((result["launcher"]["platform"], result["launcher"]["keepGog"]), ("gog", False))

    def test_details_sizes_conflicts_and_thumbnails(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 30
        a = self.add_mod("1", 'name="Alpha"\n')
        b = self.add_mod("2", 'name="Beta"\n')
        for folder in (a, b):
            (folder / "common" / "ideas").mkdir(parents=True)
            (folder / "common" / "ideas" / "shared.txt").write_text("x")
        (a / "thumbnail.png").write_bytes(png)
        (b / "thumbnail.png").write_bytes(b"<svg onload=alert(1)>")  # not really an image
        self.assertEqual(self.post("/api/details", {"checkId": 999})[0], 409)
        check = self.check()
        status, details = self.post("/api/details", {"checkId": check["checkId"]})
        self.assertEqual(status, 200)
        self.assertEqual(details["mods"]["1"]["files"], 3)
        self.assertGreater(details["mods"]["1"]["size"], 0)
        v = details["mods"]["1"]["thumb"]
        self.assertEqual(v, str((a / "thumbnail.png").stat().st_mtime_ns))  # changes when the picture does
        self.assertEqual(details["mods"]["1"]["conflicts"][0]["name"], "Beta")
        self.assertEqual(details["mods"]["1"]["conflicts"][0]["examples"], ["common/ideas/shared.txt"])
        self.assertFalse(details["mods"]["1"]["conflicts"][0]["intended"])
        self.assertFalse(details["conflictsSkipped"])
        # Thumbnails: only with the window's key, only for mods of the latest check, only real images.
        status, body, res = self.request("GET", f"/thumb?id=1&v={v}", custom=False)
        self.assertEqual((status, body, res.getheader("Content-Type")), (200, png, "image/png"))
        self.assertIn("private", res.getheader("Cache-Control"))
        self.assertIn("sandbox", res.getheader("Content-Security-Policy"))
        self.assertEqual(self.request("GET", f"/thumb?id=1&v={v}", custom=False, cookie=False)[0], 403)
        self.assertEqual(self.request("GET", f"/thumb?id=2&v={v}", custom=False)[0], 404)
        self.assertEqual(self.request("GET", f"/thumb?id=3&v={v}", custom=False)[0], 404)  # not a checked mod
        self.assertEqual(self.request("GET", f"/thumb?id=../1&v={v}", custom=False)[0], 404)
        self.assertEqual(self.request("GET", "/thumb?id=1&v=x", custom=False)[0], 404)
        self.assertEqual(self.request("GET", "/thumb?id=1", custom=False)[0], 404)

    def test_details_reused_after_fix_and_read_again_after_check(self):
        a = self.add_mod("1", 'name="Alpha"\n')
        calls = []
        real = app.core.mod_files
        with mock.patch.object(app.core, "mod_files", lambda folder, **kw: calls.append(folder) or real(folder, **kw)):
            check = self.check()
            self.post("/api/details", {"checkId": check["checkId"]})
            self.post("/api/details", {"checkId": check["checkId"]})  # same check: the saved answer
            self.assertEqual(len(calls), 1)
            fixed = self.post("/api/apply", self.folders(checkId=check["checkId"]))[1]
            self.post("/api/details", {"checkId": fixed["checkId"]})  # Fix doesn't touch workshop folders
            self.assertEqual(len(calls), 1)
            (a / "common").mkdir()
            (a / "common" / "new.txt").write_text("x")  # e.g. Steam updated the mod
            check = self.check()
            details = self.post("/api/details", {"checkId": check["checkId"]})[1]
            self.assertEqual(len(calls), 2)
            self.assertEqual(details["mods"]["1"]["files"], 2)

    def test_a_check_during_details_does_not_keep_old_results(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        real = app.core.mod_files

        def slow(folder, **kw):  # the user presses Check while this mod is being read
            info = real(folder, **kw)
            self.session.files_cache = {}
            self.session.checked = dict(self.session.checked)
            return info

        with mock.patch.object(app.core, "mod_files", slow):
            self.assertEqual(self.post("/api/details", {"checkId": check["checkId"]})[0], 409)
        self.assertEqual(self.session.files_cache, {})

    def test_conflict_file_limit_is_for_the_whole_library(self):
        for wid in ("1", "2"):
            folder = self.add_mod(wid, f'name="M{wid}"\n')
            (folder / "common").mkdir()
            for n in range(2):
                (folder / "common" / f"{n}.txt").write_text("x")
        check = self.check()
        with mock.patch.object(app.core, "MAX_CONFLICT_FILES", 3):
            details = self.post("/api/details", {"checkId": check["checkId"]})[1]
        self.assertTrue(details["conflictsSkipped"])
        self.assertEqual([(i.game_files, i.too_many) for i in self.session.files_cache.values()],
                         [(set(), True), (set(), True)])  # nothing kept once they can't be compared
        self.assertEqual(details["mods"]["2"]["files"], 3)  # sizes and counts are still there

    def test_a_bad_file_time_does_not_break_details(self):
        self.assertIsNone(app.local_iso(None))
        with mock.patch.object(app.time, "localtime", side_effect=OSError(22, "Invalid argument")):
            self.assertIsNone(app.local_iso(-5.0))
        self.assertRegex(app.local_iso(1_700_000_000.0), r"^\d{4}-\d\d-\d\dT")

    def test_history_and_undo(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        self.post("/api/apply", self.folders(checkId=check["checkId"]))
        status, history = self.post("/api/history", {"modDir": str(self.mod_dir)})
        self.assertEqual(status, 200)
        self.assertEqual(len(history["runs"]), 1)
        run = history["runs"][0]
        self.assertEqual(run["changes"], [{"file": "ugc_1.mod", "name": "Alpha", "action": "create"}])
        check = self.check()
        status, result = self.post("/api/restore", {"modDir": str(self.mod_dir), "runId": run["id"]})
        self.assertEqual((status, result["failures"], result["restored"]), (200, 0, ["ugc_1.mod"]))
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())
        # A check made before the undo can no longer be used to change files.
        status, payload = self.post("/api/apply", self.folders(checkId=check["checkId"]))
        self.assertEqual((status, payload["error"]), (409, "stale"))
        history = self.post("/api/history", {"modDir": str(self.mod_dir)})[1]
        self.assertEqual(history["runs"][0]["restoreOf"], run["id"])

    def test_launcher_history_newest_first_for_same_second_backups(self):
        backups = self.mod_dir / core.BACKUP_DIR_NAME  # no settings file: backups go here
        backups.mkdir()
        for name in ("launcher-settings.20261128-090000.json.bak", "launcher-settings.20261128-090000-2.json.bak",
                     "launcher-settings.20261128-090000-10.json.bak", "launcher-settings.20261127-120000.json.bak"):
            (backups / name).write_text("{}")
        history = self.post("/api/history", {"modDir": str(self.mod_dir)})[1]
        self.assertEqual([Path(l["backup"]).name for l in history["launcher"]],
                         ["launcher-settings.20261128-090000-10.json.bak", "launcher-settings.20261128-090000-2.json.bak",
                          "launcher-settings.20261128-090000.json.bak", "launcher-settings.20261127-120000.json.bak"])
        self.assertEqual(history["runs"], [])  # launcher backups are never mistaken for runs

    def test_restore_bad_requests(self):
        cases = [
            ({"modDir": "", "runId": "20261128-131944"}, 400),
            ({"modDir": str(self.mod_dir), "runId": 5}, 400),
            ({"modDir": str(self.mod_dir), "runId": "20261128-131944", "files": "ugc_1.mod"}, 400),
            ({"modDir": str(self.mod_dir), "runId": "../../x"}, 404),
            ({"modDir": str(self.mod_dir), "runId": "20991231-235959"}, 404),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/restore", body)[0], code)

    def test_history_lists_launcher_changes(self):
        self.session.settings_file = Path(self.tmp.name) / "config" / "settings.json"
        self.steam_game("gog")
        self.post("/api/state")
        self.steam_game("steam")
        self.post("/api/state")  # puts "gog" back, with a backup
        history = self.post("/api/history", {"modDir": str(self.mod_dir)})[1]
        self.assertEqual(len(history["launcher"]), 1)
        self.assertTrue(Path(history["launcher"][0]["backup"]).is_file())

    def test_settings_location(self):
        with mock.patch.object(app.sys, "platform", "win32"), mock.patch.dict(app.os.environ, {"APPDATA": "C:/AppData"}):
            new, old = app.settings_folders()
            self.assertEqual((new, old), (Path("C:/AppData") / "HOI4 Mod Manager", Path("C:/AppData") / "HOI4 Workshop Checker"))
        self.assertEqual(app.load_settings(None), {})  # remembering switched off

    def test_settings_from_before_the_rename_carry_over(self):
        base = Path(self.tmp.name) / "appdata"
        old = base / "HOI4 Workshop Checker"
        (old / "backups").mkdir(parents=True)
        (old / "settings.json").write_text('{"modDir": "C:/mods"}', encoding="utf-8")
        (old / "backups" / "launcher-settings.20261127-101010.json.bak").write_text("{}", encoding="utf-8")
        with mock.patch.object(app.sys, "platform", "win32"), mock.patch.dict(app.os.environ, {"APPDATA": str(base)}):
            path = app.default_settings_path()
            self.assertEqual(path, base / "HOI4 Mod Manager" / "settings.json")
            self.assertEqual(app.load_settings(path), {"modDir": "C:/mods"})  # remembered folders kept
            self.assertTrue((base / "HOI4 Mod Manager" / "backups" / "launcher-settings.20261127-101010.json.bak").is_file())
            self.assertFalse(old.exists())
            self.assertEqual(app.default_settings_path(), path)  # nothing to move the second time
            # If the old folder can't be moved (e.g. in use), it's used where it is.
            (base / "HOI4 Mod Manager").rename(old)
            with mock.patch.object(Path, "rename", side_effect=PermissionError(13, "in use")):
                self.assertEqual(app.default_settings_path(), old / "settings.json")
            # A new folder already there (even with its own backups): the old contents still move into it.
            (base / "HOI4 Mod Manager" / "backups").mkdir(parents=True)
            (base / "HOI4 Mod Manager" / "backups" / "newer.json.bak").write_text("{}", encoding="utf-8")
            self.assertEqual(app.default_settings_path(), base / "HOI4 Mod Manager" / "settings.json")
            self.assertEqual(app.load_settings(base / "HOI4 Mod Manager" / "settings.json"), {"modDir": "C:/mods"})
            self.assertEqual(sorted(p.name for p in (base / "HOI4 Mod Manager" / "backups").iterdir()),
                             ["launcher-settings.20261127-101010.json.bak", "newer.json.bak"])
            self.assertFalse(old.exists())
            # Another copy of the app moved it just now: this one uses the new folder too.
            (base / "HOI4 Mod Manager").rename(old)
            def moved_by_someone_else(self_path, target):
                real_rename(self_path, target)
                raise FileNotFoundError(2, "gone")
            real_rename = Path.rename
            with mock.patch.object(Path, "rename", moved_by_someone_else):
                self.assertEqual(app.default_settings_path(), base / "HOI4 Mod Manager" / "settings.json")
            # Something that isn't a folder has the new name: the old folder keeps being used.
            new_dir = base / "HOI4 Mod Manager"
            for p in sorted(new_dir.rglob("*"), reverse=True):
                p.unlink() if p.is_file() else p.rmdir()
            new_dir.rmdir()
            (old / "backups").mkdir(parents=True)
            (old / "settings.json").write_text("{}", encoding="utf-8")
            new_dir.write_text("not a folder")
            self.assertEqual(app.default_settings_path(), old / "settings.json")

    def test_non_ascii_names(self):
        self.add_mod("1", 'name="Kaiserreich – Österreich 🎖"\n')
        self.assertEqual(self.check()["mods"][0]["name"], "Kaiserreich – Österreich 🎖")

    def test_bad_folders_give_clear_messages(self):
        cases = [
            ({"workshopDirs": [], "modDir": str(self.mod_dir)}, "workshop"),
            ({"workshopDirs": ["relative/path"], "modDir": str(self.mod_dir)}, "workshop"),
            ({"workshopDirs": [str(self.workshop / "nope")], "modDir": str(self.mod_dir)}, "workshop"),
            ({"workshopDirs": [str(self.workshop)], "modDir": ""}, "moddir"),
            ({"workshopDirs": [str(self.workshop)], "modDir": "mod"}, "moddir"),
            ({"workshopDirs": [str(self.workshop)], "modDir": 5}, "moddir"),
        ]
        for body, code in cases:
            with self.subTest(body=body):
                status, payload = self.post("/api/check", body)
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"], code)

    def test_apply_creates_files_and_returns_new_state(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        status, result = self.post("/api/apply", self.folders(checkId=check["checkId"]))
        self.assertEqual(status, 200, result)
        self.assertTrue((self.mod_dir / "ugc_1.mod").is_file())
        self.assertEqual(result["counts"], {"ok": 1})
        self.assertIn("create  ugc_1.mod", result["log"])

    def test_apply_log_is_not_mixed_with_other_output(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        with mock.patch.object(sys, "stdout") as stdout:
            status, result = self.post("/api/apply", self.folders(checkId=check["checkId"]))
        self.assertEqual(status, 200)
        self.assertIn("create  ugc_1.mod", result["log"])
        stdout.write.assert_not_called()  # nothing printed to the process-wide output

    def test_apply_with_old_check_id_is_refused(self):
        self.add_mod("1", 'name="Alpha"\n')
        first = self.check()
        self.check()
        status, payload = self.post("/api/apply", self.folders(checkId=first["checkId"]))
        self.assertEqual((status, payload["error"]), (409, "stale"))
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())

    def test_apply_with_different_folders_is_refused(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        status, _ = self.post("/api/apply", {"workshopDirs": [str(self.workshop)], "modDir": str(other),
                                             "checkId": check["checkId"]})
        self.assertEqual(status, 409)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(list(self.mod_dir.iterdir()), [])

    def test_missing_mod_folder_needs_confirmation(self):
        self.add_mod("1", 'name="Alpha"\n')
        missing = Path(self.tmp.name) / "new" / "mod"
        body = {"workshopDirs": [str(self.workshop)], "modDir": str(missing)}
        status, check = self.post("/api/check", body)
        self.assertFalse(check["modDirExists"])
        status, payload = self.post("/api/apply", {**body, "checkId": check["checkId"]})
        self.assertEqual((status, payload["error"]), (409, "needModDir"))
        self.assertFalse(missing.exists())
        status, _ = self.post("/api/apply", {**body, "checkId": check["checkId"], "createModDir": True})
        self.assertEqual(status, 200)
        self.assertTrue((missing / "ugc_1.mod").is_file())

    def test_mod_changed_since_check_is_skipped(self):
        self.add_mod("1", 'name="Alpha"\n')
        self.add_mod("2", 'name="Beta"\n')
        check = self.check()
        launcher = self.mod_dir / "ugc_1.mod"
        launcher.write_text('name="Written meanwhile"\npath="x"\n', encoding="utf-8")
        status, result = self.post("/api/apply", self.folders(checkId=check["checkId"]))
        self.assertEqual(result["skipped"], ["Alpha"])
        self.assertIn("meanwhile", launcher.read_text(encoding="utf-8"))
        self.assertTrue((self.mod_dir / "ugc_2.mod").exists())

    def test_prune_only_when_asked_and_keeps_backup(self):
        self.add_mod("1", 'name="Alpha"\n')
        gone = self.mod_dir / "ugc_9.mod"
        gone.write_text(f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n', encoding="utf-8")
        check = self.check()
        self.post("/api/apply", self.folders(checkId=check["checkId"]))
        self.assertTrue(gone.exists())
        check = self.check()
        status, result = self.post("/api/apply", self.folders(checkId=check["checkId"], prune=True))
        self.assertEqual(status, 200)
        self.assertFalse(gone.exists())
        self.assertEqual(len(list((self.mod_dir / core.BACKUP_DIR_NAME).rglob("ugc_9.mod.bak"))), 1)

    def test_unexpected_error_is_reported_as_json(self):
        with mock.patch.object(core, "scan", side_effect=RuntimeError("boom")):
            status, payload = self.post("/api/check", self.folders())
        self.assertEqual(status, 500)
        self.assertIn("boom", payload["message"])
        self.assertNotIn("Traceback", payload["message"])
        self.assertEqual(self.post("/api/state")[0], 200)

    def test_browse_and_open_folder(self):
        with mock.patch.object(app, "pick_folder", return_value="/chosen/folder") as pick:
            status, payload = self.post("/api/browse", {"kind": "workshop", "current": str(self.workshop)})
        self.assertEqual((status, payload["path"]), (200, "/chosen/folder"))
        self.assertEqual(pick.call_args[0][1], str(self.workshop))
        with mock.patch.object(app, "open_in_file_manager") as opener:
            self.assertEqual(self.post("/api/open-folder", {"path": str(self.mod_dir)})[0], 200)
        opener.assert_called_once()
        self.assertEqual(self.post("/api/open-folder", {"path": str(self.mod_dir / "nope")})[0], 400)


class PresenceTests(ServerTestCase):
    def open_presence(self):
        sock = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        body = b"{}"
        sock.sendall((f"POST /api/presence HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                      f"Cookie: {self.cookie}\r\n{app.CUSTOM_HEADER}: 1\r\n"
                      f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n").encode() + body)
        return sock

    @staticmethod
    def read_reply(sock):
        data = b""
        while b"}" not in data:  # the JSON body may arrive after the headers
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        return data

    def wait_for(self, condition, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if condition():
                return True
            time.sleep(0.05)
        return False

    def test_open_window_keeps_app_alive_and_closing_it_starts_the_countdown(self):
        sock = self.open_presence()
        self.assertTrue(self.wait_for(lambda: self.session.presence == 1))
        far_future = time.monotonic() + 3600
        with mock.patch.object(app.time, "monotonic", return_value=far_future):
            self.assertFalse(self.session.should_quit())  # window open (even if hidden for an hour)
        sock.close()
        self.assertTrue(self.wait_for(lambda: self.session.presence == 0))
        self.assertFalse(self.session.should_quit())  # grace period, e.g. for a reload
        with mock.patch.object(app.time, "monotonic", return_value=time.monotonic() + app.PRESENCE_GRACE + 1):
            self.assertTrue(self.session.should_quit())
            with self.session.work_lock:
                self.assertFalse(self.session.should_quit())  # never while writing files

    def test_presence_is_renewed_and_says_bye_on_stop(self):
        with mock.patch.object(app, "PRESENCE_ROUND", 0.3):
            sock = self.open_presence()
            self.assertIn(b'"bye": false', self.read_reply(sock))
            sock.close()
        sock = self.open_presence()
        self.assertTrue(self.wait_for(lambda: self.session.presence == 1))
        self.session.stopping.set()
        self.assertIn(b'"bye": true', self.read_reply(sock))
        sock.close()

    def test_never_opened_window_times_out(self):
        s = self.session
        with mock.patch.object(app.time, "monotonic", return_value=s.started + app.STARTUP_TIMEOUT + 1):
            self.assertTrue(s.should_quit())

    def test_presence_needs_cookie(self):
        self.assertEqual(self.post("/api/presence", cookie=False)[0], 403)


class HelperTests(unittest.TestCase):
    def test_full_path(self):
        self.assertIsNone(app.full_path(""))
        self.assertIsNone(app.full_path("relative"))
        self.assertIsNone(app.full_path(None))
        absolute = str(Path(tempfile.gettempdir()).resolve() / "a" / "b")  # a full path on any system
        self.assertEqual(app.full_path(f'"{absolute}"'), Path(absolute))

    def test_same_secret(self):
        self.assertTrue(app.same_secret("abc", "abc"))
        self.assertFalse(app.same_secret("é", "abc"))
        self.assertFalse(app.same_secret("", "abc"))
        self.assertFalse(app.same_secret(None, "abc"))

    def test_picker_command(self):
        cmd = app.picker_command("T", "/start", "/tmp/out")
        self.assertIn("-I", cmd)
        self.assertEqual(cmd[-4:], ["--pick-folder", "T", "/start", "/tmp/out"])
        with mock.patch.object(app, "FROZEN", True):
            self.assertEqual(app.picker_command("T", "", "/o")[1:], ["--pick-folder", "T", "", "/o"])

    def test_pick_folder_reads_result_file(self):
        script = "import sys, pathlib; pathlib.Path(sys.argv[-1]).write_text('/picked/here')"
        with mock.patch.object(app, "picker_command",
                               lambda t, i, f: [sys.executable, "-c", script, t, i, f]):
            self.assertEqual(app.pick_folder("T", ""), str(Path("/picked/here")))
        with mock.patch.object(app, "picker_command",
                               lambda t, i, f: [sys.executable, "-c", "pass", t, i, f]):
            self.assertIsNone(app.pick_folder("T", ""))  # cancelled
        with mock.patch.object(app, "picker_command",
                               lambda t, i, f: [sys.executable, "-c", "raise SystemExit(3)"]):
            with self.assertRaises(app.ApiError):
                app.pick_folder("T", "")

    def test_clean_old_profiles(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(app.tempfile, "gettempdir", return_value=td):
            old = Path(td) / (app.PROFILE_PREFIX + "old")
            new = Path(td) / (app.PROFILE_PREFIX + "new")
            other = Path(td) / "someone-elses"
            for d in (old, new, other):
                d.mkdir()
            os.utime(old, (time.time() - 3 * 86400,) * 2)
            os.utime(other, (time.time() - 3 * 86400,) * 2)
            app.clean_old_profiles()
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            self.assertTrue(other.exists())

    def test_find_app_browser_prefers_edge(self):
        with tempfile.TemporaryDirectory() as td:
            edge = Path(td) / "msedge"
            edge.write_text("")
            chrome = Path(td) / "google-chrome"
            chrome.write_text("")
            which = {"msedge": str(edge), "google-chrome": str(chrome)}.get
            with mock.patch.object(app.shutil, "which", which), mock.patch.object(app.sys, "platform", "linux"):
                self.assertEqual(app.find_app_browser(), str(edge))

    def test_open_window(self):
        with mock.patch.object(app, "find_app_browser", return_value=None), \
                mock.patch.object(app.webbrowser, "open") as opener:
            self.assertEqual(app.open_window("http://127.0.0.1:1/?t=x"), (None, None))
        opener.assert_called_once()
        with mock.patch.object(app, "find_app_browser", return_value="/usr/bin/msedge"), \
                mock.patch.object(app.subprocess, "Popen") as popen:
            proc, profile = app.open_window("http://127.0.0.1:1/?t=x")
        try:
            args = popen.call_args[0][0]
            self.assertIn("--app=http://127.0.0.1:1/?t=x", args)
            self.assertIn(f"--user-data-dir={profile}", args)
        finally:
            app.remove_profile(profile, attempts=1)


class LifecycleTests(unittest.TestCase):
    """Runs the real app (without a browser) from start to stop."""

    def test_app_stops_after_window_closes(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "ws"
            md = Path(td) / "mod"
            ws.mkdir()
            md.mkdir()
            url_file = Path(td) / "url.txt"
            proc = subprocess.Popen([sys.executable, str(ROOT / "hoi4_ugc_app.pyw"), "--no-window",
                                     "--workshop-dir", str(ws), "--mod-dir", str(md), "--url-file", str(url_file)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            try:
                deadline = time.time() + 10
                while not (url_file.exists() and url_file.read_text()) and time.time() < deadline:
                    time.sleep(0.05)
                url = url_file.read_text()
                port = int(url.split(":")[2].split("/")[0])
                code = url.split("t=")[1]
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("GET", f"/?t={code}")
                res = conn.getresponse()
                res.read()
                cookie = res.getheader("Set-Cookie").split(";")[0]
                conn.close()
                sock = socket.create_connection(("127.0.0.1", port), timeout=10)
                sock.sendall((f"POST /api/presence HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nCookie: {cookie}\r\n"
                              f"{app.CUSTOM_HEADER}: 1\r\nContent-Type: application/json\r\n"
                              "Content-Length: 2\r\n\r\n{}").encode())
                time.sleep(1)
                self.assertIsNone(proc.poll(), "app must keep running while the window is open")
                sock.close()  # the window closes
                closed = time.time()
                proc.wait(timeout=app.PRESENCE_GRACE + 10)
                self.assertGreaterEqual(time.time() - closed, app.PRESENCE_GRACE - 1)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stderr.read(), b"")
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.stderr.close()


if __name__ == "__main__":
    unittest.main()


class OnlineTests(ServerTestCase):
    def fake(self, reply, env):
        from fake_api import FakeApi
        api = FakeApi(reply)
        self.addCleanup(api.close)
        patcher = mock.patch.dict(os.environ, {env: api.url})
        patcher.start()
        self.addCleanup(patcher.stop)
        return api

    def test_off_by_default_and_nothing_is_asked(self):
        state = self.post("/api/state")[1]
        self.assertEqual((state["online"]["modUpdates"], state["online"]["appUpdates"]), (False, False))
        check = self.check()
        self.assertEqual(self.post("/api/updates", {"checkId": check["checkId"]})[0], 409)
        self.assertEqual(self.post("/api/app-update")[1]["update"], None)

    def test_switches_are_remembered(self):
        status, res = self.post("/api/settings", {"modUpdates": True})
        self.assertEqual((status, res["online"]["modUpdates"], res["online"]["appUpdates"]), (200, True, False))
        self.assertEqual(self.post("/api/state")[1]["online"]["modUpdates"], True)
        self.assertTrue(self.session._settings()["checkModUpdates"])
        self.post("/api/settings", {"modUpdates": False, "appUpdates": True})
        self.assertEqual(self.session._settings()["checkModUpdates"], False)
        self.assertEqual(self.session._settings()["checkAppUpdates"], True)

    def test_mod_updates(self):
        from fake_api import steam_reply
        now = int(time.time())
        steam = self.fake(steam_reply({"1": (1, now + 3600), "2": (1, now - 86400 * 30), "3": (9, 0)}),
                          "HOI4_CHECKER_STEAM_API")
        for wid in ("1", "2", "3", "4"):
            self.add_mod(wid, f'name="M{wid}"\n')
        # Steam's own record says mod 2 is installed at its current version.
        acf = self.workshop.parent.parent / "appworkshop_394360.acf"
        acf.write_text('"AppWorkshop"\n{\n "WorkshopItemsInstalled"\n {\n  "2"\n  {\n   "timeupdated" "%d"\n  }\n }\n}\n'
                       % (now - 86400 * 30))
        self.post("/api/settings", {"modUpdates": True})
        check = self.check()
        status, res = self.post("/api/updates", {"checkId": check["checkId"]})
        self.assertEqual(status, 200)
        states = {wid: (m["state"], m["source"]) for wid, m in res["mods"].items()}
        self.assertEqual(states, {"1": ("maybe", "files"), "2": ("current", "steam"), "3": ("gone", ""),
                                  "4": ("gone", "")})
        self.assertEqual(len(steam.requests), 1)
        self.assertIn("publishedfileids", steam.requests[0][2])
        self.assertNotIn(str(self.workshop), steam.requests[0][2])  # only numbers are sent
        # Details use Steam's record for the date too.
        details = self.post("/api/details", {"checkId": check["checkId"]})[1]
        self.assertEqual(details["mods"]["2"]["updatedFrom"], "steam")
        self.assertEqual(details["mods"]["1"]["updatedFrom"], "files")
        # Asking again, or after a Fix, reuses Steam's answer; a new Check asks again.
        self.post("/api/updates", {"checkId": check["checkId"]})
        fixed = self.post("/api/apply", self.folders(checkId=check["checkId"]))[1]
        self.assertEqual(self.post("/api/updates", {"checkId": fixed["checkId"]})[0], 200)
        self.assertEqual(len(steam.requests), 1)
        check = self.check()
        self.post("/api/updates", {"checkId": check["checkId"]})
        self.assertEqual(len(steam.requests), 2)
        # Switched off: no more asking.
        self.post("/api/settings", {"modUpdates": False})
        self.assertEqual(self.post("/api/updates", {"checkId": check["checkId"]})[0], 409)

    def test_settings_saved_at_the_same_time_are_all_kept(self):
        self.session.settings_file = Path(self.tmp.name) / "settings" / "settings.json"
        threads = [threading.Thread(target=self.session._save, kwargs={f"k{n}": n}) for n in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        saved = json.loads(self.session.settings_file.read_text())
        self.assertEqual({k: saved[k] for k in saved if k.startswith("k")}, {f"k{n}": n for n in range(20)})
        self.assertEqual(list(self.session.settings_file.parent.glob("*.tmp")), [])

    def test_a_setting_that_cannot_be_saved_says_so(self):
        self.session.settings_file = Path(self.tmp.name) / "settings.json"
        with mock.patch.object(Path, "write_text", side_effect=PermissionError(13, "Permission denied")):
            status, res = self.post("/api/settings", {"modUpdates": True})
        self.assertEqual((status, res["error"]), (500, "settings"))
        self.assertIn("Couldn't save that setting", res["message"])
        self.assertFalse(self.post("/api/state")[1]["online"]["modUpdates"])  # honest: it's still off

    def test_steam_failure_is_a_clear_message(self):
        self.fake(lambda path, body: (503, b"{}"), "HOI4_CHECKER_STEAM_API")
        self.add_mod("1", 'name="M"\n')
        self.post("/api/settings", {"modUpdates": True})
        check = self.check()
        status, res = self.post("/api/updates", {"checkId": check["checkId"]})
        self.assertEqual(status, 502)
        self.assertIn("Couldn't check the Steam Workshop", res["message"])

    def test_app_update_notice(self):
        github = self.fake(lambda path, body: (200, json.dumps(
            {"tag_name": "v9.0", "html_url": app.core.RELEASES_PAGE + "/tag/v9.0"}).encode()), "HOI4_CHECKER_GITHUB_API")
        self.post("/api/settings", {"appUpdates": True})
        with mock.patch.object(app, "APP_VERSION", "1.1"):
            res = self.post("/api/app-update")[1]
            self.assertEqual(res, {"update": {"version": "v9.0", "url": app.core.RELEASES_PAGE + "/tag/v9.0"},
                                   "current": "1.1"})
            self.post("/api/app-update")
            self.assertEqual(len(github.requests), 1)  # once per run
        with mock.patch.object(app, "APP_VERSION", "9.0"):
            self.assertIsNone(self.post("/api/app-update")[1]["update"])
        with mock.patch.object(app, "APP_VERSION", "source"):
            self.assertIsNone(self.post("/api/app-update")[1]["update"])

    def test_app_update_from_a_private_project_says_why(self):
        self.fake(lambda path, body: (404, b'{"message": "Not Found"}'), "HOI4_CHECKER_GITHUB_API")
        self.post("/api/settings", {"appUpdates": True})
        res = self.post("/api/app-update")[1]
        self.assertIsNone(res["update"])
        self.assertIn("may be private", res["error"])

    def test_app_version_of_test_builds_is_not_a_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            for written, expected in (('{"version": "1.2"}', "1.2"), ('{"version": "0.0.0"}', "source"), ("junk", "source")):
                (Path(tmp) / "app_version.json").write_text(written)
                with mock.patch.object(app, "RESOURCES", Path(tmp)), mock.patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("HOI4_CHECKER_VERSION", None)
                    self.assertEqual(app._app_version(), expected)

    def test_open_url_only_opens_known_pages(self):
        with mock.patch.object(app.webbrowser, "open") as opened:
            self.assertEqual(self.post("/api/open-url", {"kind": "workshop", "id": "123"})[0], 200)
            opened.assert_called_with(app.core.WORKSHOP_PAGE + "123")
            self.assertEqual(self.post("/api/open-url", {"kind": "release"})[0], 200)
            opened.assert_called_with(app.core.RELEASES_PAGE)
            for bad in ({"kind": "workshop", "id": "1&x=evil"}, {"kind": "workshop", "id": 5},
                        {"kind": "url", "url": "https://evil.example"}, {}):
                self.assertEqual(self.post("/api/open-url", bad)[0], 400)
            self.assertEqual(opened.call_count, 2)


class LocalModTests(ServerTestCase):
    def own_mod(self, name, outer, files):
        folder = self.mod_dir / name
        for rel, data in files.items():
            path = folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data if isinstance(data, bytes) else data.encode())
        (self.mod_dir / f"{name}.mod").write_text(outer, encoding="utf-8")
        return folder

    def test_your_own_mods_are_listed_with_details_and_never_changed(self):
        base = self.add_mod("1", 'name="Big Mod"\nsupported_version="1.14.*"\n')
        (base / "common" / "ideas").mkdir(parents=True)
        for n in range(3):
            (base / "common" / "ideas" / f"{n}.txt").write_text("orig")
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 30
        mine = self.own_mod("mine", 'name="My Edit"\npath="mod/mine"\nsupported_version="1.14.*"\n',
                            {"descriptor.mod": 'name="My Edit"\n', "thumbnail.png": png,
                             "common/ideas/0.txt": "mine", "common/ideas/1.txt": "mine"})
        old = time.time() - 30 * 86400  # you last changed your mod a month ago; Big Mod is newer
        for p in mine.rglob("*"):
            os.utime(p, (old, old))
        (self.mod_dir / "broken.mod").write_text('name="Broken"\npath="mod/nowhere"\n')
        outer_before = (self.mod_dir / "mine.mod").read_bytes()

        check = self.check()
        mods = {m["id"]: m for m in check["mods"]}
        self.assertEqual((mods["local:mine.mod"]["status"], mods["local:mine.mod"]["local"],
                          mods["local:mine.mod"]["file"], mods["local:mine.mod"]["name"]),
                         ("local", True, "mine.mod", "My Edit"))
        self.assertIn("never changes it", mods["local:mine.mod"]["details"])
        self.assertEqual(mods["local:broken.mod"]["status"], "local-missing")
        self.assertEqual((check["counts"]["local"], check["counts"]["local-missing"], check["counts"]["missing"]),
                         (1, 1, 1))

        details = self.post("/api/details", {"checkId": check["checkId"]})[1]
        d = details["mods"]["local:mine.mod"]
        self.assertEqual(d["basedOn"]["id"], "1")
        self.assertEqual((d["basedOn"]["name"], d["basedOn"]["how"], d["basedOn"]["newer"]), ("Big Mod", "files", True))
        self.assertEqual(d["conflicts"][0]["id"], "1")  # using both in one playset would clash
        self.assertEqual(d["conflicts"][0]["files"], 2)
        self.assertNotIn("local:broken.mod", details["mods"])  # nothing to read for it
        status, body, _ = self.request("GET", f"/thumb?id=local:mine.mod&v={d['thumb']}", custom=False)
        self.assertEqual((status, body), (200, png))
        self.assertEqual(self.request("GET", f"/thumb?id=local:other.mod&v={d['thumb']}", custom=False)[0], 404)

        fixed = self.post("/api/apply", self.folders(checkId=check["checkId"], prune=True))[1]
        self.assertEqual(fixed["failures"], 0)
        self.assertEqual((self.mod_dir / "mine.mod").read_bytes(), outer_before)
        self.assertTrue((self.mod_dir / "broken.mod").exists())
        self.assertEqual(sorted(p.name for p in self.mod_dir.glob("*.mod")), ["broken.mod", "mine.mod", "ugc_1.mod"])

    def test_a_mod_that_lists_its_base_is_not_a_conflict(self):
        base = self.add_mod("1", 'name="Big Mod"\n')
        (base / "common").mkdir()
        (base / "common" / "a.txt").write_text("orig")
        self.own_mod("sub", 'name="Sub"\npath="mod/sub"\ndependencies={ "Big Mod" }\n', {"common/a.txt": "mine"})
        check = self.check()
        d = self.post("/api/details", {"checkId": check["checkId"]})[1]["mods"]["local:sub.mod"]
        self.assertEqual((d["basedOn"]["how"], d["conflicts"][0]["intended"]), ("dependencies", True))
        self.assertFalse(d["basedOn"]["newer"])  # just written: not older than Big Mod

    def test_your_own_mods_are_never_sent_to_steam(self):
        from fake_api import FakeApi, steam_reply
        steam = FakeApi(steam_reply({"1": (1, 1000)}))
        self.addCleanup(steam.close)
        env = mock.patch.dict(os.environ, {"HOI4_CHECKER_STEAM_API": steam.url})
        env.start()
        self.addCleanup(env.stop)
        self.add_mod("1", 'name="Big Mod"\n')
        self.own_mod("mine", 'name="Mine"\npath="mod/mine"\n', {"common/a.txt": "x"})
        self.post("/api/settings", {"modUpdates": True})
        check = self.check()
        with mock.patch.object(app.core, "mod_files", wraps=app.core.mod_files) as walked:
            res = self.post("/api/updates", {"checkId": check["checkId"]})[1]
        self.assertEqual(list(res["mods"]), ["1"])
        self.assertNotIn("mine", steam.requests[0][2])
        self.assertNotIn(str(self.mod_dir / "mine"), [str(c.args[0]) for c in walked.call_args_list])

    def test_two_mod_files_for_one_folder_keep_their_own_dependencies(self):
        base = self.add_mod("1", 'name="Big Mod"\n')
        (base / "common").mkdir()
        (base / "common" / "a.txt").write_text("orig")
        self.own_mod("shared", 'name="Lists it"\npath="mod/shared"\ndependencies={ "Big Mod" }\n', {"common/a.txt": "x"})
        (self.mod_dir / "other.mod").write_text('name="Does not"\npath="mod/shared"\n')
        check = self.check()
        mods = self.post("/api/details", {"checkId": check["checkId"]})[1]["mods"]
        self.assertTrue(mods["local:shared.mod"]["conflicts"][0]["intended"])
        self.assertFalse([c for c in mods["local:other.mod"]["conflicts"] if c["id"] == "1"][0]["intended"])
        self.assertEqual(self.session.files_cache[str(self.mod_dir / "shared")].dependencies, [])

    def test_a_very_broad_folder_is_not_read(self):
        self.add_mod("1", 'name="Big Mod"\n')
        (self.mod_dir / "everything.mod").write_text('name="Everything"\npath="."\n')
        check = self.check()
        mod = {m["id"]: m for m in check["mods"]}["local:everything.mod"]
        self.assertIn("very broad folder", mod["details"])
        details = self.post("/api/details", {"checkId": check["checkId"]})[1]
        self.assertNotIn("local:everything.mod", details["mods"])


class PlaysetTests(ServerTestCase):
    def test_mods_are_matched_with_the_launchers_active_playset(self):
        from launcher_db import make_launcher_db
        self.add_mod("1", 'name="One"\n')
        self.add_mod("2", 'name="Two"\n')
        (self.mod_dir / "mine").mkdir()
        (self.mod_dir / "mine.mod").write_text('name="Mine"\npath="mod/mine"\n', encoding="utf-8")
        make_launcher_db(self.mod_dir.parent, [("Main", True, [("mod/ugc_2.mod", True), ("mod/mine.mod", False),
                                                                ("mod/ugc_77.mod", True)])],
                         {"mod/ugc_2.mod": "Two", "mod/mine.mod": "Mine", "mod/ugc_77.mod": "Not downloaded"})
        before = (self.mod_dir.parent / "launcher-v2.sqlite").read_bytes()
        check = self.check()
        status, res = self.post("/api/playset", {"checkId": check["checkId"]})
        self.assertEqual(status, 200)
        self.assertEqual((res["found"], res["playset"], res["error"]), (True, "Main", None))
        self.assertEqual(res["mods"], {"2": {"enabled": True, "order": 1}, "local:mine.mod": {"enabled": False, "order": None}})
        self.assertEqual(res["notListed"], [{"name": "Not downloaded", "file": "ugc_77.mod", "enabled": True}])
        self.assertEqual((self.mod_dir.parent / "launcher-v2.sqlite").read_bytes(), before)
        self.assertEqual(self.post("/api/playset", {"checkId": 999})[0], 409)

    def test_every_playset_can_be_looked_at(self):
        from launcher_db import make_launcher_db
        self.add_mod("1", 'name="One"\n')
        self.add_mod("2", 'name="Two"\n')
        make_launcher_db(self.mod_dir.parent, [("Other", False, [("mod/ugc_1.mod", False), ("mod/ugc_88.mod", True)]),
                                               ("Main", True, [("mod/ugc_2.mod", True)])],
                         {"mod/ugc_1.mod": "One", "mod/ugc_2.mod": "Two", "mod/ugc_88.mod": "Gone"})
        res = self.post("/api/playset", {"checkId": self.check()["checkId"]})[1]
        other, main = res["listings"]
        self.assertEqual((other["name"], other["active"], other["mods"]), ("Other", False, {"1": {"enabled": False, "order": None}}))
        self.assertEqual(other["notListed"], [{"name": "Gone", "file": "ugc_88.mod", "enabled": True}])
        self.assertEqual((main["name"], main["active"], list(main["mods"])), ("Main", True, ["2"]))
        self.assertEqual(res["playset"], "Main")  # the active playset's own fields are unchanged

    def test_without_a_launcher_database(self):
        check = self.check()
        res = self.post("/api/playset", {"checkId": check["checkId"]})[1]
        self.assertEqual((res["found"], res["playset"], res["mods"], res["error"]), (False, None, {}, None))


class LauncherHealthApiTests(ServerTestCase):
    def test_setup_check_and_copyable_text(self):
        import datetime
        from launcher_db import make_launcher_db
        make_launcher_db(self.mod_dir.parent, [("Main", True, [("mod/ugc_1.mod", True)])], {"mod/ugc_1.mod": "One"})
        logs = self.mod_dir.parent / "logs"
        logs.mkdir()
        today = datetime.date.today().isoformat()
        (logs / f"launcher-{today}.log").write_text(
            f'{today}T09:01:02.000Z (pid:1) error [LauncherUpdateHandler]: Error while checking or performing a launcher update: '
            'VError: Performing a launcher update failed: Received error message. Code: "xdelta-patch-failure"\n', encoding="utf-8")
        before = (self.mod_dir.parent / "launcher-v2.sqlite").read_bytes()
        with mock.patch.object(app.core, "launcher_logs_dir", return_value=logs), \
                mock.patch.object(app.core, "_program_names", return_value=["python"]):
            status, res = self.post("/api/launcher-health", {"modDir": str(self.mod_dir)})
        self.assertEqual(status, 200)
        self.assertEqual({i["key"]: i["status"] for i in res["items"]}, {"database": "ok", "running": "ok", "update": "warn"})
        self.assertIn("couldn't update itself", res["updateProblem"])
        self.assertIn("HOI4 Mod Manager", res["text"])
        self.assertNotIn(str(self.mod_dir.parent), res["text"])  # no folder names in what's copied
        self.assertNotIn("Main", res["text"])  # no playset names
        self.assertNotIn("Recent activity", res["text"])
        self.assertEqual((self.mod_dir.parent / "launcher-v2.sqlite").read_bytes(), before)
        self.assertEqual(self.post("/api/launcher-health", {})[0], 400)


class PlaysetSwitchTests(ServerTestCase):
    def setUp(self):
        super().setUp()
        from launcher_db import make_launcher_db
        self.add_mod("1", 'name="One"\n')
        self.add_mod("2", 'name="Two"\n')
        make_launcher_db(self.mod_dir.parent, [("Main", True, [("mod/ugc_1.mod", True), ("mod/ugc_2.mod", False)])],
                         {"mod/ugc_1.mod": "One", "mod/ugc_2.mod": "Two"})
        closed = mock.patch.object(app.core, "launcher_running", return_value=False)
        closed.start()
        self.addCleanup(closed.stop)

    def look(self):
        check = self.check()
        res = self.post("/api/playset", {"checkId": check["checkId"]})[1]
        return check, res, {k: v["enabled"] for k, v in res["mods"].items()}

    def switch(self, check, seen, mid, enabled, expected, **extra):
        return self.post("/api/playset/set", {"checkId": check["checkId"], "id": mid, "enabled": enabled, "expected": expected,
                                              "playsetId": seen["playsetId"], "database": seen["database"], **extra})

    def test_turn_off_and_undo_from_history(self):
        check, seen, state = self.look()
        self.assertEqual((state, seen["database"]), ({"1": True, "2": False}, "launcher-v2.sqlite"))
        status, res = self.switch(check, seen, "1", False, True)
        self.assertEqual((status, res["changes"], res["warning"]), (200, [{"file": "ugc_1.mod", "name": "One", "after": False}], None))
        self.assertEqual(self.look()[2], {"1": False, "2": False})
        history = self.post("/api/history", {"modDir": str(self.mod_dir)})[1]
        self.assertEqual(history["playsets"][0]["changes"], [{"file": "ugc_1.mod", "name": "One", "after": False}])
        status, res = self.post("/api/playset/undo", {"modDir": str(self.mod_dir), "id": history["playsets"][0]["id"]})
        self.assertEqual((status, res["changes"], res["skipped"]), (200, [{"file": "ugc_1.mod", "name": "One", "after": True}], []))
        self.assertEqual(self.look()[2], {"1": True, "2": False})

    def test_undo_is_refused_while_the_launcher_runs_or_cannot_be_checked(self):
        check, seen, _ = self.look()
        status, res = self.switch(check, seen, "1", False, True)
        self.assertEqual(status, 200)
        before = (self.mod_dir.parent / "launcher-v2.sqlite").read_bytes()
        history = self.post("/api/history", {"modDir": str(self.mod_dir)})[1]
        self.assertEqual(history["playsets"][0]["database"], "launcher-v2.sqlite")  # the History line can say which database
        for running, code in ((True, "launcherRunning"), (None, "launcherUnknown")):
            with mock.patch.object(app.core, "launcher_running", return_value=running):
                status, res = self.post("/api/playset/undo", {"modDir": str(self.mod_dir), "id": history["playsets"][0]["id"]})
            self.assertEqual((status, res["error"]), (409, code))
        self.assertEqual((self.mod_dir.parent / "launcher-v2.sqlite").read_bytes(), before)

    def test_refused_while_the_launcher_runs_or_when_things_changed(self):
        check, seen, _ = self.look()
        before = (self.mod_dir.parent / "launcher-v2.sqlite").read_bytes()
        with mock.patch.object(app.core, "launcher_running", return_value=True):
            status, res = self.switch(check, seen, "1", False, True)
        self.assertEqual((status, res["error"]), (409, "launcherRunning"))
        self.assertIn("Close the Paradox launcher", res["message"])
        with mock.patch.object(app.core, "launcher_running", return_value=None):
            self.assertEqual(self.switch(check, seen, "1", False, True)[1]["error"], "launcherUnknown")
        status, res = self.switch(check, seen, "2", False, True)
        self.assertEqual((status, res["error"]), (409, "changed"))  # the window showed it as on, but it's off
        status, res = self.switch(check, dict(seen, playsetId="no-such-id"), "1", False, True)
        self.assertEqual((status, res["error"]), (409, "changed"))  # a playset that isn't there
        self.assertEqual((self.mod_dir.parent / "launcher-v2.sqlite").read_bytes(), before)
        self.assertEqual(self.post("/api/playset/set", {"checkId": 999, "id": "1", "enabled": False, "expected": True,
                                                        "playsetId": seen["playsetId"], "database": seen["database"]})[0], 409)
        self.assertEqual(self.switch(check, seen, "9", False, True)[0], 404)
        self.assertEqual(self.switch(check, seen, "1", "no", True)[0], 400)
        self.assertEqual(self.post("/api/playset/set", {"checkId": check["checkId"], "id": "1", "enabled": False,
                                                        "expected": True})[0], 400)  # which playset is meant?
