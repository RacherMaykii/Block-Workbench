import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import session


class SaveAsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.parent = self.root / "minecraftWorlds"
        self.original = self.parent / "LanGame-test"
        self.work = self.root / "session" / "world"
        for path, data in ((self.original, b"original"), (self.work, b"edited")):
            (path / "db").mkdir(parents=True)
            (path / "level.dat").write_bytes(data)
            (path / "db" / "CURRENT").write_bytes(b"MANIFEST-000001")
        self.archive = self.parent / "history.zip"
        self.archive.write_bytes(b"history")
        for key, value in {
            "CURRENT_SESSION": self.work.parent,
            "SESSION_WORLD": self.work,
            "SESSION_FILE": self.work.parent / "session.json",
            "ensure_app_dirs": lambda: None,
            "diagnostics": unittest.mock.Mock(),
        }.items():
            p = patch.object(session, key, value)
            p.start()
            self.addCleanup(p.stop)
        self.world = session.WorldSession()
        self.world.info = session.SessionInfo(self.original, self.work, "minecraft:overworld", 1)

    def test_parent_siblings_and_original_survive_save_as_and_save_back(self):
        (self.parent / "LanGame-test_2").mkdir()
        saved = self.world.save_as(self.parent)
        self.assertEqual(saved, self.parent / "LanGame-test_3")
        self.assertEqual((saved / "level.dat").read_bytes(), b"edited")
        (self.work / "level.dat").write_bytes(b"updated")
        self.world.save_to_original()
        self.assertEqual((saved / "level.dat").read_bytes(), b"updated")
        self.assertTrue((self.parent / "LanGame-test_2").is_dir())
        self.assertEqual((self.original / "level.dat").read_bytes(), b"original")
        self.assertEqual(self.archive.read_bytes(), b"history")

    def test_legacy_recovered_session_cannot_replace_collection(self):
        self.world.info.original_path = self.parent
        self.world._write_session()
        self.world.recover()
        with self.assertRaises(ValueError):
            self.world.save_to_original()
        self.assertEqual(self.archive.read_bytes(), b"history")
        self.assertEqual(self.world.save_as(self.parent), self.parent / "World")

    def test_reject_nested_destinations(self):
        for folder in (self.original, self.original / "db", self.work, self.work.parent):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                self.world.save_as(folder)
        self.assertEqual(self.world.info.original_path, self.original)

    def test_failure_preserves_every_existing_path(self):
        before = set(self.parent.iterdir())
        with patch("shutil.copytree", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.world.save_as(self.parent)
        self.assertEqual(before, set(self.parent.iterdir()))
        self.assertEqual(self.world.info.original_path, self.original)

    def test_direct_mode_copies_without_redirecting_live_edits(self):
        self.world.info.safe_operation_mode = False
        self.world.info.world_path = self.original
        saved = self.world.save_as(self.parent)
        self.assertEqual(saved, self.parent / "LanGame-test_2")
        self.assertEqual(self.world.info.world_path, self.original)
        self.assertEqual(self.world.info.original_path, self.original)

    def test_failed_switch_preserves_open_work_and_session_metadata(self):
        self.world._write_session()
        before = session.SESSION_FILE.read_bytes()
        old = self.world.info
        with patch.object(self.world, "_database_lock_status", return_value=(False, "")), \
             patch("shutil.copytree", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.world.open_world_copy(self.original)
        self.assertIs(self.world.info, old)
        self.assertEqual(session.SESSION_FILE.read_bytes(), before)
        self.assertEqual((self.work / "level.dat").read_bytes(), b"edited")
        self.assertEqual((self.original / "level.dat").read_bytes(), b"original")

    def test_never_open_active_copy_as_next_session(self):
        for method in (self.world.open_world_copy, self.world.open_world_direct):
            with self.assertRaises(ValueError):
                method(self.work)
            self.assertEqual((self.work / "level.dat").read_bytes(), b"edited")
