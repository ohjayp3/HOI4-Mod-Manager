"""Tests for hoi4_ugc_gui.pyw. Skipped when tkinter or a display is not available."""

import importlib.machinery
import importlib.util
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    import tkinter as tk
    _root = tk.Tk()
    _root.destroy()
    HAVE_TK = True
except Exception:  # no tkinter, or no display
    HAVE_TK = False

if HAVE_TK:
    loader = importlib.machinery.SourceFileLoader("hoi4_ugc_gui", str(ROOT / "hoi4_ugc_gui.pyw"))
    spec = importlib.util.spec_from_loader("hoi4_ugc_gui", loader)
    gui = importlib.util.module_from_spec(spec)
    loader.exec_module(gui)
    import hoi4_ugc as core


@unittest.skipUnless(HAVE_TK, "tkinter or a display is not available")
class GuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workshop = root / "steamapps" / "workshop" / "content" / "394360"
        self.mod_dir = root / "game" / "mod"
        self.workshop.mkdir(parents=True)
        self.mod_dir.mkdir(parents=True)
        self.root = tk.Tk()
        self.root.withdraw()
        self.patches = [
            mock.patch.object(gui.messagebox, "showerror"),
            mock.patch.object(gui.messagebox, "showwarning"),
            mock.patch.object(gui.messagebox, "showinfo"),
        ]
        self.showerror, self.showwarning, self.showinfo = [p.start() for p in self.patches]
        self.apps = []

    def tearDown(self):
        with mock.patch.object(gui.messagebox, "askyesno", return_value=True):
            for app in self.apps:
                try:
                    app._on_close()  # cancels the poll timer, like closing the window
                except tk.TclError:
                    pass  # already closed by the test
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def pump(self, app, timeout=10):
        deadline = time.time() + timeout
        while app.busy and time.time() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.root.update()

    def add_mod(self, wid, descriptor):
        folder = self.workshop / wid
        folder.mkdir()
        (folder / "descriptor.mod").write_text(descriptor, encoding="utf-8")
        return folder

    def app(self, mod_dir=None, threaded=False, workshop=None):
        app = gui.App(self.root, [workshop or self.workshop], mod_dir or self.mod_dir, threaded=threaded)
        self.apps.append(app)
        return app

    def rows(self, app):
        return [(app.tree.item(i, "text"),) + tuple(app.tree.item(i, "values")[:2])
                for i in app.tree.get_children()]

    def enabled(self, button):
        return not button.instate(["disabled"])

    def test_check_fills_table_problems_first(self):
        self.add_mod("1", 'name="Zeta"\n')
        ok = self.add_mod("2", 'name="Alpha"\n')
        (self.mod_dir / "ugc_2.mod").write_text(core.build_ugc_descriptor(ok, "2"), encoding="utf-8")
        app = self.app()
        self.assertFalse(self.enabled(app.update_button))
        app.check()
        self.assertEqual(self.rows(app), [("1", "Zeta", "Missing"), ("2", "Alpha", "OK")])
        self.assertIn("2 mods: 1 OK, 1 missing", app.summary_var.get())
        self.assertTrue(self.enabled(app.update_button))
        self.assertFalse(self.enabled(app.prune_button))  # nothing orphaned

    def test_update_creates_files_and_rechecks(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app()
        app.check()
        app.apply(prune=False)
        self.assertTrue((self.mod_dir / "ugc_1.mod").is_file())
        self.assertEqual(self.rows(app), [("1", "A", "OK")])
        self.assertFalse(self.enabled(app.update_button))
        self.assertIn("create  ugc_1.mod", app.log.get("1.0", "end"))
        self.showwarning.assert_not_called()

    def test_prune_asks_first_and_keeps_backup(self):
        self.add_mod("1", 'name="A"\n')
        gone = self.mod_dir / "ugc_9.mod"
        gone.write_text(f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n', encoding="utf-8")
        app = self.app()
        app.check()
        self.assertTrue(self.enabled(app.prune_button))
        with mock.patch.object(gui.messagebox, "askyesno", return_value=False) as ask:
            app.apply(prune=True)
        self.assertIn("Gone", ask.call_args[0][1])
        self.assertTrue(gone.exists())
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())
        with mock.patch.object(gui.messagebox, "askyesno", return_value=True):
            app.apply(prune=True)
        self.assertFalse(gone.exists())
        self.assertEqual(len(list((self.mod_dir / core.BACKUP_DIR_NAME).rglob("ugc_9.mod.bak"))), 1)

    def test_missing_mod_folder_needs_confirmation(self):
        self.add_mod("1", 'name="A"\n')
        missing = Path(self.tmp.name) / "other" / "mod"
        app = self.app(mod_dir=missing)
        app.check()
        self.assertIn("does not exist yet", app.summary_var.get())
        with mock.patch.object(gui.messagebox, "askyesno", return_value=False):
            app.apply(prune=False)
        self.assertFalse(missing.exists())
        with mock.patch.object(gui.messagebox, "askyesno", return_value=True):
            app.apply(prune=False)
        self.assertTrue((missing / "ugc_1.mod").is_file())

    def test_changing_folders_requires_new_check(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app()
        app.check()
        app.mod_var.set(str(self.mod_dir / "elsewhere"))
        self.assertEqual(app.tree.get_children(), ())
        self.assertFalse(self.enabled(app.update_button))
        app.apply(prune=False)  # ignored: results were cleared
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())

    def test_bad_workshop_folder_shows_message(self):
        app = self.app(workshop=self.workshop / "nope")
        app.check()
        self.showerror.assert_called_once()
        self.assertEqual(app.tree.get_children(), ())

    def test_unexpected_error_is_shown_not_crashed(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app()
        with mock.patch.object(core, "scan", side_effect=RuntimeError("boom")):
            app.check()
        self.showerror.assert_called_once()
        self.assertIn("boom", self.showerror.call_args[0][1])
        self.assertFalse(app.busy)

    def test_failed_write_shows_warning(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app()
        app.check()
        with mock.patch.object(core.os, "replace", side_effect=OSError(28, "No space left on device")):
            app.apply(prune=False)
        self.showwarning.assert_called_once()
        self.assertIn("No space left", app.log.get("1.0", "end"))

    def test_threaded_check_keeps_window_responsive(self):
        for i in range(30):
            self.add_mod(str(1000 + i), f'name="Mod {i}"\n')
        app = self.app(threaded=True)
        app.check()
        self.assertTrue(app.busy)
        self.assertFalse(self.enabled(app.check_button))
        self.pump(app)
        self.assertFalse(app.busy)
        self.assertEqual(len(app.tree.get_children()), 30)
        self.assertTrue(self.enabled(app.check_button))


    # ---- findings from the code review -------------------------------------

    def slow_scan(self, delay=0.3):
        real = core.scan

        def slow(*args, **kwargs):
            time.sleep(delay)
            return real(*args, **kwargs)
        return mock.patch.object(core, "scan", slow)

    def test_folder_change_during_check_discards_old_results(self):
        self.add_mod("1", 'name="A"\n')
        other = Path(self.tmp.name) / "other_mod"
        other.mkdir()
        app = self.app(threaded=True)
        with self.slow_scan():
            app.check()
            self.assertTrue(app.busy)
            app.mod_var.set(str(other))  # e.g. changed from code while the check runs
            self.pump(app)
        self.assertEqual(app.tree.get_children(), ())
        self.assertIn("again", app.summary_var.get())
        self.assertFalse(self.enabled(app.update_button))
        app.apply(prune=False)
        self.assertEqual(list(self.mod_dir.iterdir()), [])
        self.assertEqual(list(other.iterdir()), [])

    def test_folder_change_during_apply_discards_rescan(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app(threaded=True)
        app.check()
        self.pump(app)
        with self.slow_scan():
            app.apply(prune=False)
            app.mod_var.set(str(self.mod_dir / "elsewhere"))
            self.pump(app)
        self.assertEqual(app.tree.get_children(), ())
        self.assertFalse(self.enabled(app.update_button))

    def test_entries_are_locked_while_busy(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app(threaded=True)
        with self.slow_scan():
            app.check()
            for w in (app.workshop_entry, app.mod_entry, app.workshop_browse, app.mod_browse, app.check_button):
                self.assertTrue(w.instate(["disabled"]))
            self.pump(app)
        for w in (app.workshop_entry, app.mod_entry, app.workshop_browse, app.mod_browse, app.check_button):
            self.assertFalse(w.instate(["disabled"]))

    def test_empty_or_relative_folders_are_rejected(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app()
        for value in ("", "   ", "mod", "Documents\\mod"):
            with self.subTest(value=value):
                self.showerror.reset_mock()
                app.mod_var.set(value)
                app.check()
                self.showerror.assert_called_once()
                self.assertEqual(app.tree.get_children(), ())
        app.mod_var.set(str(self.mod_dir))
        app.workshop_var.set("")
        self.showerror.reset_mock()
        app.check()
        self.showerror.assert_called_once()

    def test_error_in_result_handling_does_not_freeze_window(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app(threaded=True)
        with mock.patch.object(app, "_show_results", side_effect=RuntimeError("bad callback")):
            app.check()
            self.pump(app)
        self.showerror.assert_called_once()
        self.assertFalse(app.busy)
        app.check()  # polling must still work
        self.pump(app)
        self.assertFalse(app.busy)
        self.assertEqual(len(app.tree.get_children()), 1)

    def test_second_check_while_busy_is_ignored(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app(threaded=True)
        original = sys.stdout
        with self.slow_scan(0.2):
            app.check()
            app.check()
            self.pump(app)
        self.assertIs(sys.stdout, original)
        self.assertEqual(len(app.tree.get_children()), 1)

    def test_changed_since_check_is_skipped_not_overwritten(self):
        self.add_mod("1", 'name="A"\n')
        self.add_mod("2", 'name="B"\n')
        app = self.app()
        app.check()
        launcher_file = self.mod_dir / "ugc_1.mod"
        launcher_file.write_text('name="Written by the launcher"\npath="x"\n', encoding="utf-8")
        app.apply(prune=False)
        self.assertIn("launcher", launcher_file.read_text(encoding="utf-8"))
        self.assertTrue((self.mod_dir / "ugc_2.mod").exists())
        self.showinfo.assert_called_once()
        self.assertIn("skipped ugc_1.mod", app.log.get("1.0", "end"))
        statuses = {app.tree.item(i, "text"): app.tree.item(i, "values")[1] for i in app.tree.get_children()}
        self.assertEqual(statuses, {"1": "Outdated", "2": "OK"})

    def test_failed_apply_requires_new_check(self):
        self.add_mod("1", 'name="A"\n')
        app = self.app()
        app.check()
        with mock.patch.object(core, "apply", side_effect=RuntimeError("boom")):
            app.apply(prune=False)
        self.showerror.assert_called_once()
        self.assertEqual(app.tree.get_children(), ())
        self.assertFalse(self.enabled(app.update_button))

    def test_autodetected_emptied_libraries_only_for_autodetected_folders(self):
        self.add_mod("1", 'name="A"\n')
        emptied_dir = Path(self.tmp.name) / "Lib2" / "steamapps" / "workshop" / "content" / "394360"
        (self.mod_dir / "ugc_7.mod").write_text(f'name="Old"\npath="{(emptied_dir / "7").as_posix()}"\n',
                                                encoding="utf-8")
        found = core.Discovery([self.workshop], [], [emptied_dir])
        with mock.patch.object(core, "discover", return_value=found):
            app = gui.App(self.root, None, self.mod_dir, threaded=False)
        self.apps.append(app)
        app.check()
        self.assertEqual({app.tree.item(i, "text"): app.tree.item(i, "values")[1]
                          for i in app.tree.get_children()}["7"], "Orphaned")
        other = Path(self.tmp.name) / "manual" / "394360"
        other.mkdir(parents=True)
        app.workshop_var.set(str(other))
        app.check()
        self.assertEqual({app.tree.item(i, "text"): app.tree.item(i, "values")[1]
                          for i in app.tree.get_children()}["7"], "Kept")

    def test_open_mod_folder_error_is_shown(self):
        app = self.app()
        with mock.patch.object(gui.subprocess, "Popen", side_effect=FileNotFoundError("xdg-open")), \
                mock.patch.object(gui.os, "startfile", side_effect=OSError("no"), create=True):
            app._open_mod_folder()
        self.showerror.assert_called_once()

    def test_close_during_check_does_not_ask(self):
        app = self.app()
        app.busy, app.task_kind = True, "check"
        with mock.patch.object(gui.messagebox, "askyesno") as ask:
            app._on_close()
        ask.assert_not_called()

    def test_close_during_apply_asks(self):
        app = self.app()
        app.busy, app.task_kind = True, "apply"
        with mock.patch.object(gui.messagebox, "askyesno", return_value=False) as ask:
            app._on_close()
        ask.assert_called_once()
        self.assertTrue(self.root.winfo_exists())
        app.busy = False


if __name__ == "__main__":
    unittest.main()
