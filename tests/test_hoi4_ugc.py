import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import hoi4_ugc  # noqa: E402


class Hoi4UgcTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.workshop = root / "steamapps" / "workshop" / "content" / "394360"
        self.mod_dir = root / "mod"
        self.workshop.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def add_mod(self, wid, descriptor):
        folder = self.workshop / wid
        folder.mkdir()
        (folder / "descriptor.mod").write_text(descriptor, encoding="utf-8")
        return folder

    def test_descriptor_gets_path_and_remote_id(self):
        folder = self.add_mod("111", 'version="1.0"\nname="Test Mod"\npath="old/path"\n')
        text = hoi4_ugc.build_ugc_descriptor(folder, "111")
        self.assertIn('name="Test Mod"', text)
        self.assertIn('remote_file_id="111"', text)
        self.assertIn(f'path="{folder.as_posix()}"', text)
        self.assertNotIn("old/path", text)

    def test_existing_remote_id_kept_once(self):
        folder = self.add_mod("222", 'name="X"\nremote_file_id="222"\n')
        text = hoi4_ugc.build_ugc_descriptor(folder, "222")
        self.assertEqual(text.count("remote_file_id"), 1)

    def test_zip_only_mod_uses_archive(self):
        folder = self.workshop / "333"
        folder.mkdir()
        (folder / "mod.zip").write_bytes(b"")
        text = hoi4_ugc.build_ugc_descriptor(folder, "333")
        self.assertIn("archive=", text)

    def test_sync_creates_then_reports_ok_and_prunes_orphans(self):
        self.add_mod("444", 'name="Alpha"\n')
        self.mod_dir.mkdir()
        (self.mod_dir / "ugc_999.mod").write_text('name="Gone"\n', encoding="utf-8")

        args = ["--workshop-dir", str(self.workshop), "--mod-dir", str(self.mod_dir)]
        self.assertEqual(hoi4_ugc.main(args + ["--check"]), 1)
        self.assertEqual(hoi4_ugc.main(args + ["--prune"]), 0)

        self.assertTrue((self.mod_dir / "ugc_444.mod").is_file())
        self.assertFalse((self.mod_dir / "ugc_999.mod").exists())
        statuses = {r.workshop_id: r.status for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}
        self.assertEqual(statuses, {"444": "ok"})

    def test_outdated_detected(self):
        self.add_mod("555", 'name="Beta"\n')
        self.mod_dir.mkdir()
        (self.mod_dir / "ugc_555.mod").write_text('name="Beta"\npath="wrong"\n', encoding="utf-8")
        statuses = {r.workshop_id: r.status for r in hoi4_ugc.scan([self.workshop], self.mod_dir)}
        self.assertEqual(statuses["555"], "outdated")

    def test_library_folders_parsing(self):
        vdf = '"libraryfolders"\n{\n "0"\n {\n  "path"  "D:\\\\SteamLibrary"\n }\n}\n'
        self.assertEqual(hoi4_ugc.parse_library_folders(vdf), [Path("D:\\SteamLibrary")])


if __name__ == "__main__":
    unittest.main()
