"""Cross-tool changes and independent rollback references for AI writeback."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugin_writeback import PluginWritebackError, _manifest
from core.world_changes import exclusive_world, revision, tracked_open
from tests.plugin_host import test_writeback as wb


class SessionProtectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.fixture = wb.PluginWritebackTests()
        self.api, self.session, baseline, working, original = self.fixture.fixture(Path(temp.name))
        self.working = working
        self.original = original
        self.session.info.original_manifest = _manifest(original)
        for world in (working, baseline):
            (world / "db" / "map").write_bytes(b"working-map")
        files = _manifest(baseline)
        self.api.baseline.metadata["files"] = files
        self.api.baseline.metadata["source"]["files"] = files

    def test_previous_edits_are_saved_and_original_backup_is_distinct(self):
        result = self.fixture.run_writeback(self.api)
        self.assertEqual((self.original / "db/map").read_bytes(), b"working-map")
        self.assertFalse((Path(result["backup_path"]) / "db/map").exists())

    def test_failure_preserves_distinct_precommit_states(self):
        working, original = _manifest(self.working), _manifest(self.original)
        self.session.mode = "fail_after"
        with self.assertRaises(PluginWritebackError):
            self.fixture.run_writeback(self.api)
        self.assertEqual(_manifest(self.working), working)
        self.assertEqual(_manifest(self.original), original)

    def test_externally_modified_original_is_not_adopted(self):
        (self.original / "db/map").write_bytes(b"external")
        with self.assertRaises(PluginWritebackError) as caught:
            self.fixture.run_writeback(self.api)
        self.assertEqual(caught.exception.code, "ORIGINAL_CHANGED")
        self.assertEqual((self.original / "db/map").read_bytes(), b"external")

    def test_switch_during_staging_rejected(self):
        with patch.object(self.api, "_session_id", side_effect=["session", "switched"]):
            with self.assertRaises(PluginWritebackError) as caught:
                self.fixture.run_writeback(self.api)
        self.assertEqual(caught.exception.code, "BASELINE_SESSION_MISMATCH")
        self.assertFalse((self.original / "db/map").exists())

    def test_open_database_blocks_replacement_and_read_does_not_invalidate(self):
        version = revision(self.working)
        db = tracked_open(lambda *_: unittest.mock.Mock(), self.working / "db", False)
        try:
            with self.assertRaises(RuntimeError):
                with exclusive_world(self.working):
                    self.fail("must not replace a database in use")
            self.assertEqual(revision(self.working), version)
            db.put(b"map", b"new")
            self.assertNotEqual(revision(self.working), version)
        finally:
            db.close()
        with exclusive_world(self.working):
            with self.assertRaises(RuntimeError):
                tracked_open(lambda *_: None, self.working / "db", False)
