import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/fake_api.py

import hoi4_ugc  # noqa: E402
from fake_api import FakeApi, steam_reply  # noqa: E402
from launcher_db import make_launcher_db  # noqa: E402


def run_main(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = hoi4_ugc.main(args)
        except SystemExit as exc:  # argparse errors
            code = exc.code
    return code, out.getvalue() + err.getvalue()


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return func(*args, **kwargs)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workshop = self.root / "steamapps" / "workshop" / "content" / "394360"
        self.mod_dir = self.root / "game" / "mod"
        self.workshop.mkdir(parents=True)
        self.mod_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def add_mod(self, wid, descriptor, base=None):
        folder = (base or self.workshop) / wid
        folder.mkdir(parents=True)
        data = descriptor if isinstance(descriptor, bytes) else descriptor.encode("utf-8")
        (folder / "descriptor.mod").write_bytes(data)
        return folder

    def write_ugc(self, wid, text):
        path = self.mod_dir / f"ugc_{wid}.mod"
        path.write_text(text, encoding="utf-8")
        return path

    def scan(self):
        return {r.workshop_id: r for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}

    def statuses(self):
        return {wid: r.status for wid, r in self.scan().items()}

    def args(self, *extra):
        return ["--workshop-dir", str(self.workshop), "--mod-dir", str(self.mod_dir), *extra]

    def backups(self):
        return sorted(p.name for p in (self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).rglob("*.bak"))


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

class ParserTests(unittest.TestCase):
    def pairs(self, text):
        pairs, problems = hoi4_ugc.parse_pairs(text)
        return [(p.key, p.value) for p in pairs], problems

    def test_basic_and_blocks(self):
        pairs, problems = self.pairs('name="A"\ntags={\n\t"x"\n}\nversion=1\n')
        self.assertEqual(pairs, [("name", "A"), ("tags", None), ("version", "1")])
        self.assertEqual(problems, [])

    def test_escaped_quotes(self):
        pairs, problems = self.pairs('name="Mod \\"Ed\\" X"\npath="old"\n')
        self.assertEqual(pairs, [("name", 'Mod "Ed" X'), ("path", "old")])
        self.assertEqual(problems, [])

    def test_backslashes_in_paths_are_kept(self):
        pairs, _ = self.pairs('path="C:\\Users\\me\\mod"\n')
        self.assertEqual(pairs, [("path", "C:\\Users\\me\\mod")])

    def test_value_on_next_line(self):
        self.assertEqual(self.pairs('path =\n  "old"\nname="N"')[0], [("path", "old"), ("name", "N")])

    def test_equals_and_hash_inside_strings(self):
        pairs, problems = self.pairs('name = "a = b # c"\n# comment with " and {\nversion="1"')
        self.assertEqual(pairs, [("name", "a = b # c"), ("version", "1")])
        self.assertEqual(problems, [])

    def test_multiline_string(self):
        self.assertEqual(self.pairs('name="line1\nline2"\n')[0], [("name", "line1\nline2")])

    def test_unclosed_block_is_reported(self):
        pairs, problems = self.pairs('name="N"\ntags={ "a"\npath="old"\n')
        self.assertEqual(pairs, [("name", "N")])
        self.assertTrue(any("never closed" in p for p in problems))

    def test_unquoted_value_with_space_is_reported(self):
        pairs, problems = self.pairs("name=N\npath=mod/My Mod\n")
        self.assertEqual(pairs, [("name", "N"), ("path", "mod/My")])
        self.assertTrue(problems)

    def test_unclosed_quote_is_reported_and_repaired(self):
        pairs, problems = self.pairs('name="N"\nversion="1\n')
        self.assertEqual(pairs, [("name", "N"), ("version", "1")])
        self.assertTrue(any("closing quote" in p for p in problems))

    def test_unclosed_quote_does_not_swallow_next_lines(self):
        pairs, problems = self.pairs('name="Foo\npath="x"\nversion="1"\n')
        self.assertEqual(pairs, [("name", "Foo"), ("path", "x"), ("version", "1")])
        self.assertTrue(problems)

    def test_value_ending_in_backslash(self):
        # picture="thumb\"  - the backslash eats the closing quote
        pairs, problems = self.pairs('picture="thumb\\"\nversion="1"\nsupported_version="1.14.*"\n')
        self.assertEqual([k for k, _ in pairs], ["picture", "version", "supported_version"])
        self.assertEqual(pairs[0][1], "thumb")

    def test_legit_multiline_string_is_not_treated_as_broken(self):
        pairs, problems = self.pairs('name="A"\ndescription="first line\nsecond line"\n')
        self.assertEqual(pairs[1], ("description", "first line\nsecond line"))
        self.assertEqual(problems, [])

    def test_utf16_with_and_without_bom(self):
        text = 'name="Notepad Mod"\n'
        self.assertEqual(hoi4_ugc.decode(text.encode("utf-16")), text)
        self.assertEqual(hoi4_ugc.decode(text.encode("utf-16-le")), text)
        self.assertEqual(hoi4_ugc.decode(text.encode("utf-16-be")), text)

    def test_cp1252_and_utf8_bom(self):
        self.assertEqual(hoi4_ugc.decode("Ö".encode("cp1252")), "Ö")
        self.assertEqual(hoi4_ugc.decode(b"\xef\xbb\xbfa\r\nb"), "a\nb")


# --------------------------------------------------------------------------
# Descriptor generation
# --------------------------------------------------------------------------

class DescriptorTests(Base):
    def build(self, wid, desc):
        return hoi4_ugc.build_ugc_descriptor(self.add_mod(wid, desc), wid)

    def location_values(self, text):
        return [p.value for p in hoi4_ugc.parse_pairs(text)[0] if p.key.lower() in ("path", "archive")]

    def test_descriptor_gets_path_and_remote_id(self):
        text = self.build("111", 'version="1.0"\nname="Test Mod"\npath="old/path"\n')
        self.assertIn('name="Test Mod"', text)
        self.assertIn('remote_file_id="111"', text)
        self.assertEqual(self.location_values(text), [(self.workshop / "111").as_posix()])

    def test_wrong_remote_id_is_replaced(self):
        text = self.build("222", 'name="X"\nremote_file_id="999999"\n')
        self.assertEqual(hoi4_ugc.parse_descriptor(text)["remote_file_id"], "222")
        self.assertEqual(text.count("remote_file_id"), 1)

    def test_replace_path_and_block_contents_are_kept(self):
        desc = 'name="X"\n\treplace_path = "history/states"\npath_x="a"\ntags={\n\tpath="inside"\n\t"Gameplay"\n}\n'
        text = self.build("1", desc)
        self.assertIn('replace_path="history/states"', text)
        self.assertIn('path_x="a"', text)
        self.assertIn('path="inside"', text)
        self.assertEqual(len(self.location_values(text)), 1)

    def test_single_line_descriptor(self):
        text = self.build("1", 'name="X" path="old" version="1"')
        self.assertEqual(hoi4_ugc.parse_descriptor(text)["version"], "1")
        self.assertNotIn('"old"', text)
        text = self.build("2", 'path="old" name="Y"\n')
        self.assertEqual(hoi4_ugc.parse_descriptor(text)["name"], "Y")
        self.assertNotIn('"old"', text)

    def test_escaped_quote_does_not_leave_stale_path(self):
        text = self.build("1", 'name="Mod \\"Ed"\npath="old/place"\nversion="1"\n')
        self.assertEqual(self.location_values(text), [(self.workshop / "1").as_posix()])
        self.assertEqual(hoi4_ugc.parse_descriptor(text)["name"], 'Mod "Ed')

    def test_malformed_descriptors_give_exactly_one_path(self):
        cases = {
            "1": 'name="N"\ntags={ "a"\npath="old"\n',      # unclosed block
            "2": 'name="N"\npath =\n"old"\n',                # value on next line
            "3": 'name="N"\npath=mod/My Mod\n',              # unquoted value with a space
            "4": 'name="N"\nversion="1\npath="old"\n',       # unclosed quote
        }
        for wid, desc in cases.items():
            with self.subTest(wid=wid):
                text = self.build(wid, desc)
                self.assertEqual(self.location_values(text), [(self.workshop / wid).as_posix()])
                self.assertEqual(hoi4_ugc.parse_pairs(text)[1], [], text)

    def test_malformed_descriptor_is_noted_in_report(self):
        self.add_mod("1", 'name="N"\ntags={ "a"\n')
        r = self.scan()["1"]
        self.assertTrue(r.problems)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            hoi4_ugc.print_report([r])
        self.assertIn("malformed", out.getvalue())

    def test_utf16_descriptor(self):
        text = self.build("1", 'name="Notepad Mod"\npath="old/x"\n'.encode("utf-16"))
        self.assertEqual(hoi4_ugc.parse_descriptor(text)["name"], "Notepad Mod")
        self.assertEqual(len(self.location_values(text)), 1)

    def test_crlf_and_bom_descriptor(self):
        text = self.build("1", b'\xef\xbb\xbfname="D"\r\npath="x"\r\ntags={\r\n\t"a"\r\n}\r\n')
        self.assertNotIn("\r", text)
        self.assertNotIn("\ufeff", text)
        self.assertTrue(text.startswith('name="D"'))

    def test_cp1252_descriptor_is_decoded_correctly(self):
        text = self.build("1", 'name="Kaiserreich – Österreich"\n'.encode("cp1252"))
        self.assertIn("Kaiserreich – Österreich", text)

    def test_swallowed_lines_produce_one_clean_path(self):
        text = self.build("1", 'name="Foo\npath="x"\nversion="1"\n')
        self.assertEqual(self.location_values(text), [(self.workshop / "1").as_posix()])
        self.assertEqual([ln for ln in text.splitlines() if ln.lstrip().startswith("path")],
                         [f'path="{(self.workshop / "1").as_posix()}"'])
        self.assertEqual(hoi4_ugc.parse_descriptor(text)["version"], "1")
        self.assertNotIn("\n", hoi4_ugc.parse_descriptor(text)["name"])

    def test_blank_name_is_replaced_once(self):
        for desc in ('name=""\nversion="1"\n', 'name="  "\n', 'name={ "x" }\n'):
            with self.subTest(desc=desc):
                wid = str(abs(hash(desc)) % 100000)
                text = self.build(wid, desc)
                self.assertEqual(text.count("name="), 1, text)
                self.assertEqual(hoi4_ugc.parse_descriptor(text)["name"], wid)

    def test_unreadable_zip_entries_do_not_crash(self):
        import zlib
        for i, exc in enumerate((RuntimeError("encrypted"), NotImplementedError("deflate64"),
                                 zlib.error("corrupt"))):
            with self.subTest(exc=type(exc).__name__):
                folder = self.workshop / str(500 + i)
                folder.mkdir()
                with zipfile.ZipFile(folder / "mod.zip", "w") as zf:
                    zf.writestr("descriptor.mod", 'name="Z"\n')
                with mock.patch.object(zipfile.ZipFile, "read", side_effect=exc):
                    text = hoi4_ugc.build_ugc_descriptor(folder, str(500 + i))
                self.assertIn(f'name="{500 + i}"', text)
                self.assertIn("archive=", text)

    def test_missing_name_gets_id(self):
        self.assertEqual(hoi4_ugc.parse_descriptor(self.build("7", 'version="1"\n'))["name"], "7")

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

    def test_descriptor_with_another_name_is_used_when_it_is_the_only_mod_file(self):
        folder = self.workshop / "3140102724"
        folder.mkdir()
        (folder / "common").mkdir()
        (folder / "events").mkdir()
        (folder / "._Playable_nonhist.mod").write_bytes(b"\0\0")  # a hidden sidecar file is ignored
        (folder / "Playable_nonhist.mod").write_text('name="Playable"\nsupported_version="1.17.*"\n', encoding="utf-8")
        (folder / "thumbnail.png").write_bytes(b"x")
        text = hoi4_ugc.build_ugc_descriptor(folder, "3140102724")
        self.assertIn('name="Playable"', text)
        self.assertIn('supported_version="1.17.*"', text)
        self.assertEqual(self.location_values(text), [folder.as_posix()])
        status = {r.workshop_id: r for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}["3140102724"]
        self.assertEqual((status.status, status.name), ("missing", "Playable"))  # not "broken"
        self.assertIsNone(hoi4_ugc.mod_files(folder).error)

    def test_old_layout_with_the_content_in_a_subfolder_is_not_guessed(self):
        folder = self.workshop / "3140102726"
        (folder / "Old" / "common").mkdir(parents=True)
        (folder / "Old.mod").write_text('name="Old"\npath="mod/Old"\n', encoding="utf-8")
        self.assertIsNone(hoi4_ugc.build_ugc_descriptor(folder, "3140102726"))  # the files are one level down
        self.assertEqual(self.scan()["3140102726"].status, "broken")
        self.assertFalse((self.mod_dir / "ugc_3140102726.mod").exists())

    def test_a_huge_other_mod_file_is_not_read(self):
        folder = self.workshop / "3140102727"
        (folder / "common").mkdir(parents=True)
        (folder / "Big.mod").write_bytes(b"#" * (hoi4_ugc.MAX_DESCRIPTOR_BYTES + 1))
        self.assertIsNone(hoi4_ugc.only_mod_file(folder))

    def test_two_other_mod_files_are_too_ambiguous_to_pick_one(self):
        folder = self.workshop / "3140102725"
        folder.mkdir()
        (folder / "common").mkdir()
        (folder / "a.mod").write_text('name="A"\n', encoding="utf-8")
        (folder / "b.mod").write_text('name="B"\n', encoding="utf-8")
        self.assertIsNone(hoi4_ugc.build_ugc_descriptor(folder, "3140102725"))
        status = {r.workshop_id: r for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}["3140102725"]
        self.assertEqual(status.status, "broken")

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


# --------------------------------------------------------------------------
# Status detection
# --------------------------------------------------------------------------

class StatusTests(Base):
    def test_sync_creates_then_reports_ok(self):
        self.add_mod("444", 'name="Alpha"\n')
        self.assertEqual(run_main(self.args("--check"))[0], hoi4_ugc.EXIT_ATTENTION)
        self.assertEqual(run_main(self.args())[0], hoi4_ugc.EXIT_OK)
        self.assertEqual(self.statuses(), {"444": "ok"})
        self.assertEqual(run_main(self.args("--check"))[0], hoi4_ugc.EXIT_OK)

    def test_outdated_detected(self):
        self.add_mod("555", 'name="Beta"\n')
        self.write_ugc("555", 'name="Beta"\npath="wrong"\n')
        self.assertEqual(self.statuses()["555"], "outdated")

    def test_mod_update_changing_other_keys_is_outdated(self):
        folder = self.add_mod("1", 'name="A"\nversion="1"\n')
        self.write_ugc("1", hoi4_ugc.build_ugc_descriptor(folder, "1"))
        self.assertEqual(self.statuses()["1"], "ok")
        updates = [
            'name="A"\nversion="1"\nreplace_path="history/states"\n',
            'name="A"\nversion="1"\ndependencies={ "Other" }\n',
            'name="A"\nversion="1"\ntags={ "Graphics" }\n',
            'name="A"\nversion="1"\npicture="thumb.png"\n',
        ]
        for desc in updates:
            with self.subTest(desc=desc):
                (folder / "descriptor.mod").write_text(desc, encoding="utf-8")
                self.assertEqual(self.statuses()["1"], "outdated")

    def test_extra_replace_path_is_outdated(self):
        folder = self.add_mod("1", 'name="A"\nreplace_path="x"\n')
        self.write_ugc("1", hoi4_ugc.build_ugc_descriptor(folder, "1"))
        (folder / "descriptor.mod").write_text('name="A"\nreplace_path="x"\nreplace_path="y"\n', encoding="utf-8")
        self.assertEqual(self.statuses()["1"], "outdated")

    def test_formatting_differences_are_not_outdated(self):
        folder = self.add_mod("1", 'name="A"\nversion="2"\ntags={\n\t"x"\n}\n# comment\n')
        launcher_style = (
            f'version="2"\r\ntags={{ "x" }}\r\nname="A"\r\nremote_file_id="1"\r\npath="{folder.as_posix()}/"\r\n'
        )
        (self.mod_dir / "ugc_1.mod").write_bytes(b"\xef\xbb\xbf" + launcher_style.encode("utf-8"))
        self.assertEqual(self.statuses()["1"], "ok")

    def test_good_utf8_ugc_not_overwritten_by_cp1252_descriptor(self):
        folder = self.add_mod("2", 'name="Kaiserreich – Österreich"\n'.encode("cp1252"))
        self.write_ugc("2", f'name="Kaiserreich – Österreich"\nremote_file_id="2"\npath="{folder.as_posix()}"\n')
        self.assertEqual(self.statuses()["2"], "ok")

    def test_directory_named_like_ugc_file_does_not_crash(self):
        self.add_mod("1", 'name="A"\n')
        (self.mod_dir / "ugc_5.mod").mkdir()
        (self.mod_dir / "ugc_1.mod").mkdir()
        self.assertEqual(self.statuses(), {"1": "error"})

    def test_non_ascii_digits_ignored(self):
        (self.workshop / "١٢٣").mkdir()
        (self.workshop / "²").mkdir()
        self.assertEqual(self.statuses(), {})

    def test_unreadable_descriptor_is_reported_not_crash(self):
        self.add_mod("6", 'name="A"\n')
        real = hoi4_ugc.read_text

        def fake(path):
            if path.name == "descriptor.mod":
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)

        with mock.patch.object(hoi4_ugc, "read_text", fake):
            r = self.scan()["6"]
        self.assertEqual(r.status, "error")
        self.assertIn("Permission denied", r.detail)

    def test_unexpected_error_in_one_mod_is_reported_for_that_mod(self):
        self.add_mod("1", 'name="A"\n')
        self.add_mod("2", 'name="B"\n')
        real = hoi4_ugc.build_descriptor

        def fake(folder, wid):
            if wid == "1":
                raise ValueError("something odd")
            return real(folder, wid)

        with mock.patch.object(hoi4_ugc, "build_descriptor", fake):
            statuses = self.scan()
        self.assertEqual(statuses["1"].status, "error")
        self.assertIn("ValueError", statuses["1"].detail)
        self.assertEqual(statuses["2"].status, "missing")

    def test_summary_line(self):
        self.add_mod("1", 'name="A"\n')
        self.write_ugc("9", f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n')
        line = hoi4_ugc.summary_line(list(self.scan().values()))
        self.assertEqual(line, "Summary: 0 OK, 1 missing, 1 orphaned (removed by P / --prune)")


# --------------------------------------------------------------------------
# Prune safety and backups
# --------------------------------------------------------------------------

class PruneTests(Base):
    def test_prunes_only_gone_mods_in_scanned_folders(self):
        self.add_mod("1", 'name="Here"\n')
        other_lib = self.root / "lib2" / "steamapps" / "workshop" / "content" / "394360"
        other = self.add_mod("3", 'name="Other library"\n', base=other_lib)
        (self.root / "game" / "mod" / "my_local_mod").mkdir()
        self.write_ugc("3", hoi4_ugc.build_ugc_descriptor(other, "3"))
        self.write_ugc("7", 'name="Local"\npath="mod/my_local_mod"\n')
        self.write_ugc("8", 'name="No path"\n')
        self.write_ugc("9", f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n')
        self.write_ugc("10", f'name="Gone zip"\narchive="{(self.workshop / "10" / "a.zip").as_posix()}"\n')

        statuses = self.statuses()
        self.assertEqual(statuses["3"], "kept")
        self.assertEqual(statuses["7"], "kept")
        self.assertEqual(statuses["8"], "kept")
        self.assertEqual(statuses["9"], "orphan")
        self.assertEqual(statuses["10"], "orphan")

        self.assertEqual(run_main(self.args("--prune"))[0], 0)
        for wid in ("3", "7", "8"):
            self.assertTrue((self.mod_dir / f"ugc_{wid}.mod").exists(), wid)
        self.assertFalse((self.mod_dir / "ugc_9.mod").exists())
        self.assertFalse((self.mod_dir / "ugc_10.mod").exists())
        self.assertEqual(self.backups(), ["ugc_10.mod.bak", "ugc_9.mod.bak"])

    def test_unplugged_library_is_never_pruned(self):
        steam = self.root / "Steam"
        (steam / "steamapps").mkdir(parents=True)
        local_ws = steam / "steamapps" / "workshop" / "content" / "394360"
        self.add_mod("1", 'name="On C"\n', base=local_ws)
        usb = self.root / "USBDRIVE"  # listed in Steam's library list but not plugged in
        vdf = f'"libraryfolders"\n{{\n "0" {{ "path" "{steam.as_posix()}" }}\n "1" {{ "path" "{usb.as_posix()}" }}\n}}\n'
        (steam / "steamapps" / "libraryfolders.vdf").write_text(vdf, encoding="utf-8")
        usb_mod = usb / "steamapps" / "workshop" / "content" / "394360" / "2"
        self.write_ugc("2", f'name="On USB"\nremote_file_id="2"\npath="{usb_mod.as_posix()}"\n')

        code, output = run_main(["--steam-dir", str(steam), "--mod-dir", str(self.mod_dir), "--prune"])
        self.assertEqual(code, 0)
        self.assertTrue((self.mod_dir / "ugc_2.mod").exists())
        self.assertIn("Steam library not reachable", output)
        self.assertIn(str(usb), output)

    def test_emptied_library_orphans_can_be_pruned(self):
        steam = self.root / "Steam"
        (steam / "steamapps").mkdir(parents=True)
        local_ws = steam / "steamapps" / "workshop" / "content" / "394360"
        self.add_mod("1", 'name="On C"\n', base=local_ws)
        lib2 = self.root / "Lib2"
        (lib2 / "steamapps").mkdir(parents=True)  # connected, but its HOI4 workshop folder is gone
        vdf = f'"libraryfolders"\n{{\n "0" {{ "path" "{steam.as_posix()}" }}\n "1" {{ "path" "{lib2.as_posix()}" }}\n}}\n'
        (steam / "steamapps" / "libraryfolders.vdf").write_text(vdf, encoding="utf-8")
        gone = lib2 / "steamapps" / "workshop" / "content" / "394360" / "2"
        self.write_ugc("2", f'name="Gone"\npath="{gone.as_posix()}"\n')
        code, output = run_main(["--steam-dir", str(steam), "--mod-dir", str(self.mod_dir), "--prune"])
        self.assertEqual(code, 0)
        self.assertFalse((self.mod_dir / "ugc_2.mod").exists())
        self.assertNotIn("not reachable", output)

    def test_backups_from_runs_in_the_same_second_are_all_kept(self):
        folder = self.add_mod("1", 'name="v1"\n')
        self.write_ugc("1", 'name="ORIGINAL"\npath="x"\n')
        with mock.patch.object(hoi4_ugc.time, "strftime", return_value="20260101-000000"):
            run_main(self.args())
            (folder / "descriptor.mod").write_text('name="v2"\n', encoding="utf-8")
            run_main(self.args())
        contents = [p.read_text(encoding="utf-8")
                    for p in (self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).rglob("*.bak")]
        self.assertEqual(len(contents), 2)
        self.assertTrue(any("ORIGINAL" in c for c in contents))
        self.assertTrue(any('name="v1"' in c for c in contents))

    def test_backup_never_overwrites_within_a_folder(self):
        src = self.write_ugc("1", "first")
        b = hoi4_ugc.Backup(self.mod_dir, dry_run=False)
        b.copy(src)
        src.write_text("second", encoding="utf-8")
        b.copy(src)
        names = sorted(p.name for p in b.dir.iterdir())
        self.assertEqual(names, ["ugc_1.mod.2.bak", "ugc_1.mod.bak"])

    def test_interrupted_write_leaves_no_tmp_file(self):
        target = self.mod_dir / "ugc_1.mod"
        with mock.patch.object(hoi4_ugc.os, "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                hoi4_ugc._write_atomic(target, "x")
        self.assertEqual(list(self.mod_dir.iterdir()), [])

    def test_other_files_in_mod_folder_are_never_touched(self):
        self.add_mod("1", 'name="A"\n')
        for name in ("ugc_abc.mod", "my_mod.mod", "ugc_12.txt", "ugc_.mod"):
            (self.mod_dir / name).write_text('path="/nonexistent"\n', encoding="utf-8")
        run_main(self.args("--prune"))
        for name in ("ugc_abc.mod", "my_mod.mod", "ugc_12.txt", "ugc_.mod"):
            self.assertTrue((self.mod_dir / name).exists(), name)

    def test_exists_error_keeps_file(self):
        self.add_mod("1", 'name="A"\n')
        gone = self.workshop / "9"
        self.write_ugc("9", f'name="Gone"\npath="{gone.as_posix()}"\n')
        real_exists = Path.exists

        def fake_exists(self_path):
            if self_path == gone:
                raise PermissionError(13, "Permission denied")
            return real_exists(self_path)

        with mock.patch.object(Path, "exists", fake_exists):
            r = self.scan()["9"]
        self.assertEqual(r.status, "kept")
        self.assertIn("could not check", r.detail)

    def test_dry_run_writes_and_deletes_nothing(self):
        self.add_mod("1", 'name="A"\n')
        orphan = self.write_ugc("9", f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n')
        code, output = run_main(self.args("--prune", "--dry-run"))
        self.assertEqual(code, 0)
        self.assertIn("create  ugc_1.mod", output)
        self.assertIn("remove  ugc_9.mod", output)
        self.assertFalse((self.mod_dir / "ugc_1.mod").exists())
        self.assertTrue(orphan.exists())
        self.assertFalse((self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).exists())

    def test_update_keeps_backup_and_shows_location_change(self):
        self.add_mod("1", 'name="A"\n')
        self.write_ugc("1", 'name="A"\nremote_file_id="1"\npath="D:/dev/my_copy"\n')
        code, output = run_main(self.args())
        self.assertEqual(code, 0)
        self.assertIn("D:/dev/my_copy", output)
        self.assertEqual(self.backups(), ["ugc_1.mod.bak"])
        backup = next((self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).rglob("*.bak"))
        self.assertIn("D:/dev/my_copy", backup.read_text(encoding="utf-8"))
        self.assertEqual(self.statuses()["1"], "ok")

    def test_file_appearing_after_scan_is_backed_up_before_overwrite(self):
        self.add_mod("1", 'name="A"\n')
        results = hoi4_ugc.scan([self.workshop], self.mod_dir)
        self.assertEqual(results[0].status, "missing")
        self.write_ugc("1", 'name="Made by the launcher meanwhile"\n')
        quiet(hoi4_ugc.apply, results, self.mod_dir, prune=False, dry_run=False)
        backup = next((self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).rglob("ugc_1.mod.bak"))
        self.assertIn("launcher meanwhile", backup.read_text(encoding="utf-8"))

    def test_failed_write_keeps_old_file_intact(self):
        self.add_mod("1", 'name="A"\n')
        original = 'name="A"\npath="old"\n'
        ugc = self.write_ugc("1", original)

        def broken_replace(src, dst):
            raise OSError(28, "No space left on device")

        with mock.patch.object(hoi4_ugc.os, "replace", broken_replace):
            code, output = run_main(self.args())
        self.assertEqual(code, hoi4_ugc.EXIT_ATTENTION)
        self.assertIn("FAILED", output)
        self.assertEqual(ugc.read_text(encoding="utf-8"), original)
        self.assertEqual(list(self.mod_dir.glob("*.tmp")), [])

    def test_backup_failure_skips_the_change(self):
        self.add_mod("1", 'name="A"\n')
        original = 'name="A"\npath="old"\n'
        ugc = self.write_ugc("1", original)
        with mock.patch.object(hoi4_ugc.shutil, "copy2", side_effect=OSError("disk full")):
            code, _ = run_main(self.args())
        self.assertEqual(code, hoi4_ugc.EXIT_ATTENTION)
        self.assertEqual(ugc.read_text(encoding="utf-8"), original)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------

class CliTests(Base):
    def test_check_cannot_be_combined_with_changes(self):
        for extra in ("--prune", "--dry-run", "--create-mod-dir"):
            with self.subTest(extra=extra):
                code, output = run_main(self.args("--check", extra))
                self.assertEqual(code, hoi4_ugc.EXIT_USAGE)
                self.assertIn("cannot be combined", output)

    def test_unknown_option_is_usage_error(self):
        self.assertEqual(run_main(self.args("--nonsense"))[0], hoi4_ugc.EXIT_USAGE)

    def test_no_workshop_folder(self):
        code, _ = run_main(["--workshop-dir", str(self.root / "nope"), "--mod-dir", str(self.mod_dir)])
        self.assertEqual(code, hoi4_ugc.EXIT_NO_WORKSHOP)

    def test_missing_mod_dir_is_not_created_silently(self):
        self.add_mod("1", 'name="A"\n')
        missing = self.root / "other" / "mod"
        args = ["--workshop-dir", str(self.workshop), "--mod-dir", str(missing)]
        code, output = run_main(args + ["--check"])
        self.assertEqual(code, hoi4_ugc.EXIT_NO_MOD_DIR)
        self.assertIn("does not exist yet", output)
        self.assertEqual(run_main(args)[0], hoi4_ugc.EXIT_NO_MOD_DIR)
        self.assertFalse(missing.exists())
        self.assertEqual(run_main(args + ["--create-mod-dir"])[0], hoi4_ugc.EXIT_OK)
        self.assertTrue((missing / "ugc_1.mod").exists())

    def test_mod_dir_that_is_a_file(self):
        self.add_mod("1", 'name="A"\n')
        f = self.root / "afile"
        f.write_text("x")
        code, output = run_main(["--workshop-dir", str(self.workshop), "--mod-dir", str(f)])
        self.assertEqual(code, hoi4_ugc.EXIT_FAILED)
        self.assertNotIn("Traceback", output)

    def test_unexpected_os_error_gives_message_not_traceback(self):
        self.add_mod("1", 'name="A"\n')
        with mock.patch.object(hoi4_ugc, "scan", side_effect=PermissionError(13, "Permission denied")):
            code, output = run_main(self.args())
        self.assertEqual(code, hoi4_ugc.EXIT_FAILED)
        self.assertIn("Permission denied", output)

    def test_unexpected_exception_is_exit_failed_not_1(self):
        self.add_mod("1", 'name="A"\n')
        with mock.patch.object(hoi4_ugc, "scan", side_effect=RuntimeError("boom")):
            code, output = run_main(self.args())
        self.assertEqual(code, hoi4_ugc.EXIT_FAILED)
        self.assertIn("boom", output)
        self.assertNotIn("Traceback", output)

    def test_permission_hint_on_windows(self):
        with mock.patch.object(hoi4_ugc.sys, "platform", "win32"):
            msg = hoi4_ugc.describe_os_error(PermissionError(13, "Permission denied"))
        self.assertIn("Controlled folder access", msg)

    def test_ok_mods_listed_only_with_verbose(self):
        self.add_mod("1", 'name="Quiet Mod"\n')
        run_main(self.args())
        self.assertNotIn("Quiet Mod", run_main(self.args("--check"))[1])
        self.assertIn("Quiet Mod", run_main(self.args("--check", "--verbose"))[1])

    def test_brief_prints_errors_notes_and_summary_only(self):
        self.add_mod("1", 'name="A"\n')
        self.add_mod("2", 'name="Bad"\ntags={ "x"\n')
        (self.mod_dir / "ugc_3.mod").mkdir()
        self.add_mod("3", 'name="C"\n')
        code, output = run_main(self.args("--brief"))
        self.assertEqual(code, hoi4_ugc.EXIT_ATTENTION)
        self.assertIn("Summary: 0 OK, 2 missing, 1 errors", output)
        self.assertNotIn("MISSING  (", output)
        self.assertIn("ERROR", output)
        self.assertIn("malformed", output)


# --------------------------------------------------------------------------
# Finding Steam and the mod folder
# --------------------------------------------------------------------------

class LocationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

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

    def test_workshop_dirs_found_via_old_vdf_and_unreachable_reported(self):
        steam = self.root / "Steam"
        lib = self.root / "Lib2"
        gone = self.root / "Unplugged"
        (steam / "steamapps").mkdir(parents=True)
        (lib / "steamapps" / "workshop" / "content" / "394360").mkdir(parents=True)
        vdf = f'"LibraryFolders"\n{{\n\t"1"\t\t"{lib.as_posix()}"\n\t"2"\t\t"{gone.as_posix()}"\n}}\n'
        (steam / "steamapps" / "libraryfolders.vdf").write_text(vdf, encoding="utf-8")
        found = hoi4_ugc.discover([steam])
        self.assertEqual(found.workshop_dirs, [lib / "steamapps" / "workshop" / "content" / "394360"])
        self.assertEqual(found.unreachable_libraries, [gone])

    def fake_winreg(self, values):
        class Key:
            def __init__(self, path):
                self.path = path

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def open_key(hive, subkey):
            if (hive, subkey) not in {(h, s) for h, s, _ in values}:
                raise OSError("no key")
            return Key((hive, subkey))

        def query(key, name):
            for h, s, n, v in [(h, s, n, v) for (h, s, _), (n, v) in values.items()]:
                if (h, s) == key.path and n == name:
                    return v, 1
            raise OSError("no value")

        mod = types.ModuleType("winreg")
        mod.HKEY_CURRENT_USER, mod.HKEY_LOCAL_MACHINE = 1, 2
        mod.OpenKey, mod.QueryValueEx = open_key, query
        return mod

    def test_windows_registry_steam_path(self):
        steam = self.root / "Steam"
        steam.mkdir()
        reg = self.fake_winreg({(1, r"Software\Valve\Steam", 0): ("SteamPath", str(steam))})
        with mock.patch.dict(sys.modules, {"winreg": reg}):
            self.assertEqual(hoi4_ugc._windows_registry_steam_path(), steam)
        with mock.patch.dict(sys.modules, {"winreg": self.fake_winreg({})}):
            self.assertIsNone(hoi4_ugc._windows_registry_steam_path())

    def test_real_case_fixes_spelling(self):
        (self.root / "Program Files (x86)" / "Steam").mkdir(parents=True)
        lower = Path(str(self.root) + "/program files (x86)/steam")
        self.assertEqual(hoi4_ugc.real_case(lower), self.root / "Program Files (x86)" / "Steam")
        missing = self.root / "nope" / "Steam"
        self.assertEqual(hoi4_ugc.real_case(missing), missing)

    def test_real_case_does_not_follow_links(self):
        target = self.root / "E_drive" / "Steam"
        target.mkdir(parents=True)
        link = self.root / "Steam"
        try:
            link.symlink_to(target, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks not available")
        self.assertEqual(hoi4_ugc.real_case(self.root / "steam"), link)

    def test_windows_steam_roots_put_registry_first(self):
        with mock.patch.object(hoi4_ugc.sys, "platform", "win32"), \
                mock.patch.object(hoi4_ugc, "_windows_registry_steam_path", return_value=Path("E:/Steam")), \
                mock.patch.dict(os.environ, {"PROGRAMFILES(X86)": "C:/PF86", "PROGRAMFILES": "C:/PF"}):
            roots = hoi4_ugc.default_steam_roots()
        self.assertEqual(roots, [Path("E:/Steam"), Path("C:/PF86/Steam"), Path("C:/PF/Steam")])

    def test_windows_documents_onedrive_fallback(self):
        onedrive = self.root / "OneDrive"
        (onedrive / "Documents" / "Paradox Interactive").mkdir(parents=True)
        # Make the Windows shell lookup unavailable, so the OneDrive fallback is used.
        with mock.patch.dict(os.environ, {"OneDrive": str(onedrive)}), \
                mock.patch.dict(sys.modules, {"ctypes": None}):
            self.assertEqual(hoi4_ugc._windows_documents_dir(), onedrive / "Documents")

    @unittest.skipUnless(sys.platform.startswith("win"), "Windows only")
    def test_windows_documents_lookup_finds_real_folder(self):
        docs = hoi4_ugc._windows_documents_dir()
        self.assertIsNotNone(docs)
        self.assertTrue(docs.is_dir(), docs)

    def test_windows_default_mod_dir_uses_documents(self):
        docs = self.root / "Docs"
        with mock.patch.object(hoi4_ugc.sys, "platform", "win32"), \
                mock.patch.object(hoi4_ugc, "_windows_documents_dir", return_value=docs):
            self.assertEqual(hoi4_ugc.default_mod_dir(),
                             docs / "Paradox Interactive" / "Hearts of Iron IV" / "mod")

    def test_linux_default_mod_dir_prefers_existing_flatpak(self):
        tail = Path("Paradox Interactive") / "Hearts of Iron IV"
        flatpak = self.root / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / tail
        with mock.patch.object(hoi4_ugc.sys, "platform", "linux"), \
                mock.patch.object(hoi4_ugc.Path, "home", return_value=self.root):
            self.assertEqual(hoi4_ugc.default_mod_dir(), self.root / ".local" / "share" / tail / "mod")
            flatpak.mkdir(parents=True)
            self.assertEqual(hoi4_ugc.default_mod_dir(), flatpak / "mod")



# --------------------------------------------------------------------------
# History and undo
# --------------------------------------------------------------------------

class HistoryTests(Base):
    def files(self):
        return {p.name: p.read_text(encoding="utf-8") for p in self.mod_dir.glob("*.mod")}

    def fix(self, prune=False):
        quiet(hoi4_ugc.apply, hoi4_ugc.scan([self.workshop], self.mod_dir), self.mod_dir,
              prune=prune, dry_run=False)

    def setup_mods(self):
        self.add_mod("1", 'name="A"\n')
        self.add_mod("2", 'name="B"\n')
        self.write_ugc("2", 'name="B"\npath="old"\n')
        self.write_ugc("9", f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n')

    def test_each_run_records_what_it_did(self):
        self.setup_mods()
        self.fix(prune=True)
        runs = hoi4_ugc.list_history(self.mod_dir)
        self.assertEqual(len(runs), 1)
        changes = {c.file: (c.name, c.action, c.backup) for c in runs[0].changes}
        self.assertEqual(changes, {"ugc_1.mod": ("A", "create", None),
                                   "ugc_2.mod": ("B", "update", "ugc_2.mod.bak"),
                                   "ugc_9.mod": ("Gone", "remove", "ugc_9.mod.bak")})
        self.assertFalse(runs[0].legacy)
        self.assertRegex(runs[0].time, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")

    def test_dry_run_and_nothing_to_do_leave_no_history(self):
        self.setup_mods()
        quiet(hoi4_ugc.apply, hoi4_ugc.scan([self.workshop], self.mod_dir), self.mod_dir, prune=True, dry_run=True)
        self.assertEqual(hoi4_ugc.list_history(self.mod_dir), [])
        self.fix()
        self.fix()  # second run has nothing to do
        self.assertEqual(len(hoi4_ugc.list_history(self.mod_dir)), 1)

    def test_undo_whole_run_and_undo_the_undo(self):
        self.setup_mods()
        before = self.files()
        self.fix(prune=True)
        fixed = self.files()
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        failures, restored, folder = quiet(hoi4_ugc.restore, self.mod_dir, run.id)
        self.assertEqual(failures, 0)
        self.assertEqual(sorted(restored), ["ugc_1.mod", "ugc_2.mod", "ugc_9.mod"])
        self.assertEqual(self.files(), before)
        undo = hoi4_ugc.list_history(self.mod_dir)[0]
        self.assertEqual(undo.restore_of, run.id)
        self.assertEqual(undo.id, folder.name)
        quiet(hoi4_ugc.restore, self.mod_dir, undo.id)
        self.assertEqual(self.files(), fixed)

    def test_undo_one_file(self):
        self.setup_mods()
        before = self.files()
        self.fix(prune=True)
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        failures, restored, _ = quiet(hoi4_ugc.restore, self.mod_dir, run.id, ["ugc_2.mod", "not-in-run.mod"])
        self.assertEqual((failures, restored), (0, ["ugc_2.mod"]))
        now = self.files()
        self.assertEqual(now["ugc_2.mod"], before["ugc_2.mod"])
        self.assertIn("ugc_1.mod", now)          # other changes untouched
        self.assertNotIn("ugc_9.mod", now)

    def test_undo_of_a_created_file_that_is_already_gone(self):
        self.add_mod("1", 'name="A"\n')
        self.fix()
        (self.mod_dir / "ugc_1.mod").unlink()
        run = hoi4_ugc.list_history(self.mod_dir)[-1]
        self.assertEqual(quiet(hoi4_ugc.restore, self.mod_dir, run.id)[:2], (0, []))

    def test_unknown_or_unsafe_run_ids_are_refused(self):
        self.setup_mods()
        self.fix()
        for bad in ("../../etc", "20991231-235959", "", "20261128-131944/../x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                quiet(hoi4_ugc.restore, self.mod_dir, bad)

    def test_tampered_records_are_ignored(self):
        self.setup_mods()
        self.fix()
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        folder = self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / run.id
        outside = Path(self.tmp.name) / "secret.txt"
        outside.write_text("do not touch")
        (folder / hoi4_ugc.MANIFEST_NAME).write_text(json.dumps({"changes": [
            {"file": "../../secret.txt", "action": "update", "backup": "ugc_2.mod.bak"},
            {"file": "ugc_2.mod", "action": "update", "backup": "../../secret.txt"},
            {"file": "ugc_2.mod", "action": "delete-everything", "backup": None},
            {"file": "ugc_2.mod", "action": "update", "backup": "missing.bak"},
            "junk",
        ]}), encoding="utf-8")
        self.assertEqual(hoi4_ugc.list_history(self.mod_dir), [])  # nothing restorable left
        self.assertEqual(quiet(hoi4_ugc.restore, self.mod_dir, run.id)[:2], (0, []))  # and nothing to restore
        self.assertEqual(outside.read_text(), "do not touch")

    def test_older_backups_without_a_record_restore_the_first_backup(self):
        # Older versions saved "ugc_5.mod.bak" first (what was there before the run) and
        # "ugc_5.mod.2.bak" for a later backup of the same file in the same run.
        folder = self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / "20261127-101010"
        folder.mkdir(parents=True)
        (folder / "ugc_5.mod.bak").write_text("V1 before")
        (folder / "ugc_5.mod.2.bak").write_text("V2 in between")
        (folder / "ugc_5.mod.10.bak").write_text("V10")
        (folder / "notes.txt").write_text("x")
        (self.mod_dir / "ugc_5.mod").write_text("V3 current")
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        self.assertTrue(run.legacy)
        self.assertEqual([(c.file, c.action, c.backup) for c in run.changes], [("ugc_5.mod", "changed", "ugc_5.mod.bak")])
        failures, restored, _ = quiet(hoi4_ugc.restore, self.mod_dir, run.id)
        self.assertEqual((failures, restored), (0, ["ugc_5.mod"]))
        self.assertEqual((self.mod_dir / "ugc_5.mod").read_text(), "V1 before")
        undo = hoi4_ugc.list_history(self.mod_dir)[0]
        quiet(hoi4_ugc.restore, self.mod_dir, undo.id)
        self.assertEqual((self.mod_dir / "ugc_5.mod").read_text(), "V3 current")  # undo of the undo

    def test_a_file_listed_twice_restores_the_earliest_version(self):
        folder = self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / "20261127-101010"
        folder.mkdir(parents=True)
        (folder / "ugc_5.mod.bak").write_text("before")
        (folder / "ugc_5.mod.2.bak").write_text("later")
        (folder / hoi4_ugc.MANIFEST_NAME).write_text(json.dumps({"changes": [
            {"file": "ugc_5.mod", "name": "Five", "action": "update", "backup": "ugc_5.mod.bak"},
            {"file": "ugc_5.mod", "name": "Five", "action": "update", "backup": "ugc_5.mod.2.bak"}]}))
        (self.mod_dir / "ugc_5.mod").write_text("now")
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        self.assertEqual(len(run.changes), 1)
        self.assertEqual(quiet(hoi4_ugc.restore, self.mod_dir, run.id)[1], ["ugc_5.mod"])
        self.assertEqual((self.mod_dir / "ugc_5.mod").read_text(), "before")

    def test_lost_first_backup_does_not_fall_back_to_a_later_version(self):
        folder = self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / "20261127-101010"
        folder.mkdir(parents=True)
        (folder / "ugc_5.mod.2.bak").write_text("later")  # ugc_5.mod.bak (the "before") was deleted
        (folder / "ugc_6.mod.bak").write_text("six before")
        (folder / hoi4_ugc.MANIFEST_NAME).write_text(json.dumps({"changes": [
            {"file": "ugc_5.mod", "name": "Five", "action": "update", "backup": "ugc_5.mod.bak"},
            {"file": "ugc_6.mod", "name": "Six", "action": "update", "backup": "ugc_6.mod.bak"},
            {"file": "ugc_5.mod", "name": "Five", "action": "update", "backup": "ugc_5.mod.2.bak"}]}))
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        self.assertEqual([(c.file, c.backup) for c in run.changes], [("ugc_6.mod", "ugc_6.mod.bak")])

    def test_failed_write_leaves_no_phantom_history_entry(self):
        self.setup_mods()
        self.fix()
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        with mock.patch.object(hoi4_ugc, "_write_bytes_atomic", side_effect=PermissionError(13, "Permission denied")):
            failures, restored, _ = quiet(hoi4_ugc.restore, self.mod_dir, run.id, ["ugc_2.mod"])
        self.assertEqual((failures, restored), (1, []))
        runs = hoi4_ugc.list_history(self.mod_dir)
        self.assertEqual([r.id for r in runs], [run.id])  # the failed attempt isn't listed as a run
        self.assertFalse(any(r.legacy for r in runs))

    def test_interrupted_run_is_still_recorded(self):
        self.add_mod("1", 'name="A"\n')
        self.add_mod("2", 'name="B"\n')
        results = hoi4_ugc.scan([self.workshop], self.mod_dir)
        real = hoi4_ugc._write_atomic

        def interrupt(path, text):
            if path.name == "ugc_2.mod":
                raise KeyboardInterrupt
            return real(path, text)

        with mock.patch.object(hoi4_ugc, "_write_atomic", interrupt), self.assertRaises(KeyboardInterrupt):
            quiet(hoi4_ugc.apply, results, self.mod_dir, prune=False, dry_run=False)
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        self.assertEqual([(c.file, c.action) for c in run.changes], [("ugc_1.mod", "create")])

    @unittest.skipIf(sys.platform.startswith("win"), "symlinks need extra rights on Windows")
    def test_symlinked_backups_are_refused(self):
        folder = self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / "20261127-101010"
        folder.mkdir(parents=True)
        secret = Path(self.tmp.name) / "secret.txt"
        secret.write_text("secret")
        (folder / "ugc_7.mod.bak").symlink_to(secret)
        self.assertEqual(hoi4_ugc.list_history(self.mod_dir), [])
        self.assertEqual(quiet(hoi4_ugc.restore, self.mod_dir, "20261127-101010")[:2], (0, []))
        self.assertFalse((self.mod_dir / "ugc_7.mod").exists())

    @unittest.skipIf(sys.platform.startswith("win"), "symlinks need extra rights on Windows")
    def test_linked_backup_folders_are_refused(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        (elsewhere / "20261127-101010").mkdir(parents=True)
        (elsewhere / "20261127-101010" / "ugc_7.mod.bak").write_text("from elsewhere")
        self.mod_dir.mkdir(parents=True, exist_ok=True)
        (self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).symlink_to(elsewhere, target_is_directory=True)
        self.assertEqual(hoi4_ugc.list_history(self.mod_dir), [])
        with self.assertRaises(ValueError):
            quiet(hoi4_ugc.restore, self.mod_dir, "20261127-101010")
        # A run folder reached through a link inside a real ugc_backups folder is refused too.
        (self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).unlink()
        (self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME).mkdir()
        (self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / "20261127-101010").symlink_to(
            elsewhere / "20261127-101010", target_is_directory=True)
        self.assertEqual(hoi4_ugc.list_history(self.mod_dir), [])
        self.assertFalse((self.mod_dir / "ugc_7.mod").exists())

    def test_undo_with_nothing_to_do_changes_nothing(self):
        self.setup_mods()
        self.fix()
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        quiet(hoi4_ugc.restore, self.mod_dir, run.id)
        count = len(hoi4_ugc.list_history(self.mod_dir))
        failures, restored, folder = quiet(hoi4_ugc.restore, self.mod_dir, run.id)  # same undo again
        self.assertEqual((failures, restored, folder), (0, [], None))
        self.assertEqual(len(hoi4_ugc.list_history(self.mod_dir)), count)  # no empty run added

    def test_history_is_newest_first_including_same_second_runs(self):
        root = self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME
        for name in ("20261127-101010", "20261128-090000", "20261128-090000-2", "20261128-090000-10", "not-a-run"):
            (root / name).mkdir(parents=True)
            (root / name / "ugc_1.mod.bak").write_text("x")
        self.assertEqual([r.id for r in hoi4_ugc.list_history(self.mod_dir)],
                         ["20261128-090000-10", "20261128-090000-2", "20261128-090000", "20261127-101010"])

    def test_failed_restore_is_counted_and_others_continue(self):
        self.setup_mods()
        self.fix(prune=True)
        run = hoi4_ugc.list_history(self.mod_dir)[0]
        real = hoi4_ugc._write_bytes_atomic

        def flaky(path, data):
            if path.name == "ugc_2.mod":
                raise PermissionError(13, "Permission denied")
            return real(path, data)

        with mock.patch.object(hoi4_ugc, "_write_bytes_atomic", flaky):
            failures, restored, _ = quiet(hoi4_ugc.restore, self.mod_dir, run.id)
        self.assertEqual(failures, 1)
        self.assertEqual(sorted(restored), ["ugc_1.mod", "ugc_9.mod"])


# --------------------------------------------------------------------------
# Mod details: size, thumbnails, conflicts
# --------------------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40


class DetailsTests(Base):
    def mod(self, wid, files, descriptor='name="x"\n'):
        folder = self.add_mod(wid, descriptor)
        for rel, data in files.items():
            path = folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return folder

    def test_size_count_and_game_files(self):
        folder = self.mod("1", {"common/ideas/a.txt": b"x" * 100, "thumbnail.png": PNG, "readme.txt": b"hi"})
        info = hoi4_ugc.mod_files(folder)
        self.assertEqual(info.count, 4)  # descriptor, idea file, thumbnail, readme
        self.assertEqual(info.size, 100 + len(PNG) + 2 + len('name="x"\n'))
        self.assertEqual(info.game_files, {"common/ideas/a.txt"})  # top-level files aren't game content
        self.assertIsNotNone(info.newest)

    def test_zip_mod_files(self):
        folder = self.workshop / "7"
        folder.mkdir()
        with zipfile.ZipFile(folder / "mod.zip", "w") as zf:
            zf.writestr("descriptor.mod", 'name="Z"\nreplace_path="history/units"\n')
            zf.writestr("history/units/GER.txt", "x")
            zf.writestr("thumbnail.png", "x")
        info = hoi4_ugc.mod_files(folder)
        self.assertEqual(info.game_files, {"history/units/ger.txt"})
        self.assertEqual(info.replaces, ["history/units"])
        self.assertEqual(info.count, 3)  # the files inside the zip
        self.assertGreater(info.size, 0)  # the zip itself, on disk

    def test_zip_mod_uses_the_same_zip_as_the_ugc_file(self):
        folder = self.workshop / "7"
        folder.mkdir()
        with zipfile.ZipFile(folder / "a.zip", "w") as zf:  # first by name, but no descriptor
            zf.writestr("gfx/flags/x.tga", "x")
        with zipfile.ZipFile(folder / "b.zip", "w") as zf:
            zf.writestr("descriptor.mod", 'name="Z"\nreplace_path="history/units"\n')
            zf.writestr("history/units/GER.txt", "x")
        info = hoi4_ugc.mod_files(folder)
        self.assertEqual((info.game_files, info.replaces), ({"history/units/ger.txt"}, ["history/units"]))
        text, _ = hoi4_ugc.build_descriptor(folder, "7")
        self.assertIn("b.zip", text)

    def test_conflicts_same_file_ignoring_case(self):
        a = self.mod("1", {"common/national_focus/GER.txt": b"a", "events/a.txt": b"a"})
        b = self.mod("2", {"Common/National_Focus/ger.txt": b"b"})
        c = self.mod("3", {"events/c.txt": b"c"})
        found = hoi4_ugc.find_conflicts({w: hoi4_ugc.mod_files(f) for w, f in (("1", a), ("2", b), ("3", c))})
        self.assertEqual(set(found), {"1", "2"})
        self.assertEqual((found["1"][0].other, found["1"][0].files, found["1"][0].examples),
                         ("2", 1, ["common/national_focus/ger.txt"]))

    def test_conflicts_from_replace_path_both_ways(self):
        a = self.mod("1", {"history/states/1.txt": b"a"}, 'name="A"\nreplace_path = "history/states/"\n')
        b = self.mod("2", {"history/states/2-France.txt": b"b", "history/units/x.txt": b"b"})
        found = hoi4_ugc.find_conflicts({"1": hoi4_ugc.mod_files(a), "2": hoi4_ugc.mod_files(b)})
        self.assertEqual((found["1"][0].replacing, found["1"][0].files), (["history/states"], 0))
        self.assertEqual(found["2"][0].replaced, ["history/states"])

    def test_replace_path_covers_only_that_folder_not_subfolders(self):
        a = self.mod("1", {"gfx/a.dds": b"a"}, 'name="A"\nreplace_path="gfx"\n')
        b = self.mod("2", {"gfx/flags/x.tga": b"b"})
        c = self.mod("3", {"gfx/y.dds": b"c"})
        found = hoi4_ugc.find_conflicts({w: hoi4_ugc.mod_files(f) for w, f in (("1", a), ("2", b), ("3", c))})
        self.assertEqual(sorted(x.other for x in found["1"]), ["3"])
        self.assertNotIn("2", found)

    def test_submods_and_patches_are_marked_as_intended(self):
        base = self.mod("1", {"common/ideas/a.txt": b"a"}, 'name="Big Mod"\n')
        sub = self.mod("2", {"common/ideas/a.txt": b"b"}, 'name="Sub"\ndependencies={ "big mod" }\n')
        other = self.mod("3", {"common/ideas/a.txt": b"c"}, 'name="Other"\n')
        files = {w: hoi4_ugc.mod_files(f) for w, f in (("1", base), ("2", sub), ("3", other))}
        self.assertEqual(files["2"].dependencies, ["big mod"])
        found = hoi4_ugc.find_conflicts(files, {"1": "Big Mod", "2": "Sub", "3": "Other"})
        intended = {(a, c.other): c.intended for a, cs in found.items() for c in cs}
        self.assertEqual(intended, {("1", "2"): True, ("2", "1"): True, ("1", "3"): False, ("3", "1"): False,
                                    ("2", "3"): False, ("3", "2"): False})

    def test_no_conflicts_when_too_many_files(self):
        a = self.mod("1", {"common/a.txt": b"a"})
        b = self.mod("2", {"common/a.txt": b"b"})
        with mock.patch.object(hoi4_ugc, "MAX_CONFLICT_FILES", 1):
            self.assertIsNone(hoi4_ugc.find_conflicts({"1": hoi4_ugc.mod_files(a), "2": hoi4_ugc.mod_files(b)}))
        info = hoi4_ugc.mod_files(a, max_game_files=0)  # stops collecting past the limit
        self.assertEqual((info.too_many, info.game_files), (True, set()))
        self.assertIsNone(hoi4_ugc.find_conflicts({"1": info}))

    def test_many_mods_sharing_many_files_is_quick(self):
        shared = {f"common/ideas/f{i}.txt" for i in range(3000)}
        mods = {str(w): hoi4_ugc.ModFiles(game_files=set(shared)) for w in range(150)}  # 450,000 files
        start = time.monotonic()
        found = hoi4_ugc.find_conflicts(mods)
        self.assertLess(time.monotonic() - start, 10)
        self.assertEqual(len(found["0"]), 149)
        self.assertEqual((found["0"][0].files, len(found["0"][0].examples)), (3000, 3))
        with mock.patch.object(hoi4_ugc, "MAX_CONFLICT_WORK", 100):
            self.assertIsNone(hoi4_ugc.find_conflicts(mods))

    @unittest.skipIf(sys.platform.startswith("win"), "symlinks need extra rights on Windows")
    def test_links_are_not_followed_and_odd_times_are_ignored(self):
        folder = self.mod("1", {"common/a.txt": b"a"})
        outside = Path(self.tmp.name) / "outside"
        (outside / "deep").mkdir(parents=True)
        (outside / "deep" / "big.txt").write_bytes(b"x" * 1000)
        (folder / "common" / "linked").symlink_to(outside, target_is_directory=True)
        (folder / "common" / "file_link.txt").symlink_to(outside / "deep" / "big.txt")
        future = time.time() + 400 * 86400
        os.utime(folder / "common" / "a.txt", (future, future))
        info = hoi4_ugc.mod_files(folder)
        self.assertEqual(info.game_files, {"common/a.txt"})
        self.assertEqual(info.count, 2)
        self.assertLess(info.newest, time.time() + 86400)

    def test_unreadable_folders_are_reported_and_the_rest_counted(self):
        folder = self.mod("1", {"common/a.txt": b"a", "locked/b.txt": b"b"})
        real_scandir = os.scandir

        def scandir(path):
            if os.path.basename(path) == "locked":
                raise PermissionError(13, "Permission denied", path)
            return real_scandir(path)

        with mock.patch.object(hoi4_ugc.os, "scandir", scandir):
            info = hoi4_ugc.mod_files(folder)
        self.assertIn("1 file(s) or folder(s) couldn't be read", info.error)
        self.assertEqual(info.game_files, {"common/a.txt"})

    def test_thumbnail_choice_and_safety(self):
        folder = self.mod("1", {"thumbnail.png": PNG, "preview.jpg": b"\xff\xd8\xff" + b"0" * 10},
                          'name="x"\npicture="preview.jpg"\n')
        self.assertEqual(hoi4_ugc.find_thumbnail(folder).name, "preview.jpg")
        outside = Path(self.tmp.name) / "secret.png"
        outside.write_bytes(PNG)
        for bad in ("../../secret.png", "..\\secret.png", "C:secret.png", "sub/preview.jpg", "preview.exe"):
            with self.subTest(bad=bad):
                (folder / "descriptor.mod").write_text(f'name="x"\npicture="{bad}"\n', encoding="utf-8")
                self.assertEqual(hoi4_ugc.find_thumbnail(folder).name, "thumbnail.png")  # falls back safely
        (folder / "thumbnail.png").write_bytes(b"x" * (hoi4_ugc.THUMBNAIL_MAX_BYTES + 1))
        self.assertIsNone(hoi4_ugc.find_thumbnail(folder))  # too big
        empty = self.mod("2", {})
        self.assertIsNone(hoi4_ugc.find_thumbnail(empty))

    @unittest.skipIf(sys.platform.startswith("win"), "symlinks need extra rights on Windows")
    def test_thumbnail_symlink_is_not_followed(self):
        outside = Path(self.tmp.name) / "secret.png"
        outside.write_bytes(PNG)
        folder = self.mod("1", {})
        (folder / "thumbnail.png").symlink_to(outside)
        self.assertIsNone(hoi4_ugc.find_thumbnail(folder))

    def test_image_type_by_content(self):
        self.assertEqual(hoi4_ugc.image_type(PNG), "image/png")
        self.assertEqual(hoi4_ugc.image_type(b"\xff\xd8\xff\xe0"), "image/jpeg")
        self.assertEqual(hoi4_ugc.image_type(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "image/webp")
        self.assertEqual(hoi4_ugc.image_type(b"GIF89a..."), "image/gif")
        self.assertIsNone(hoi4_ugc.image_type(b"<svg onload=alert(1)>"))
        self.assertIsNone(hoi4_ugc.image_type(b""))

    def test_scan_records_mod_folder(self):
        folder = self.add_mod("1", 'name="A"\n')
        self.write_ugc("9", 'name="Gone"\npath="/nowhere/9"\n')
        folders = {r.workshop_id: r.mod_folder for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}
        self.assertEqual(folders, {"1": hoi4_ugc.absolute(folder), "9": None})


# --------------------------------------------------------------------------
# Game version compatibility
# --------------------------------------------------------------------------

class VersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = Path(self.tmp.name) / "SteamLibrary"

    def tearDown(self):
        self.tmp.cleanup()

    def install_game(self, settings, folder="Hearts of Iron IV"):
        game = self.lib / "steamapps" / "common" / folder
        game.mkdir(parents=True)
        (game / "launcher-settings.json").write_text(json.dumps(settings), encoding="utf-8")
        return game

    def test_version_compat(self):
        cases = {
            ("1.14.*", "1.14.8"): "match", ("v1.14.*", "1.14.8"): "match", ("1.14", "1.14.8"): "match",
            ("1.14.8", "1.14.8"): "match", ("1.*", "1.14.8"): "match", ("1.14.x", "1.14.8"): "match",
            ("1.13.*", "1.14.8"): "older", ("1.9.*", "1.14.8"): "older", ("1.14.7", "1.14.8"): "older",
            ("1.15.*", "1.14.8"): "newer", ("2.0.*", "1.14.8"): "newer",
            (None, "1.14.8"): "unknown", ("1.14.*", None): "unknown", ("abc", "1.14.8"): "unknown",
        }
        for (supported, game), expected in cases.items():
            with self.subTest(supported=supported, game=game):
                self.assertEqual(hoi4_ugc.version_compat(supported, game), expected)

    def test_read_game_version(self):
        game = self.install_game({"gameId": "hoi4", "rawVersion": "v1.14.8", "version": "v1.14.8.0 (Avalon)"})
        self.assertEqual(hoi4_ugc.read_game_version(game), "1.14.8")
        (game / "launcher-settings.json").write_text(json.dumps({"version": "Avalon v1.15.2.1 (abcd)"}))
        self.assertEqual(hoi4_ugc.read_game_version(game), "1.15.2.1")
        (game / "launcher-settings.json").write_text("not json")
        self.assertIsNone(hoi4_ugc.read_game_version(game))

    def test_detect_game_version_uses_steam_install_folder(self):
        self.install_game({"rawVersion": "v1.14.8"}, folder="HOI4 Custom Folder")
        (self.lib / "steamapps" / "appmanifest_394360.acf").write_text(
            '"AppState"\n{\n\t"appid"\t\t"394360"\n\t"installdir"\t\t"HOI4 Custom Folder"\n}\n', encoding="utf-8")
        found = hoi4_ugc.detect_game_version([Path(self.tmp.name) / "missing", self.lib], extra_dirs=[])
        self.assertEqual(found[0], "1.14.8")
        self.assertEqual(found[1].name, "HOI4 Custom Folder")
        self.assertIsNone(hoi4_ugc.detect_game_version([Path(self.tmp.name) / "missing"], extra_dirs=[]))

    def test_real_gog_launcher_settings(self):
        # Shape of a real GOG install's launcher-settings.json (Operation Postern, 1.20.1).
        gog = Path(self.tmp.name) / "GOG Games" / "Hearts of Iron IV"
        gog.mkdir(parents=True)
        (gog / "launcher-settings.json").write_text("""{
	"gameId": "hoi4",
	"displayName": "Hearts of Iron IV",
	"version": "Operation Postern v1.20.1.0.0fd1 (724a)",
	"rawVersion": "1.20.1.0",
	"distPlatform": "gog",
	"exeArgs": [ "-gdpr-compliant" ]
}""", encoding="utf-8")
        found = hoi4_ugc.detect_game_version([self.lib], extra_dirs=[gog])
        self.assertEqual(found, ("1.20.1.0", gog))
        self.assertEqual(hoi4_ugc.version_compat("1.20.*", "1.20.1.0"), "match")
        self.assertEqual(hoi4_ugc.version_compat("1.20.1", "1.20.1.0"), "match")
        self.assertEqual(hoi4_ugc.version_compat("1.19.*", "1.20.1.0"), "older")

    def test_set_launcher_platform_changes_only_that_value(self):
        game = self.lib / "steamapps" / "common" / "Hearts of Iron IV"
        game.mkdir(parents=True)
        original = (b'{\r\n\t"gameId": "hoi4",\r\n\t"rawVersion": "1.20.1.0",\r\n'
                    b'\t"distPlatform": "steam",\r\n\t"exeArgs": [ "-gdpr-compliant" ]\r\n}\r\n')
        (game / "launcher-settings.json").write_bytes(original)
        self.assertEqual(hoi4_ugc.read_launcher_platform(game), "steam")
        self.assertTrue(hoi4_ugc.in_steam_library(game))
        backups = Path(self.tmp.name) / "backups"
        backup = hoi4_ugc.set_launcher_platform(game, "gog", backups)
        self.assertEqual((game / "launcher-settings.json").read_bytes(), original.replace(b'"steam"', b'"gog"'))
        self.assertEqual(backup.read_bytes(), original)
        self.assertIsNone(hoi4_ugc.set_launcher_platform(game, "gog", backups))  # already "gog": nothing to do
        self.assertEqual(len(list(backups.iterdir())), 1)
        (game / "launcher-settings.json").write_bytes(original)
        second = hoi4_ugc.set_launcher_platform(game, "gog", backups)
        self.assertNotEqual(second, backup)  # backups never overwrite each other
        (game / "launcher-settings.json").write_text('{"gameId": "hoi4"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            hoi4_ugc.set_launcher_platform(game, "gog", backups)
        self.assertFalse(hoi4_ugc.in_steam_library(Path(self.tmp.name) / "GOG Games" / "Hearts of Iron IV"))

    def test_gog_registry_install(self):
        gog = Path(self.tmp.name) / "D_drive" / "Games" / "HOI4"
        gog.mkdir(parents=True)
        entries = {"1234": {"gameName": "Hearts of Iron IV", "path": str(gog)},
                   "5678": {"gameName": "Some Other Game", "path": "/elsewhere"}}

        class Key:
            def __init__(self, name):
                self.name = name

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def open_key(parent, sub):
            if isinstance(parent, Key):
                if sub not in entries:
                    raise OSError
                return Key(sub)
            if sub != r"SOFTWARE\WOW6432Node\GOG.com\Games":
                raise OSError
            return Key("games")

        def enum_key(key, index):
            names = list(entries)
            if index >= len(names):
                raise OSError
            return names[index]

        reg = types.ModuleType("winreg")
        reg.HKEY_LOCAL_MACHINE = 2
        reg.OpenKey = open_key
        reg.EnumKey = enum_key
        reg.QueryValueEx = lambda key, name: (entries[key.name][name], 1)
        with mock.patch.dict(sys.modules, {"winreg": reg}):
            self.assertEqual(hoi4_ugc._windows_gog_game_dirs(), [gog])
        with mock.patch.dict(sys.modules, {"winreg": reg}), \
                mock.patch.object(hoi4_ugc.sys, "platform", "win32"), \
                mock.patch.dict(os.environ, {"SystemDrive": "C:", "PROGRAMFILES(X86)": "C:/PF86"}):
            dirs = hoi4_ugc.default_game_dirs()
        self.assertEqual(dirs[0], gog)
        self.assertIn(Path("C:\\") / "GOG Games" / "Hearts of Iron IV", dirs)
        self.assertIn(Path("C:/PF86") / "GOG Galaxy" / "Games" / "Hearts of Iron IV", dirs)

    def test_library_of_workshop_dir(self):
        ws = self.lib / "steamapps" / "workshop" / "content" / "394360"
        self.assertEqual(hoi4_ugc.library_of(ws), hoi4_ugc.absolute(self.lib))

    def test_scan_records_supported_version(self):
        ws = self.lib / "steamapps" / "workshop" / "content" / "394360"
        md = Path(self.tmp.name) / "mod"
        (ws / "1").mkdir(parents=True)
        md.mkdir()
        (ws / "1" / "descriptor.mod").write_text('name="A"\nsupported_version="1.13.*"\n', encoding="utf-8")
        (md / "ugc_9.mod").write_text(f'name="Gone"\nsupported_version="1.12.*"\npath="{(ws / "9").as_posix()}"\n',
                                       encoding="utf-8")
        versions = {r.workshop_id: r.supported_version for r in hoi4_ugc.scan([ws], md)}
        self.assertEqual(versions, {"1": "1.13.*", "9": "1.12.*"})


if __name__ == "__main__":
    unittest.main()


class OnlineTests(unittest.TestCase):
    def serve(self, reply, env):
        fake = FakeApi(reply)
        self.addCleanup(fake.close)
        patcher = mock.patch.dict(os.environ, {env: fake.url})
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_workshop_details_sends_only_ids_in_batches(self):
        fake = self.serve(steam_reply({"1": (1, 1700000000), "2": (9, 0), "3": (1, 1600000000)}), "HOI4_CHECKER_STEAM_API")
        with mock.patch.object(hoi4_ugc, "STEAM_BATCH", 2):
            found = hoi4_ugc.fetch_workshop_details(["1", "2", "3", "../x", "1"])
        self.assertEqual(found, {"1": {"result": 1, "time_updated": 1700000000, "title": "Mod 1"},
                                 "2": {"result": 9, "time_updated": None, "title": "Mod 2"},
                                 "3": {"result": 1, "time_updated": 1600000000, "title": "Mod 3"}})
        self.assertEqual(len(fake.requests), 2)  # 2 + 1 ids
        method, _, body, headers = fake.requests[0]
        self.assertEqual(method, "POST")
        self.assertEqual(body, "itemcount=2&publishedfileids%5B0%5D=1&publishedfileids%5B1%5D=2")
        self.assertEqual(headers.get("User-Agent"), "HOI4ModManager")  # nothing personal

    def test_workshop_details_ignores_items_not_asked_for(self):
        def reply(path, body):
            return 200, json.dumps({"response": {"publishedfiledetails": [
                {"publishedfileid": "5", "result": 1, "time_updated": 5}, "junk",
                {"publishedfileid": "1", "result": "1", "time_updated": "x"}]}}).encode()
        self.serve(reply, "HOI4_CHECKER_STEAM_API")
        self.assertEqual(hoi4_ugc.fetch_workshop_details(["1"]), {"1": {"result": 0, "time_updated": None, "title": None}})

    def test_online_errors_are_plain(self):
        replies = iter([(500, b"{}"), (200, b"not json"), (200, b'{"response": {}}'), (200, b"x" * 50)])
        self.serve(lambda path, body: next(replies), "HOI4_CHECKER_STEAM_API")
        for expected in ("error 500", "expected format", "expected format", "unexpectedly large"):
            with mock.patch.object(hoi4_ugc, "ONLINE_MAX_BYTES", 20), self.assertRaises(hoi4_ugc.OnlineError) as cm:
                hoi4_ugc.fetch_workshop_details(["1"])
            self.assertIn(expected, str(cm.exception))

    def test_cannot_connect(self):
        with mock.patch.dict(os.environ, {"HOI4_CHECKER_STEAM_API": "http://127.0.0.1:9/"}), \
                self.assertRaises(hoi4_ugc.OnlineError) as cm:
            hoi4_ugc.fetch_workshop_details(["1"])
        self.assertIn("couldn't connect", str(cm.exception))

    def test_only_local_test_servers_can_replace_the_real_ones(self):
        for value in ("https://evil.example/", "http://127.0.0.1.evil.example/", "file:///etc/passwd", "",
                      "http://127.0.0.1:1@evil.example/x", "http://localhost/", "http://[::1/"):
            with mock.patch.dict(os.environ, {"HOI4_CHECKER_STEAM_API": value}):
                self.assertEqual(hoi4_ugc._test_url("HOI4_CHECKER_STEAM_API", "D"), "D")
        with mock.patch.dict(os.environ, {"HOI4_CHECKER_STEAM_API": "http://localhost:1234/"}):
            self.assertEqual(hoi4_ugc._test_url("HOI4_CHECKER_STEAM_API", "D"), "http://localhost:1234/")

    def test_steam_record_of_installed_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)
            (lib / "steamapps" / "workshop").mkdir(parents=True)
            self.assertEqual(hoi4_ugc.read_workshop_acf(lib), {})
            (lib / "steamapps" / "workshop" / "appworkshop_394360.acf").write_text('''"AppWorkshop"
{
	"appid"		"394360"
	"WorkshopItemsInstalled"
	{
		"111"
		{
			"size"		"10"
			"timeupdated"		"1700000000"
			"manifest"		"1"
		}
		"222"
		{
			"size"		"10"
		}
	}
	"WorkshopItemDetails"
	{
		"333"
		{
			"timeupdated"		"1500000000"
		}
	}
}
''')
            self.assertEqual(hoi4_ugc.read_workshop_acf(lib), {"111": 1700000000})

    def test_update_state(self):
        live = {"result": 1, "time_updated": 1000}
        self.assertEqual(hoi4_ugc.update_state(None, None, None), ("unknown", None, ""))
        self.assertEqual(hoi4_ugc.update_state({"result": 9, "time_updated": None}, 5, 5)[0], "gone")
        self.assertEqual(hoi4_ugc.update_state(live, 900, None), ("update", 900.0, "steam"))
        self.assertEqual(hoi4_ugc.update_state(live, 1000, 0)[0], "current")
        self.assertEqual(hoi4_ugc.update_state(live, None, 950.0), ("current", 950.0, "files"))  # within a minute
        self.assertEqual(hoi4_ugc.update_state(live, None, 900.0), ("maybe", 900.0, "files"))  # file dates: not sure
        self.assertEqual(hoi4_ugc.update_state(live, None, None)[0], "unknown")
        self.assertEqual(hoi4_ugc.update_state({"result": 1, "time_updated": None}, 5, 5)[0], "unknown")

    def test_versions(self):
        self.assertTrue(hoi4_ugc.is_newer_version("v1.2", "1.1.0"))
        self.assertTrue(hoi4_ugc.is_newer_version("v1.10", "v1.9"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.1", "1.1.0"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.1", "v1.2"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2", "source"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2", "0.0.0"))
        self.assertTrue(hoi4_ugc.is_newer_version("v1.2", "1.2-rc1"))  # the final release after its pre-release
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2-rc1", "1.2"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2-rc2", "1.2.0"))
        self.assertTrue(hoi4_ugc.is_newer_version("v1.2.1", "1.2-rc1"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2", "1.2+build5"))  # build info isn't a pre-release
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2", "1.2+20260101-abc"))
        self.assertTrue(hoi4_ugc.is_newer_version("v1.2", "1.2-rc1+build5"))
        self.assertFalse(hoi4_ugc.is_newer_version("v1.2", "1.2 beta"))  # only "-" marks a pre-release

    def test_latest_release_only_links_to_this_project(self):
        self.serve(lambda path, body: (404, b'{"message": "Not Found"}'), "HOI4_CHECKER_GITHUB_API")
        with self.assertRaises(hoi4_ugc.OnlineError) as cm:
            hoi4_ugc.fetch_latest_release()
        self.assertEqual(cm.exception.status, 404)
        self.assertIn("may be private", str(cm.exception))
        answers = iter([{"tag_name": "v1.2", "html_url": hoi4_ugc.RELEASES_PAGE + "/tag/v1.2"},
                        {"tag_name": "v1.3", "html_url": "https://evil.example/download"},
                        {"tag_name": "nightly"}, {"tag_name": "v1.4/../../x"}])
        self.serve(lambda path, body: (200, json.dumps(next(answers)).encode()), "HOI4_CHECKER_GITHUB_API")
        self.assertEqual(hoi4_ugc.fetch_latest_release(), {"version": "v1.2", "url": hoi4_ugc.RELEASES_PAGE + "/tag/v1.2"})
        self.assertEqual(hoi4_ugc.fetch_latest_release()["url"], hoi4_ugc.RELEASES_PAGE + "/tag/v1.3")  # link not taken from the answer
        for _ in range(2):
            with self.assertRaises(hoi4_ugc.OnlineError):
                hoi4_ugc.fetch_latest_release()

    def test_broken_answers_are_online_errors(self):
        import socket
        import threading
        replies = [b"GARBAGE\r\n\r\n",
                   b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n10\r\nabc"]  # cut off mid-answer
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        self.addCleanup(listener.close)

        def serve():
            for reply in replies:
                conn, _ = listener.accept()
                conn.recv(65536)
                conn.sendall(reply)
                conn.close()

        threading.Thread(target=serve, daemon=True).start()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
        with mock.patch.dict(os.environ, {"HOI4_CHECKER_STEAM_API": url}):
            for _ in replies:
                with self.assertRaises(hoi4_ugc.OnlineError):
                    hoi4_ugc.fetch_workshop_details(["1"])


class LocalModTests(Base):
    """Your own mods (a .mod file that isn't a ugc file): listed, never changed."""

    def own_mod(self, name, outer, files=None):
        folder = self.mod_dir / name
        for rel, data in (files or {}).items():
            path = folder / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data, encoding="utf-8")
        (self.mod_dir / f"{name}.mod").write_text(outer, encoding="utf-8")
        return folder

    def local(self):
        return {m.file.name: m for m in hoi4_ugc.scan_local(self.mod_dir, [self.workshop])}

    def test_kinds_of_own_mods(self):
        folder = self.own_mod("mine", 'name="My Mod"\npath="mod/mine"\nsupported_version="1.14.*"\n'
                                      'dependencies={ "Big Mod" }\n', {"descriptor.mod": 'name="My Mod"\n'})
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (self.mod_dir / "absolute.mod").write_text(f'name="Abs"\npath="{elsewhere.as_posix()}"\n')
        (self.mod_dir / "zipped.zip").write_bytes(b"PK")
        (self.mod_dir / "zipped.mod").write_text('name="Zip"\narchive="mod/zipped.zip"\n')
        (self.mod_dir / "gone.mod").write_text('name="Gone"\npath="mod/not-here"\n')
        (self.mod_dir / "nopath.mod").write_text('name="No path"\n')
        (self.mod_dir / "afile.mod").write_text('name="A file"\npath="mod/zipped.zip"\n')
        self.write_ugc("5", 'name="Workshop"\npath="x"\n')  # ugc files aren't your own mods
        found = self.local()
        self.assertEqual(sorted(found), ["absolute.mod", "afile.mod", "gone.mod", "mine.mod", "nopath.mod", "zipped.mod"])
        mine = found["mine.mod"]
        self.assertEqual((mine.status, mine.name, mine.folder, mine.supported_version, mine.dependencies, mine.id),
                         ("local", "My Mod", folder, "1.14.*", ["big mod"], "local:mine.mod"))
        self.assertEqual((found["absolute.mod"].status, found["absolute.mod"].folder), ("local", elsewhere))
        self.assertEqual((found["zipped.mod"].status, found["zipped.mod"].folder), ("local", None))
        for name in ("gone.mod", "nopath.mod", "afile.mod"):
            self.assertEqual(found[name].status, "local-missing", name)
            self.assertIn("launcher can't load it" if name != "afile.mod" else "is a file", found[name].detail)

    def test_very_broad_folders_are_not_read(self):
        self.add_mod("123", 'name="W"\n')
        self.own_mod("fine", 'name="Fine"\npath="mod/fine"\n', {"common/a.txt": "x"})
        broad = {"dot.mod": ".", "modfolder.mod": "mod", "root.mod": "/", "workshop.mod": self.workshop.as_posix(),
                 "library.mod": (self.root / "steamapps").as_posix(), "up.mod": "mod/fine/../.."}
        for name, path in broad.items():
            (self.mod_dir / name).write_text(f'name="{name}"\npath="{path}"\n')
        found = self.local()
        self.assertEqual(found["fine.mod"].folder, self.mod_dir / "fine")
        for name in broad:
            self.assertEqual((found[name].status, found[name].folder), ("local", None), name)
            self.assertIn("very broad folder", found[name].detail, name)

    @unittest.skipIf(os.sep != "/", "backslashes are folder separators on Windows anyway")
    def test_windows_style_paths_work_elsewhere(self):
        self.own_mod("mine", 'name="Mine"\npath="mod\\mine"\n', {"common/a.txt": "x"})
        self.assertEqual(self.local()["mine.mod"].status, "local")

    def test_uppercase_ugc_names(self):
        self.assertTrue(hoi4_ugc.is_ugc_name("UGC_5.mod", windows=True))  # the same file as ugc_5.mod there
        self.assertFalse(hoi4_ugc.is_ugc_name("UGC_5.mod", windows=False))
        self.assertTrue(hoi4_ugc.is_ugc_name("ugc_5.mod", windows=False))
        self.assertFalse(hoi4_ugc.is_ugc_name("ugc_5x.mod", windows=True))
        (self.mod_dir / "UGC_5.mod").write_text('name="Upper"\npath="mod/x"\n')
        self.assertEqual("UGC_5.mod" in self.local(), os.name != "nt")

    def test_pointing_into_a_workshop_mod(self):
        self.add_mod("123", 'name="W"\n')
        (self.mod_dir / "copy.mod").write_text(f'name="Copy"\npath="{(self.workshop / "123").as_posix()}"\n')
        self.assertEqual(self.local()["copy.mod"].workshop_id, "123")

    def test_unreadable_and_odd_names(self):
        (self.mod_dir / "émoji ✓.mod").write_text('name="Ünïcode"\npath="mod/x"\n', encoding="utf-8")
        (self.mod_dir / "folder.mod").mkdir()  # a folder named like a .mod file is skipped
        found = self.local()
        self.assertEqual(list(found), ["émoji ✓.mod"])
        self.assertEqual(found["émoji ✓.mod"].name, "Ünïcode")
        with mock.patch.object(hoi4_ugc, "read_text", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(self.local()["émoji ✓.mod"].status, "local-error")
        self.assertEqual(hoi4_ugc.scan_local(self.root / "no-such-folder"), [])

    def test_fix_and_prune_never_touch_your_own_mods(self):
        self.add_mod("1", 'name="A"\n')
        self.write_ugc("9", f'name="Gone"\npath="{(self.workshop / "9").as_posix()}"\n')  # an orphan to prune
        self.own_mod("mine", 'name="Mine"\npath="mod/mine"\n', {"common/a.txt": "x"})
        (self.mod_dir / "broken.mod").write_text('name="Broken"\npath="mod/nowhere"\n')
        before = {p.name: p.read_bytes() for p in self.mod_dir.glob("*.mod") if not p.name.startswith("ugc_")}
        quiet(hoi4_ugc.apply, hoi4_ugc.scan([self.workshop], self.mod_dir), self.mod_dir, prune=True, dry_run=False)
        after = {p.name: p.read_bytes() for p in self.mod_dir.glob("*.mod") if not p.name.startswith("ugc_")}
        self.assertEqual(after, before)
        self.assertTrue((self.mod_dir / "mine" / "common" / "a.txt").exists())
        self.assertFalse((self.mod_dir / "ugc_9.mod").exists())  # the orphan was pruned, as before
        self.assertEqual(sorted(c.file for r in hoi4_ugc.list_history(self.mod_dir) for c in r.changes),
                         ["ugc_1.mod", "ugc_9.mod"])

    def test_based_on(self):
        mine = hoi4_ugc.ModFiles(game_files={"common/a.txt", "common/b.txt", "common/c.txt", "common/mine.txt"})
        workshop = {"1": hoi4_ugc.ModFiles(game_files={"common/a.txt"}),
                    "2": hoi4_ugc.ModFiles(game_files={"common/a.txt", "common/b.txt", "common/z.txt"}),
                    "3": hoi4_ugc.ModFiles(game_files={"common/a.txt", "common/b.txt"})}
        names = {"1": "Big Mod", "2": "Two", "3": "Three"}
        self.assertEqual(hoi4_ugc.based_on(mine, ["big mod"], workshop, names), ("1", "dependencies"))
        self.assertEqual(hoi4_ugc.based_on(mine, [], workshop, names), ("2", "files"))  # most shared; ties: lowest id
        del workshop["2"], workshop["3"]
        self.assertIsNone(hoi4_ugc.based_on(mine, [], workshop, names))  # 1 of 4 files: not enough
        self.assertIsNone(hoi4_ugc.based_on(hoi4_ugc.ModFiles(), [], workshop, names))

    def test_command_line_lists_your_own_mods(self):
        self.own_mod("mine", 'name="Mine"\npath="mod/mine"\n', {"descriptor.mod": 'name="Mine"\n'})
        (self.mod_dir / "broken.mod").write_text('name="Broken"\n')
        code, out = run_main(self.args("--check"))
        self.assertIn("YOUR OWN MODS (not from the Workshop; only listed, never changed): 2", out)
        self.assertIn("mine.mod  Mine", out)
        self.assertIn("broken.mod  Broken  - PROBLEM:", out)

    @unittest.skipIf(sys.platform.startswith("win"), "symlinks need extra rights on Windows")
    def test_a_link_into_a_workshop_mod_is_recognised(self):
        self.add_mod("123", 'name="W"\n')
        (self.mod_dir / "linked").symlink_to(self.workshop / "123", target_is_directory=True)
        (self.mod_dir / "linked.mod").write_text('name="Linked"\npath="mod/linked"\n')
        self.assertEqual(self.local()["linked.mod"].workshop_id, "123")


class PlaysetTests(unittest.TestCase):
    """Reading the Paradox launcher's playsets: only ever reads, never changes the launcher's files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.user = Path(self.tmp.name)
        self.mods = {"mod/ugc_1.mod": "One", "mod/ugc_2.mod": "Two", "mod/mine.mod": "Mine", "mod/ugc_9.mod": "Nine"}
        wait = mock.patch.object(hoi4_ugc, "SNAPSHOT_WAIT", 0)  # retries without the real pause
        wait.start()
        self.addCleanup(wait.stop)

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.user.iterdir() if p.is_file()}

    def test_active_playset_in_load_order(self):
        make_launcher_db(self.user, [("Other", False, [("mod/ugc_9.mod", True)]),
                                     ("Main", True, [("mod/ugc_2.mod", True), ("mod/mine.mod", False), ("mod/ugc_1.mod", True)])],
                         self.mods)
        before = self.snapshot()
        info = hoi4_ugc.read_playsets(self.user)
        self.assertIsNone(info.error)
        self.assertEqual((info.active, info.playsets), ("Main", ["Other", "Main"]))
        self.assertEqual([(e.file, e.name, e.enabled, e.load_order) for e in info.entries],
                         [("ugc_2.mod", "Two", True, 1), ("mine.mod", "Mine", False, None), ("ugc_1.mod", "One", True, 2)])
        self.assertEqual(self.snapshot(), before)  # nothing changed or added next to the launcher's database

    def test_every_playset_is_listed_with_its_own_mods_in_load_order(self):
        make_launcher_db(self.user, [("Other", False, [("mod/ugc_9.mod", False), ("mod/ugc_1.mod", True)]),
                                     ("Main", True, [("mod/ugc_2.mod", True), ("mod/mine.mod", False)])], self.mods)
        before = self.snapshot()
        info = hoi4_ugc.read_playsets(self.user)
        self.assertEqual([(l.name, l.active) for l in info.listings], [("Other", False), ("Main", True)])
        self.assertEqual([(e.file, e.enabled, e.load_order) for e in info.listings[0].entries],
                         [("ugc_9.mod", False, None), ("ugc_1.mod", True, 1)])
        self.assertEqual([e.file for e in info.listings[1].entries], ["ugc_2.mod", "mine.mod"])
        self.assertEqual(self.snapshot(), before)

    def test_changes_still_in_the_journal_are_seen_and_the_launcher_is_not_disturbed(self):
        con = make_launcher_db(self.user, [("Main", True, [("mod/ugc_1.mod", True)])], self.mods, wal=True)
        try:
            self.assertTrue((self.user / "launcher-v2.sqlite-wal").is_file())  # the launcher is still "running"
            before = self.snapshot()
            info = hoi4_ugc.read_playsets(self.user)
            self.assertEqual([(e.file, e.enabled) for e in info.entries], [("ugc_1.mod", True)])
            self.assertEqual(self.snapshot(), before)
            con.execute("UPDATE playsets_mods SET enabled = 0")  # the launcher can still write afterwards
            con.commit()
        finally:
            con.close()

    def test_no_launcher_yet_or_no_active_playset(self):
        info = hoi4_ugc.read_playsets(self.user)
        self.assertEqual((info.database, info.error, info.entries), (None, None, []))
        make_launcher_db(self.user, [("Main", False, [("mod/ugc_1.mod", True)])], self.mods)
        info = hoi4_ugc.read_playsets(self.user)
        self.assertEqual((info.active, info.error, info.entries, info.playsets), (None, None, [], ["Main"]))

    def test_an_unexpected_layout_is_reported_not_guessed(self):
        import sqlite3
        con = sqlite3.connect(str(self.user / "launcher-v2.sqlite"))
        con.executescript("CREATE TABLE playsets (id TEXT, title TEXT); CREATE TABLE mods (id TEXT);")
        con.close()
        info = hoi4_ugc.read_playsets(self.user)
        self.assertIn("laid out differently", info.error)
        self.assertIn("playsets.name", info.found)
        self.assertIn("tables: mods, playsets", info.found)
        self.assertEqual(info.entries, [])

    def test_not_a_database(self):
        (self.user / "launcher-v2.sqlite").write_bytes(b"this is not a database" * 50)
        info = hoi4_ugc.read_playsets(self.user)
        self.assertIn("couldn't read", info.error)

    def test_the_newest_of_the_normal_and_beta_launcher_is_used(self):
        make_launcher_db(self.user, [("Normal", True, [])], self.mods)
        beta = self.user / "beta"
        beta.mkdir()
        make_launcher_db(beta, [("Beta", True, [])], self.mods)
        (beta / "launcher-v2.sqlite").rename(self.user / "launcher-v2_openbeta.sqlite")
        os.utime(self.user / "launcher-v2.sqlite", (1_000_000, 1_000_000))
        self.assertEqual(hoi4_ugc.read_playsets(self.user).active, "Beta")

    def test_a_save_during_the_copy_is_noticed_and_the_copy_retried(self):
        import sqlite3
        make_launcher_db(self.user, [("Main", True, [("mod/ugc_1.mod", True), ("mod/ugc_2.mod", True)])], self.mods)
        db = self.user / "launcher-v2.sqlite"
        real_copy = shutil.copyfile
        saves = []

        def copy_while_the_launcher_saves(src, dst):
            out = real_copy(src, dst)
            if not saves:  # the launcher turns mod 2 off right after the first copy was taken
                con = sqlite3.connect(str(db))
                con.execute("UPDATE playsets_mods SET enabled = 0 WHERE position = 1")
                con.commit()
                con.close()
                os.utime(db, ns=(db.stat().st_atime_ns, db.stat().st_mtime_ns + 1_000_000))
                saves.append(1)
            return out

        with mock.patch.object(hoi4_ugc.shutil, "copyfile", copy_while_the_launcher_saves):
            info = hoi4_ugc.read_playsets(self.user)
        self.assertIsNone(info.error)
        self.assertEqual([(e.file, e.enabled) for e in info.entries], [("ugc_1.mod", True), ("ugc_2.mod", False)])  # the saved state

    def test_a_launcher_that_keeps_saving_is_reported_not_guessed(self):
        make_launcher_db(self.user, [("Main", True, [("mod/ugc_1.mod", True)])], self.mods)
        (self.user / "launcher-v2.sqlite-journal").write_bytes(b"save in progress")
        info = hoi4_ugc.read_playsets(self.user)
        self.assertIn("busy saving", info.error)
        self.assertEqual(info.entries, [])

    def test_load_order_counts_only_mods_that_are_on(self):
        import sqlite3
        make_launcher_db(self.user, [("Main", True, [("mod/ugc_1.mod", True), ("mod/ugc_2.mod", False), ("mod/ugc_9.mod", True)])], self.mods)
        con = sqlite3.connect(str(self.user / "launcher-v2.sqlite"))
        con.execute("UPDATE playsets_mods SET position = position * 10")  # gaps, as the launcher may leave
        con.commit()
        con.close()
        info = hoi4_ugc.read_playsets(self.user)
        self.assertEqual([(e.file, e.load_order) for e in info.entries], [("ugc_1.mod", 1), ("ugc_2.mod", None), ("ugc_9.mod", 2)])

    def test_newest_database_counts_its_journal(self):
        make_launcher_db(self.user, [("Normal", True, [])], self.mods)
        beta = self.user / "beta"
        beta.mkdir()
        make_launcher_db(beta, [("Beta", True, [])], self.mods)
        (beta / "launcher-v2.sqlite").rename(self.user / "launcher-v2_openbeta.sqlite")
        os.utime(self.user / "launcher-v2.sqlite", (1_000_000, 1_000_000))  # main file old...
        (self.user / "launcher-v2.sqlite-wal").write_bytes(b"")  # ...but its journal was just written
        self.assertEqual(hoi4_ugc.find_launcher_database(self.user).name, "launcher-v2.sqlite")

    def test_a_change_with_the_same_size_and_time_is_still_noticed(self):
        import sqlite3
        make_launcher_db(self.user, [("Main", True, [("mod/ugc_1.mod", True)])], self.mods)
        db = self.user / "launcher-v2.sqlite"
        real_copy = shutil.copyfile
        saves = []

        def copy_then_the_launcher_saves_invisibly(src, dst):
            out = real_copy(src, dst)
            if not saves:  # same size, same timestamps: only the contents tell
                stat = db.stat()
                con = sqlite3.connect(str(db))
                con.execute("UPDATE playsets_mods SET enabled = 0")
                con.commit()
                con.close()
                os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                self.assertEqual(db.stat().st_size, stat.st_size)
                saves.append(1)
            return out

        with mock.patch.object(hoi4_ugc.shutil, "copyfile", copy_then_the_launcher_saves_invisibly):
            info = hoi4_ugc.read_playsets(self.user)
        self.assertEqual([(e.file, e.enabled) for e in info.entries], [("ugc_1.mod", False)])  # the saved state

    def test_an_empty_or_zeroed_leftover_journal_is_not_a_save_in_progress(self):
        make_launcher_db(self.user, [("Main", True, [("mod/ugc_1.mod", True)])], self.mods)
        for leftover in (b"", b"\0" * 512):
            (self.user / "launcher-v2.sqlite-journal").write_bytes(leftover)
            self.assertIsNone(hoi4_ugc.read_playsets(self.user).error)

    def test_a_file_that_is_not_a_database_is_reported_without_retrying(self):
        (self.user / "launcher-v2.sqlite").write_bytes(b"this is not a database" * 50)
        with mock.patch.object(hoi4_ugc, "_snapshot", wraps=hoi4_ugc._snapshot) as snap:
            info = hoi4_ugc.read_playsets(self.user)
        self.assertIn("not a database", info.error)
        self.assertEqual(snap.call_count, 1)


SOCKET_LINE = ('2026-12-01T14:00:20.730Z (pid:24316) warn [SocketServer]: Error: {"opId":"launcher-update-operation","type":"error",'
               '"Code":"xdelta-patch-failure","Detail":"Execute patch: applying patch to file '
               "'resources/app.asar.unpacked/node_modules/greenworks/lib/steam_api64.dll': xdelta failed to patch\"}\n")
FAILED_LINE = ('2026-12-01T14:00:20.730Z (pid:24316) error [LauncherUpdateHandler]: Error while checking or performing a launcher update: '
               'VError: Performing a launcher update failed: Received error message. Code: "xdelta-patch-failure"\n')


class LauncherHealthTests(unittest.TestCase):
    def setUp(self):
        import datetime
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.logs = Path(self.tmp.name) / "logs"
        self.logs.mkdir()
        self.today = datetime.date(2026, 12, 1)

    def write(self, day, text):
        (self.logs / f"launcher-{day}.log").write_text(text, encoding="utf-8")

    def test_a_failed_launcher_update_is_found_in_its_log(self):
        self.write("2026-12-01", "2026-12-01T14:00:17.248Z (pid:1) info [Other]: fine\n" + SOCKET_LINE + FAILED_LINE)
        problem = hoi4_ugc.find_launcher_update_problem(self.logs, self.today)
        self.assertEqual((problem.time, problem.code, problem.file), ("2026-12-01 14:00", "xdelta-patch-failure", "steam_api64.dll"))

    def test_nothing_is_reported_without_a_failure_or_when_it_is_old_or_logs_are_missing(self):
        self.write("2026-12-01", "2026-12-01T14:00:17.248Z (pid:1) info [LauncherUpdateHandler]: up to date\n")
        self.assertIsNone(hoi4_ugc.find_launcher_update_problem(self.logs, self.today))
        self.write("2026-11-20", FAILED_LINE.replace("2026-12-01", "2026-11-20"))  # too old
        self.assertIsNone(hoi4_ugc.find_launcher_update_problem(self.logs, self.today))
        self.assertIsNone(hoi4_ugc.find_launcher_update_problem(self.logs / "missing", self.today))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LOCALAPPDATA", None)
            self.assertIsNone(hoi4_ugc.find_launcher_update_problem(None, self.today))

    def test_a_failure_that_was_followed_by_a_good_start_is_not_reported(self):
        self.write("2026-12-01", FAILED_LINE + '2026-12-01T15:00:00.000Z (pid:99) info [LauncherUpdateHandler]: Launcher is up to date\n')
        self.assertIsNone(hoi4_ugc.find_launcher_update_problem(self.logs, self.today))
        self.write("2026-12-01", '2026-12-01T09:00:00.000Z (pid:5) info [LauncherUpdateHandler]: Launcher is up to date\n' + FAILED_LINE)
        self.assertIsNotNone(hoi4_ugc.find_launcher_update_problem(self.logs, self.today))  # the latest start failed

    def test_the_three_day_limit_and_other_failure_kinds(self):
        import datetime
        network = ('2026-11-28T09:00:00.000Z (pid:5) error [LauncherUpdateHandler]: Error while checking or performing a launcher update: '
                   'VError: Performing a launcher update failed: network is unreachable\n')
        self.write("2026-11-28", network)
        problem = hoi4_ugc.find_launcher_update_problem(self.logs, self.today)  # exactly 3 days ago: still shown
        self.assertEqual((problem.time, problem.code, problem.file), ("2026-11-28 09:00", None, None))
        self.assertIsNone(hoi4_ugc.find_launcher_update_problem(self.logs, datetime.date(2026, 12, 2)))  # 4 days: dropped

    def test_odd_logs_do_not_hang_or_crash(self):
        start = time.monotonic()
        self.write("2026-12-01", "2026-12-01T14:00:00.000Z (pid:1) error [LauncherUpdateHandler]: " + "launcher update " * 20000 + "\n")
        (self.logs / "launcher-2026-11-30.log").write_bytes(b"\xff\xfe\x00garbage\n" * 1000)
        self.assertIsNone(hoi4_ugc.find_launcher_update_problem(self.logs, self.today))
        self.assertLess(time.monotonic() - start, 5)

    def test_copyable_wording_has_no_names_or_paths_and_matches_the_failure_kind(self):
        user = Path(self.tmp.name) / "user"
        user.mkdir()
        make_launcher_db(user, [("My Secret Playset", True, [("mod/ugc_1.mod", True)])], {"mod/ugc_1.mod": "Secret Mod"})
        network = ('2026-12-01T09:00:00.000Z (pid:5) error [LauncherUpdateHandler]: Error while checking or performing a launcher update: '
                   'VError: Performing a launcher update failed: network is unreachable\n')
        import datetime
        self.write(datetime.date.today().isoformat(), network.replace("2026-12-01", datetime.date.today().isoformat()))
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=["python"]):
            text = " ".join(i.detail for i in hoi4_ugc.check_launcher_setup(user, self.logs))
        self.assertNotIn("Secret", text)
        self.assertNotIn("steam_api64", text)  # that explanation is only for a patch failure
        self.assertIn("couldn't update itself", text)
        self.assertEqual(hoi4_ugc._without_paths("denied: 'C:\\Users\\jo\\Documents\\x.sqlite' /home/bob/a"), "denied: '<path>' <path>")

    def test_a_missing_log_folder_is_a_note_not_a_green_tick(self):
        user = Path(self.tmp.name) / "user2"
        user.mkdir()
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=["python"]):
            items = {i.key: i for i in hoi4_ugc.check_launcher_setup(user, self.logs / "nowhere")}
        self.assertEqual(items["update"].status, "info")

    def test_the_setup_check_reports_each_part_and_changes_nothing(self):
        import datetime
        user = Path(self.tmp.name) / "user"
        user.mkdir()
        make_launcher_db(user, [("Main", True, [("mod/ugc_1.mod", True)])], {"mod/ugc_1.mod": "One"})
        today = datetime.date.today().isoformat()
        self.write(today, FAILED_LINE.replace("2026-12-01", today))
        before = {p.name: p.read_bytes() for p in user.iterdir()}
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=["python"]):
            items = {i.key: i for i in hoi4_ugc.check_launcher_setup(user, self.logs)}
        self.assertEqual([(k, items[k].status) for k in ("database", "running", "update")],
                         [("database", "ok"), ("running", "ok"), ("update", "warn")])
        self.assertIn("1 playset(s)", items["database"].detail)
        self.assertIn("steam_api64", items["update"].detail + (hoi4_ugc.find_launcher_update_problem(self.logs).file or ""))
        self.assertIn("a custom steam_api64.dll", items["update"].detail)  # a patch failure gets the likely reason
        self.assertEqual({p.name: p.read_bytes() for p in user.iterdir()}, before)
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=None):
            items = {i.key: i for i in hoi4_ugc.check_launcher_setup(empty, self.logs / "none")}
        self.assertEqual((items["database"].status, items["running"].status), ("info", "warn"))


class PlaysetSwitchTests(unittest.TestCase):
    """Turning mods on and off in the launcher's active playset, with backup, record and undo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.user = Path(self.tmp.name)
        self.mod_dir = self.user / "mod"
        self.mod_dir.mkdir()
        self.mods = {"mod/ugc_1.mod": "One", "mod/ugc_2.mod": "Two", "mod/mine.mod": "Mine"}
        make_launcher_db(self.user, [("Other", False, [("mod/ugc_1.mod", True)]),
                                     ("Main", True, [("mod/ugc_1.mod", True), ("mod/ugc_2.mod", False), ("mod/mine.mod", True)])],
                         self.mods)
        self.main = hoi4_ugc.read_playsets(self.user).active_id
        self.quiet = mock.patch.object(hoi4_ugc, "_program_names", return_value=["python"])  # the launcher isn't running
        self.quiet.start()
        self.addCleanup(self.quiet.stop)

    def sql(self, statement, *args):
        import sqlite3
        con = sqlite3.connect(str(self.user / "launcher-v2.sqlite"))
        try:
            rows = con.execute(statement, args).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def rows(self):
        return sorted(self.sql("SELECT p.name, m.gameRegistryId, pm.enabled, typeof(pm.enabled) FROM playsets_mods pm"
                               " JOIN playsets p ON p.id = pm.playsetId JOIN mods m ON m.id = pm.modId"))

    def switch(self, wanted, **kw):
        return hoi4_ugc.set_playset_mods(self.user, self.mod_dir, wanted, kw.pop("playset", self.main), **kw)

    def folder(self):
        return self.mod_dir / hoi4_ugc.BACKUP_DIR_NAME / hoi4_ugc.PLAYSET_HISTORY_DIR

    def test_turning_mods_on_and_off_changes_only_those_rows(self):
        before = self.rows()
        record = self.switch({"ugc_1.mod": (True, False), "UGC_2.mod": (False, True)}, database_name="launcher-v2.sqlite")
        self.assertEqual([(c.file, c.name, c.before, c.after) for c in record.changes],
                         [("ugc_1.mod", "One", True, False), ("UGC_2.mod", "Two", False, True)])
        after = self.rows()
        self.assertEqual(after, [("Main", "mod/mine.mod", 1, "integer"), ("Main", "mod/ugc_1.mod", 0, "integer"),
                                 ("Main", "mod/ugc_2.mod", 1, "integer"), ("Other", "mod/ugc_1.mod", 1, "integer")])
        self.assertEqual(len([r for r in before if r not in after]), 2)  # only those two rows changed
        self.assertTrue((self.folder() / f"{record.id}.json").is_file())
        import sqlite3
        con = sqlite3.connect(str(self.folder() / record.backup))  # a full copy of the database from just before
        self.assertEqual(con.execute("SELECT count(*) FROM playsets_mods WHERE enabled = 1").fetchone()[0], 3)
        con.close()
        self.assertEqual(hoi4_ugc.read_playsets(self.user).entries[0].enabled, False)  # the reader sees it

    def test_values_are_written_the_way_the_launcher_wrote_them(self):
        self.sql("UPDATE playsets_mods SET enabled = 'true'")
        self.switch({"ugc_1.mod": (True, False)})
        self.assertIn(("Main", "mod/ugc_1.mod", "false", "text"), self.rows())

    def test_a_mod_changed_in_the_launcher_meanwhile_stops_the_whole_change(self):
        before = self.rows()
        with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
            self.switch({"ugc_1.mod": (True, False), "ugc_2.mod": (True, False)})
        self.assertEqual(cm.exception.code, "changed")
        self.assertEqual(self.rows(), before)  # nothing changed, not even ugc_1
        self.assertFalse(self.folder().exists() and list(self.folder().iterdir()))  # no record, no backup

    def test_refused_unless_the_launcher_is_known_to_be_closed(self):
        before = self.rows()
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=["python", "paradox launcher.exe"]):
            with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
                self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(cm.exception.code, "launcherRunning")
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=None):
            with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
                self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(cm.exception.code, "launcherUnknown")
        self.assertEqual(self.rows(), before)  # nothing changed, no backup or record
        self.assertFalse(self.folder().exists() and list(self.folder().iterdir()))
        record = self.switch({"ugc_1.mod": (True, False)})  # closed: works, so the undo can be tried
        with mock.patch.object(hoi4_ugc, "_program_names", return_value=["python", "paradox launcher.exe"]):
            with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
                hoi4_ugc.undo_playset_change(self.user, self.mod_dir, record.id)  # undo needs it closed too
        self.assertEqual(cm.exception.code, "launcherRunning")

    def test_on_off_values_are_read_the_same_way_everywhere(self):
        for value, on in [(1, True), (True, True), ("1", True), ("true", True), ("True", True), (" TRUE ", True),
                          (0, False), (False, False), ("0", False), ("false", False), ("False", False), (2, False), ("", False)]:
            self.assertEqual(hoi4_ugc._truthy(value), on, repr(value))
        self.assertFalse(hoi4_ugc._truthy(None))
        self.assertTrue(hoi4_ugc._as_bool(None))  # a missing value means "on" for a mod
        self.assertFalse(hoi4_ugc._as_bool("False"))

    def test_a_playset_that_is_not_active_can_be_changed_too(self):
        self.sql("UPDATE playsets SET isActive = CASE name WHEN 'Other' THEN 1 ELSE 0 END")  # "Other" is active; "Main" is not
        record = self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(record.playset, "Main")
        self.assertIn(("Main", "mod/ugc_1.mod", 0, "integer"), self.rows())
        self.assertIn(("Other", "mod/ugc_1.mod", 1, "integer"), self.rows())  # the active one wasn't touched
        self.assertEqual(self.sql("SELECT name FROM playsets WHERE isActive = 1")[0][0], "Other")  # still the same one active
        undo = hoi4_ugc.undo_playset_change(self.user, self.mod_dir, record.id)
        self.assertEqual([(c.file, c.after) for c in undo.changes], [("ugc_1.mod", True)])

    def test_a_playset_that_is_gone_stops_the_change(self):
        before = self.rows()
        with self.assertRaises(hoi4_ugc.PlaysetError):
            self.switch({"ugc_1.mod": (True, False)}, playset="no-such-id")
        self.assertEqual(self.rows(), before)
        with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
            self.switch({"ugc_1.mod": (True, False)}, playset=hoi4_ugc.read_playsets(self.user).active_id,
                        database_name="launcher-v2_openbeta.sqlite")  # the user saw the beta launcher's playsets
        self.assertEqual(cm.exception.code, "changed")

    def test_refused_cases(self):
        before = self.rows()
        with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
            self.switch({"ugc_9.mod": (True, False)})
        self.assertEqual(cm.exception.code, "changed")  # not in the playset
        import sqlite3
        con = sqlite3.connect(str(self.user / "launcher-v2.sqlite"), isolation_level=None)
        con.execute("BEGIN IMMEDIATE")  # the launcher is in the middle of a save
        with mock.patch("sqlite3.connect", side_effect=lambda *a, **k: sqlite3.Connection(a[0], timeout=0.1,
                                                                                         isolation_level=k.get("isolation_level", ""))):
            with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
                self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(cm.exception.code, "busy")
        con.execute("ROLLBACK")
        con.close()
        self.assertEqual(self.rows(), before)
        self.sql("CREATE TRIGGER t AFTER UPDATE ON playsets_mods BEGIN SELECT 1; END")
        with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
            self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(cm.exception.code, "layout")

    def test_unexpected_layout_or_no_database(self):
        empty = self.user / "empty"
        empty.mkdir()
        with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
            hoi4_ugc.set_playset_mods(empty, empty / "mod", {"ugc_1.mod": (True, False)}, "x")
        self.assertEqual(cm.exception.code, "missing")
        import sqlite3
        con = sqlite3.connect(str(empty / "launcher-v2.sqlite"))
        con.executescript("CREATE TABLE playsets (id TEXT); CREATE TABLE mods (id TEXT); CREATE TABLE playsets_mods (x TEXT);")
        con.close()
        with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
            hoi4_ugc.set_playset_mods(empty, empty / "mod", {"ugc_1.mod": (True, False)}, "x")
        self.assertEqual(cm.exception.code, "layout")

    def test_the_backup_is_taken_while_the_database_is_locked_for_the_change(self):
        import sqlite3
        real = hoi4_ugc._backup_database
        seen = []

        def backup_and_check_the_lock(database, target):
            other = sqlite3.connect(str(database), timeout=0, isolation_level=None)
            try:
                other.execute("BEGIN IMMEDIATE")  # nobody else can start a save now
                seen.append("unlocked")
                other.execute("ROLLBACK")
            except sqlite3.OperationalError:
                seen.append("locked")
            finally:
                other.close()
            real(database, target)

        with mock.patch.object(hoi4_ugc, "_backup_database", backup_and_check_the_lock):
            record = self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(seen, ["locked"])
        import sqlite3 as s3
        con = s3.connect(str(self.folder() / record.backup))
        self.assertEqual(con.execute("SELECT count(*) FROM playsets_mods WHERE enabled = 1").fetchone()[0], 3)
        con.close()

    def test_a_history_that_cant_be_saved_is_a_warning_not_an_error(self):
        with mock.patch.object(hoi4_ugc, "_write_bytes_atomic", side_effect=OSError(28, "No space left on device")):
            record = self.switch({"ugc_1.mod": (True, False)})
        self.assertIn("The change was made", record.warning)
        self.assertIn(("Main", "mod/ugc_1.mod", 0, "integer"), self.rows())  # it stands
        self.assertTrue((self.folder() / record.backup).is_file())  # and the backup is kept
        self.assertEqual(hoi4_ugc.list_playset_history(self.mod_dir), [])

    def test_undo_goes_back_to_the_same_playset_and_leaves_later_changes_alone(self):
        first = self.switch({"ugc_1.mod": (True, False), "mine.mod": (True, False)})
        self.switch({"mine.mod": (False, True)})  # turned back on by hand later
        self.sql("UPDATE playsets SET isActive = CASE name WHEN 'Other' THEN 1 ELSE 0 END")  # and another playset is active now
        history = hoi4_ugc.list_playset_history(self.mod_dir)
        self.assertEqual(history[1].id, first.id)  # newest first
        undo = hoi4_ugc.undo_playset_change(self.user, self.mod_dir, first.id)
        self.assertEqual([(c.file, c.after) for c in undo.changes], [("ugc_1.mod", True)])
        self.assertEqual(undo.skipped, ["mine.mod"])  # changed again since: left as it is
        self.assertEqual((undo.undo_of, undo.playset), (first.id, "Main"))
        self.assertEqual(undo.changes[0].name, "One")  # its real name, though "Main" isn't active any more
        self.assertIn(("Main", "mod/ugc_1.mod", 1, "integer"), self.rows())
        self.assertIn(("Other", "mod/ugc_1.mod", 1, "integer"), self.rows())  # the active one wasn't touched
        with self.assertRaises(hoi4_ugc.PlaysetError):
            hoi4_ugc.undo_playset_change(self.user, self.mod_dir, "20200101-000000")

    def test_old_database_copies_are_pruned(self):
        with mock.patch.object(hoi4_ugc, "MAX_PLAYSET_DB_BACKUPS", 2):
            for i in range(4):
                self.switch({"ugc_1.mod": (i % 2 == 0, i % 2 == 1)})
        self.assertEqual(len(list(self.folder().glob("*.sqlite.bak"))), 2)
        self.assertEqual(len(hoi4_ugc.list_playset_history(self.mod_dir)), 4)  # the records all stay

    def test_a_clock_set_back_does_not_put_new_backups_before_old_ones(self):
        folder = self.folder()
        folder.mkdir(parents=True)
        hour_ahead = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() + 3600))  # the clock was an hour ahead before
        (folder / f"{hour_ahead}.json").write_text("{}", encoding="utf-8")
        self.assertEqual(hoi4_ugc._run_stamp(folder), hour_ahead)
        self.assertEqual(hoi4_ugc._run_stamp(folder / "missing"), time.strftime("%Y%m%d-%H%M%S"))  # no folder yet
        record = self.switch({"ugc_1.mod": (True, False)})
        self.assertTrue(record.id.startswith(hour_ahead + "-"), record.id)  # sorts after the older one
        self.assertEqual(hoi4_ugc.list_playset_history(self.mod_dir)[0].id, record.id)  # and is listed as the newest

    def test_odd_or_far_future_names_do_not_hold_the_names_in_the_future(self):
        folder = self.folder()
        folder.mkdir(parents=True)
        for name in ("20991231-120000.json", "99999999-999999.json", "x123456789-1234567y.json", "20261301-000000.bak"):
            (folder / name).write_text("{}", encoding="utf-8")
        got = hoi4_ugc._run_stamp(folder)
        self.assertEqual(got[:2], "20")
        self.assertLess(got, "20990101-000000")  # none of them counted
        self.assertLessEqual(abs(time.mktime(time.strptime(got, "%Y%m%d-%H%M%S")) - time.time()), 5)

    def test_the_newest_copies_are_kept_while_the_clock_is_behind(self):
        folder = self.folder()
        folder.mkdir(parents=True)
        hour_ahead = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() + 3600))
        (folder / f"{hour_ahead}.json").write_text("{}", encoding="utf-8")
        (folder / f"{hour_ahead}.sqlite.bak").write_bytes(b"old")
        with mock.patch.object(hoi4_ugc, "MAX_PLAYSET_DB_BACKUPS", 2):
            records = [self.switch({"ugc_1.mod": (i % 2 == 0, i % 2 == 1)}) for i in range(3)]
        left = sorted(p.name for p in folder.glob("*.sqlite.bak"))
        self.assertEqual(left, sorted(f"{r.id}.sqlite.bak" for r in records[1:]))  # the two newest; the old one went

    def test_ugc_runs_use_the_same_ordering(self):
        mod_dir = Path(self.tmp.name) / "mod_for_runs"
        root = mod_dir / hoi4_ugc.BACKUP_DIR_NAME
        hour_ahead = time.strftime("%Y%m%d-%H%M%S", time.localtime(time.time() + 3600))
        (root / hour_ahead).mkdir(parents=True)  # an earlier run's folder
        self.assertEqual(hoi4_ugc.Backup(mod_dir, dry_run=True).stamp, hour_ahead)
        (root / hour_ahead).rmdir()
        self.assertEqual(hoi4_ugc.Backup(mod_dir, dry_run=True).stamp, time.strftime("%Y%m%d-%H%M%S"))

    @unittest.skipUnless(os.name == "nt", "asks Windows for its process list")
    def test_windows_process_list_without_tasklist(self):
        self.quiet.stop()  # this one uses the real process list
        names = hoi4_ugc._windows_process_names()
        self.assertIsNotNone(names)
        self.assertTrue(any(n.lower().startswith("python") for n in names), names[:10])
        found = hoi4_ugc._program_names()
        self.assertTrue(found and any(n.startswith("python") for n in found))
        with mock.patch.object(hoi4_ugc, "_windows_process_names", return_value=None), \
                mock.patch("subprocess.run", side_effect=OSError("tasklist is blocked")):
            self.assertIsNone(hoi4_ugc._program_names())  # nothing could be listed: unknown, so switching is refused
        csv = b'"System","4","Services","0","100 K"\r\n"Paradox Launcher.exe","5","Console","1","9 K"\r\n'
        fake = types.SimpleNamespace(returncode=0, stdout=csv)
        with mock.patch.object(hoi4_ugc, "_windows_process_names", return_value=None), mock.patch("subprocess.run", return_value=fake):
            self.assertIn("paradox launcher.exe", hoi4_ugc._program_names())  # the tasklist fallback still works

    def test_launcher_running_check(self):
        self.quiet.stop()
        for names, expected in ((["systemd", "paradox launcher.exe"], True),   # Windows, or Proton
                                (["bash", "paradox launche"], True),          # Linux "comm", cut to 15 characters
                                (["paradox-launcher"], True), (["dowser.exe"], True),
                                (["bash", "vim"], False), (None, None)):
            with mock.patch.object(hoi4_ugc, "_program_names", return_value=names):
                self.assertEqual(hoi4_ugc.launcher_running(), expected, names)

    @unittest.skipUnless(Path("/proc/self/cmdline").is_file(), "reads Linux /proc")
    def test_program_names_are_names_not_arguments(self):
        import subprocess
        self.quiet.stop()  # this one looks at the real process list
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "Paradox Launcher"])  # only mentions it
        try:
            time.sleep(0.3)
            self.assertIsNone(proc.poll())  # really running
            self.assertFalse(hoi4_ugc.launcher_running())
        finally:
            proc.kill()
            proc.wait()

    def test_a_backup_that_cant_be_saved_changes_nothing(self):
        before = self.rows()
        with mock.patch.object(hoi4_ugc, "_backup_database", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(hoi4_ugc.PlaysetError) as cm:
                self.switch({"ugc_1.mod": (True, False)})
        self.assertEqual(cm.exception.code, "backup")
        self.assertIn("nothing was changed", str(cm.exception))
        self.assertEqual(self.rows(), before)
        self.switch({"ugc_1.mod": (True, False)})  # and the database isn't left locked
