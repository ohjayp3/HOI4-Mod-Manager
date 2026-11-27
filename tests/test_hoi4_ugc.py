import contextlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hoi4_ugc  # noqa: E402


def run_main(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = hoi4_ugc.main(args)
    return code, out.getvalue() + err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workshop = self.root / "steamapps" / "workshop" / "content" / "394360"
        self.mod_dir = self.root / "game" / "mod"
        self.workshop.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def add_mod(self, wid, descriptor, base=None):
        folder = (base or self.workshop) / wid
        folder.mkdir(parents=True)
        data = descriptor if isinstance(descriptor, bytes) else descriptor.encode("utf-8")
        (folder / "descriptor.mod").write_bytes(data)
        return folder

    def statuses(self):
        return {r.workshop_id: r.status for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}

    def args(self, *extra):
        return ["--workshop-dir", str(self.workshop), "--mod-dir", str(self.mod_dir), *extra]


class DescriptorTests(Base):
    def test_descriptor_gets_path_and_remote_id(self):
        folder = self.add_mod("111", 'version="1.0"\nname="Test Mod"\npath="old/path"\n')
        text = hoi4_ugc.build_ugc_descriptor(folder, "111")
        self.assertIn('name="Test Mod"', text)
        self.assertIn('remote_file_id="111"', text)
        self.assertIn(f'path="{folder.as_posix()}"', text)
        self.assertNotIn("old/path", text)

    def test_wrong_remote_id_is_replaced(self):
        folder = self.add_mod("222", 'name="X"\nremote_file_id="999999"\n')
        text = hoi4_ugc.build_ugc_descriptor(folder, "222")
        self.assertEqual(text.count("remote_file_id"), 1)
        self.assertIn('remote_file_id="222"', text)

    def test_replace_path_and_block_contents_are_kept(self):
        desc = 'name="X"\n\treplace_path = "history/states"\npath_x="a"\ntags={\n\tpath="inside"\n\t"Gameplay"\n}\n'
        text = hoi4_ugc.build_ugc_descriptor(self.add_mod("1", desc), "1")
        self.assertIn('replace_path = "history/states"', text)
        self.assertIn('path_x="a"', text)
        self.assertIn('path="inside"', text)
        self.assertEqual(text.count("\npath="), 1)

    def test_single_line_descriptor(self):
        text = hoi4_ugc.build_ugc_descriptor(self.add_mod("1", 'name="X" path="old" version="1"'), "1")
        self.assertIn('name="X"', text)
        self.assertIn('version="1"', text)
        self.assertNotIn('"old"', text)
        text = hoi4_ugc.build_ugc_descriptor(self.add_mod("2", 'path="old" name="Y"\n'), "2")
        self.assertIn('name="Y"', text)
        self.assertNotIn('"old"', text)

    def test_crlf_and_bom_descriptor(self):
        folder = self.add_mod("1", b'\xef\xbb\xbfname="D"\r\npath="x"\r\ntags={\r\n\t"a"\r\n}\r\n')
        text = hoi4_ugc.build_ugc_descriptor(folder, "1")
        self.assertNotIn("\r", text)
        self.assertNotIn("\ufeff", text)
        self.assertTrue(text.startswith('name="D"'))

    def test_cp1252_descriptor_is_decoded_correctly(self):
        folder = self.add_mod("1", 'name="Kaiserreich – Österreich"\n'.encode("cp1252"))
        text = hoi4_ugc.build_ugc_descriptor(folder, "1")
        self.assertIn("Kaiserreich – Österreich", text)

    def test_zip_only_mod_reads_inner_descriptor(self):
        folder = self.workshop / "333"
        folder.mkdir()
        with zipfile.ZipFile(folder / "mod.zip", "w") as zf:
            zf.writestr("descriptor.mod", 'name="Zipped"\nsupported_version="1.14.*"\n')
        text = hoi4_ugc.build_ugc_descriptor(folder, "333")
        self.assertIn('name="Zipped"', text)
        self.assertIn('supported_version="1.14.*"', text)
        self.assertIn(f'archive="{(folder / "mod.zip").as_posix()}"', text)

    def test_zip_without_descriptor_uses_id_as_name(self):
        folder = self.workshop / "334"
        folder.mkdir()
        (folder / "mod.zip").write_bytes(b"not a zip")
        text = hoi4_ugc.build_ugc_descriptor(folder, "334")
        self.assertIn('name="334"', text)
        self.assertIn("archive=", text)

    def test_relative_workshop_dir_writes_absolute_path(self):
        self.add_mod("1", 'name="A"\n')
        cwd = os.getcwd()
        os.chdir(self.workshop.parent)
        try:
            code, _ = run_main(["--workshop-dir", "394360", "--mod-dir", str(self.mod_dir)])
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0)
        text = (self.mod_dir / "ugc_1.mod").read_text(encoding="utf-8")
        self.assertIn(f'path="{(self.workshop / "1").as_posix()}"', text)

    def test_windows_paths_use_forward_slashes(self):
        self.assertEqual(PureWindowsPath(r"D:\SteamLibrary\steamapps").as_posix(), "D:/SteamLibrary/steamapps")


class StatusTests(Base):
    def test_sync_creates_then_reports_ok(self):
        self.add_mod("444", 'name="Alpha"\n')
        self.assertEqual(run_main(self.args("--check"))[0], 1)
        self.assertEqual(run_main(self.args())[0], 0)
        self.assertEqual(self.statuses(), {"444": "ok"})
        self.assertEqual(run_main(self.args("--check"))[0], 0)

    def test_outdated_detected(self):
        self.add_mod("555", 'name="Beta"\n')
        self.mod_dir.mkdir(parents=True)
        (self.mod_dir / "ugc_555.mod").write_text('name="Beta"\npath="wrong"\n', encoding="utf-8")
        self.assertEqual(self.statuses()["555"], "outdated")

    def test_formatting_differences_are_not_outdated(self):
        folder = self.add_mod("1", 'name="A"\nversion="2"\ntags={\n\t"x"\n}\n')
        self.mod_dir.mkdir(parents=True)
        launcher_style = (
            f'version="2"\r\ntags={{ "x" }}\r\nname="A"\r\nremote_file_id="1"\r\npath="{folder.as_posix()}/"\r\n'
        )
        (self.mod_dir / "ugc_1.mod").write_bytes(b"\xef\xbb\xbf" + launcher_style.encode("utf-8"))
        self.assertEqual(self.statuses()["1"], "ok")

    def test_good_utf8_ugc_not_overwritten_by_cp1252_descriptor(self):
        folder = self.add_mod("2", 'name="Kaiserreich – Österreich"\n'.encode("cp1252"))
        self.mod_dir.mkdir(parents=True)
        good = f'name="Kaiserreich – Österreich"\nremote_file_id="2"\npath="{folder.as_posix()}"\n'
        (self.mod_dir / "ugc_2.mod").write_text(good, encoding="utf-8")
        self.assertEqual(self.statuses()["2"], "ok")

    def test_directory_named_like_ugc_file_does_not_crash(self):
        self.add_mod("1", 'name="A"\n')
        (self.mod_dir / "ugc_5.mod").mkdir(parents=True)
        (self.mod_dir / "ugc_1.mod").mkdir()
        statuses = self.statuses()
        self.assertEqual(statuses, {"1": "error"})

    def test_non_ascii_digits_ignored(self):
        (self.workshop / "١٢٣").mkdir()
        (self.workshop / "²").mkdir()
        self.assertEqual(self.statuses(), {})

    def test_unreadable_descriptor_is_reported_not_crash(self):
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("permissions are not enforced for root")
        folder = self.add_mod("6", 'name="A"\n')
        os.chmod(folder / "descriptor.mod", 0)
        try:
            self.assertEqual(self.statuses()["6"], "error")
        finally:
            os.chmod(folder / "descriptor.mod", 0o644)


class PruneTests(Base):
    def test_prunes_only_when_target_is_gone(self):
        self.add_mod("1", 'name="Here"\n')
        other_lib = self.root / "lib2" / "steamapps" / "workshop" / "content" / "394360"
        other = self.add_mod("3", 'name="Other library"\n', base=other_lib)
        local = self.root / "game" / "mod" / "my_local_mod"
        local.mkdir(parents=True)
        (self.mod_dir / "ugc_3.mod").write_text(hoi4_ugc.build_ugc_descriptor(other, "3"), encoding="utf-8")
        (self.mod_dir / "ugc_7.mod").write_text('name="Local"\npath="mod/my_local_mod"\n', encoding="utf-8")
        (self.mod_dir / "ugc_8.mod").write_text('name="No path"\n', encoding="utf-8")
        (self.mod_dir / "ugc_9.mod").write_text(
            f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n', encoding="utf-8")

        statuses = self.statuses()
        self.assertEqual(statuses["3"], "kept")
        self.assertEqual(statuses["7"], "kept")
        self.assertEqual(statuses["8"], "kept")
        self.assertEqual(statuses["9"], "orphan")

        self.assertEqual(run_main(self.args("--prune"))[0], 0)
        self.assertTrue((self.mod_dir / "ugc_3.mod").exists())
        self.assertTrue((self.mod_dir / "ugc_7.mod").exists())
        self.assertTrue((self.mod_dir / "ugc_8.mod").exists())
        self.assertFalse((self.mod_dir / "ugc_9.mod").exists())

    def test_dry_run_writes_and_deletes_nothing(self):
        self.add_mod("1", 'name="A"\n')
        self.mod_dir.mkdir(parents=True)
        orphan = self.mod_dir / "ugc_9.mod"
        orphan.write_text('name="Gone"\npath="/nonexistent/folder/9"\n', encoding="utf-8")
        code, output = run_main(self.args("--prune", "--dry-run"))
        self.assertEqual(code, 0)
        self.assertIn("create  ugc_1.mod", output)
        self.assertIn("remove  ugc_9.mod", output)
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())
        self.assertTrue(orphan.exists())


class LocationTests(unittest.TestCase):
    def test_new_library_folders_format(self):
        vdf = (
            '"libraryfolders"\n{\n "0"\n {\n  "path"  "C:\\\\Program Files (x86)\\\\Steam"\n'
            '  "apps"\n  {\n   "394360"  "12345678"\n  }\n }\n'
            ' "1"\n {\n  "path"  "D:\\\\SteamLibrary"\n }\n}\n'
        )
        self.assertEqual(
            hoi4_ugc.parse_library_folders(vdf),
            [Path("C:\\Program Files (x86)\\Steam"), Path("D:\\SteamLibrary")],
        )

    def test_old_library_folders_format(self):
        vdf = (
            '"LibraryFolders"\n{\n\t"TimeNextStatsReport"\t\t"1"\n\t"ContentStatsID"\t\t"-1"\n'
            '\t"1"\t\t"D:\\\\SteamLibrary"\n\t"2"\t\t"/mnt/games/steam"\n}\n'
        )
        self.assertEqual(
            hoi4_ugc.parse_library_folders(vdf),
            [Path("D:\\SteamLibrary"), Path("/mnt/games/steam")],
        )

    def test_workshop_dirs_found_via_old_vdf(self):
        with tempfile.TemporaryDirectory() as td:
            steam = Path(td) / "Steam"
            lib = Path(td) / "Lib2"
            (steam / "steamapps").mkdir(parents=True)
            (lib / "steamapps" / "workshop" / "content" / "394360").mkdir(parents=True)
            vdf = f'"LibraryFolders"\n{{\n\t"1"\t\t"{lib.as_posix()}"\n}}\n'
            (steam / "steamapps" / "libraryfolders.vdf").write_text(vdf, encoding="utf-8")
            found = hoi4_ugc.find_workshop_dirs([steam])
            self.assertEqual(found, [lib / "steamapps" / "workshop" / "content" / "394360"])

    def test_default_mod_dir_linux(self):
        if not sys.platform.startswith("linux"):
            self.skipTest("linux only")
        self.assertEqual(
            hoi4_ugc.default_mod_dir(),
            Path.home() / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV" / "mod",
        )


if __name__ == "__main__":
    unittest.main()
