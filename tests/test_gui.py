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

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.root.destroy()
        self.tmp.cleanup()

    def add_mod(self, wid, descriptor):
        folder = self.workshop / wid
        folder.mkdir()
        (folder / "descriptor.mod").write_text(descriptor, encoding="utf-8")
        return folder

    def app(self, mod_dir=None, threaded=False):
        return gui.App(self.root, [self.workshop], mod_dir or self.mod_dir, threaded=threaded)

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
        app = gui.App(self.root, [self.workshop / "nope"], self.mod_dir, threaded=False)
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
        deadline = time.time() + 10
        while app.busy and time.time() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(app.busy)
        self.assertEqual(len(app.tree.get_children()), 30)
        self.assertTrue(self.enabled(app.check_button))


if __name__ == "__main__":
    unittest.main()
