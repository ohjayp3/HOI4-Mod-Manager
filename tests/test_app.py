"""Tests for the app window's local server (hoi4_ugc_app.pyw)."""

import http.client
import importlib.machinery
import importlib.util
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import hoi4_ugc as core  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("hoi4_ugc_app", str(ROOT / "hoi4_ugc_app.pyw"))
_spec = importlib.util.spec_from_loader("hoi4_ugc_app", _loader)
app = importlib.util.module_from_spec(_spec)
_loader.exec_module(app)


class ServerTests(unittest.TestCase):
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

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------------

    def add_mod(self, wid, descriptor):
        folder = self.workshop / wid
        folder.mkdir()
        (folder / "descriptor.mod").write_text(descriptor, encoding="utf-8")
        return folder

    def request(self, method, path, body=None, token=True, host=None, content_type="application/json"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Host": host or f"127.0.0.1:{self.port}"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = content_type
        if token:
            headers["X-Token"] = self.session.token if token is True else token
        conn.request(method, path, body=data, headers=headers)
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

    # -- security --------------------------------------------------------------

    def test_page_needs_token_and_sends_security_headers(self):
        status, _, _ = self.request("GET", "/", token=False)
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", "/?t=wrong", token=False)
        self.assertEqual(status, 403)
        status, page, res = self.request("GET", f"/?t={self.session.token}", token=False)
        self.assertEqual(status, 200)
        self.assertIn(b"Workshop Checker", page)
        self.assertIn("default-src 'none'", res.getheader("Content-Security-Policy"))
        self.assertEqual(res.getheader("Cache-Control"), "no-store")

    def test_api_needs_token(self):
        self.assertEqual(self.post("/api/state", token=False)[0], 403)
        self.assertEqual(self.post("/api/state", token="wrong")[0], 403)
        self.assertEqual(self.post("/api/state")[0], 200)

    def test_foreign_host_header_is_rejected(self):
        # Protects against DNS-rebinding: a web page on another name can't talk to us.
        status, _ = self.post("/api/state", host="evil.example:80")
        self.assertEqual(status, 403)
        status, _, _ = self.request("GET", f"/?t={self.session.token}", token=False, host="evil.example")
        self.assertEqual(status, 403)

    def test_non_json_requests_are_rejected(self):
        status, _ = self.post("/api/check", self.folders(), content_type="text/plain")
        self.assertEqual(status, 415)

    def test_server_listens_only_on_this_computer(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    # -- checking ----------------------------------------------------------------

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
        names = {m["name"]: m["status"] for m in result["mods"]}
        self.assertEqual(names, {"Alpha": "missing", "Gone": "orphan"})
        self.assertTrue(all(m["details"] for m in result["mods"]))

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
                self.assertTrue(payload["message"])

    # -- applying ----------------------------------------------------------------

    def test_apply_creates_files_and_returns_new_state(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        status, result = self.post("/api/apply", self.folders(checkId=check["checkId"]))
        self.assertEqual(status, 200, result)
        self.assertTrue((self.mod_dir / "ugc_1.mod").is_file())
        self.assertEqual(result["counts"], {"ok": 1})
        self.assertIn("create  ugc_1.mod", result["log"])
        self.assertEqual(result["failures"], 0)

    def test_apply_with_old_check_id_is_refused(self):
        self.add_mod("1", 'name="Alpha"\n')
        first = self.check()
        self.check()
        status, payload = self.post("/api/apply", self.folders(checkId=first["checkId"]))
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "stale")
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())

    def test_apply_with_different_folders_is_refused(self):
        self.add_mod("1", 'name="Alpha"\n')
        check = self.check()
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        status, payload = self.post("/api/apply", {"workshopDirs": [str(self.workshop)], "modDir": str(other),
                                                   "checkId": check["checkId"]})
        self.assertEqual(status, 409)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(list(self.mod_dir.iterdir()), [])

    def test_missing_mod_folder_needs_confirmation(self):
        self.add_mod("1", 'name="Alpha"\n')
        missing = Path(self.tmp.name) / "new" / "mod"
        body = {"workshopDirs": [str(self.workshop)], "modDir": str(missing)}
        status, check = self.post("/api/check", body)
        self.assertEqual(status, 200)
        self.assertFalse(check["modDirExists"])
        status, payload = self.post("/api/apply", {**body, "checkId": check["checkId"]})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"], "needModDir")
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
        self.assertEqual(status, 200)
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
        self.assertIn("remove  ugc_9.mod", result["log"])

    def test_unexpected_error_is_reported_as_json(self):
        with mock.patch.object(core, "scan", side_effect=RuntimeError("boom")):
            status, payload = self.post("/api/check", self.folders())
        self.assertEqual(status, 500)
        self.assertIn("boom", payload["message"])
        self.assertEqual(self.post("/api/state")[0], 200)  # server still alive

    # -- desktop helpers -------------------------------------------------------------

    def test_browse_uses_folder_picker(self):
        with mock.patch.object(app, "pick_folder", return_value="/chosen/folder") as pick:
            status, payload = self.post("/api/browse", {"kind": "workshop", "current": str(self.workshop)})
        self.assertEqual(status, 200)
        self.assertEqual(payload["path"], "/chosen/folder")
        self.assertEqual(pick.call_args[0][1], str(self.workshop))

    def test_open_folder(self):
        with mock.patch.object(app, "open_in_file_manager") as opener:
            self.assertEqual(self.post("/api/open-folder", {"path": str(self.mod_dir)})[0], 200)
        opener.assert_called_once()
        self.assertEqual(self.post("/api/open-folder", {"path": str(self.mod_dir / "nope")})[0], 400)

    # -- lifetime --------------------------------------------------------------------

    def test_goodbye_beacon_with_token_in_url(self):
        status, _, _ = self.request("POST", f"/api/goodbye?t={self.session.token}", body={}, token=False,
                                    content_type="text/plain")
        self.assertEqual(status, 200)
        self.assertIsNotNone(self.session.goodbye_at)
        status, _, _ = self.request("POST", "/api/goodbye?t=wrong", body={}, token=False)
        self.assertEqual(status, 403)

    def test_quit_rules(self):
        s = self.session
        now = time.monotonic()
        with mock.patch.object(app.time, "monotonic", return_value=now + app.STARTUP_TIMEOUT + 1):
            s.page_loaded = False
            self.assertTrue(s.should_quit())  # window never loaded
        s.seen()
        self.assertFalse(s.should_quit())
        s.goodbye_at = time.monotonic() - app.QUIT_GRACE - 1
        self.assertTrue(s.should_quit())  # window closed
        s.seen()  # page reloaded: goodbye cancelled
        self.assertFalse(s.should_quit())
        with mock.patch.object(app.time, "monotonic", return_value=s.last_seen + app.HEARTBEAT_TIMEOUT + 1):
            self.assertTrue(s.should_quit())  # heartbeat stopped
            with s.work_lock:
                self.assertFalse(s.should_quit())  # never while writing files


class HelperTests(unittest.TestCase):
    def test_full_path(self):
        self.assertIsNone(app.full_path(""))
        self.assertIsNone(app.full_path("  "))
        self.assertIsNone(app.full_path("relative"))
        self.assertIsNone(app.full_path(None))
        self.assertEqual(app.full_path('"/a/b"'), Path("/a/b"))

    def test_find_app_browser_prefers_edge(self):
        with tempfile.TemporaryDirectory() as td:
            edge = Path(td) / "msedge"
            edge.write_text("")
            chrome = Path(td) / "google-chrome"
            chrome.write_text("")

            def which(name):
                return {"msedge": str(edge), "google-chrome": str(chrome)}.get(name)

            with mock.patch.object(app.shutil, "which", which), mock.patch.object(app.sys, "platform", "linux"):
                self.assertEqual(app.find_app_browser(), str(edge))

    def test_open_window_falls_back_to_default_browser(self):
        with mock.patch.object(app, "find_app_browser", return_value=None), \
                mock.patch.object(app.webbrowser, "open") as opener:
            self.assertIsNone(app.open_window("http://127.0.0.1:1/?t=x"))
        opener.assert_called_once()

    def test_open_window_uses_app_mode_with_own_profile(self):
        with mock.patch.object(app, "find_app_browser", return_value="/usr/bin/msedge"), \
                mock.patch.object(app.subprocess, "Popen") as popen:
            profile = app.open_window("http://127.0.0.1:1/?t=x")
        try:
            args = popen.call_args[0][0]
            self.assertIn("--app=http://127.0.0.1:1/?t=x", args)
            self.assertIn(f"--user-data-dir={profile}", args)
        finally:
            import shutil
            shutil.rmtree(profile, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
