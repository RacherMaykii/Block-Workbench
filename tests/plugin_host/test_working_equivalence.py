from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.leveldb_backend import open_leveldb
from core.plugin_working_equivalence import check_working_equivalence
from core.plugin_writeback import _manifest


def _world(path: Path) -> None:
    path.mkdir()
    (path / "level.dat").write_bytes(b"level")
    db = open_leveldb(path / "db", create_if_missing=True)
    try:
        db.put_batch({b"alpha": b"one", b"beta": b"two"})
    finally:
        db.close()


class WorkingEquivalenceTests(unittest.TestCase):
    def fixture(self, root: Path):
        source = root / "source"
        baseline = root / "baseline"
        working = root / "working"
        scratch = root / "scratch"
        _world(source)
        shutil.copytree(source, baseline, ignore=lambda directory, names: {"LOCK"} if Path(directory).name == "db" else set())
        shutil.copytree(source, working, ignore=lambda directory, names: {"LOCK"} if Path(directory).name == "db" else set())
        scratch.mkdir()
        return baseline, working, scratch, _manifest(source), _manifest(baseline)

    def compare(self, baseline, working, scratch, source_manifest, baseline_manifest, reader=_manifest):
        return check_working_equivalence(
            working, baseline, source_manifest, baseline_manifest, scratch, reader,
        )

    def test_real_read_open_physical_rotation_is_logically_equal(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            before = _manifest(working)
            db = open_leveldb(working / "db", create_if_missing=False)
            try:
                self.assertEqual(dict(db.iterate()), {b"alpha": b"one", b"beta": b"two"})
            finally:
                db.close()
            self.assertNotEqual(_manifest(working), before)
            result = self.compare(baseline, working, scratch, expected, baseline_files)
            self.assertTrue(result.matches)
            self.assertEqual(result.mode, "logical-equal")
            self.assertEqual(result.working_record_count, 2)

    def test_actual_record_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            db = open_leveldb(working / "db", create_if_missing=False)
            try:
                db.put(b"gamma", b"three")
            finally:
                db.close()
            result = self.compare(baseline, working, scratch, expected, baseline_files)
            self.assertFalse(result.matches)
            self.assertEqual(result.mode, "logical-changed")
            self.assertEqual(result.working_record_count, 3)

    def test_non_database_change_is_rejected_without_db_open(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            (working / "level.dat").write_bytes(b"recent edit")
            result = self.compare(baseline, working, scratch, expected, baseline_files)
            self.assertFalse(result.matches)
            self.assertEqual(result.mode, "non-db-changed")
            self.assertEqual(result.working_record_count, 0)

    def test_change_during_copy_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            db = open_leveldb(working / "db", create_if_missing=False)
            db.close()
            working_reads = 0

            def unstable_reader(path: Path):
                nonlocal working_reads
                result = _manifest(path)
                if path.resolve() == working.resolve():
                    working_reads += 1
                    if working_reads == 2:
                        (working / "level.dat").write_bytes(b"changed during copy")
                        result = _manifest(path)
                return result

            result = self.compare(
                baseline, working, scratch, expected, baseline_files, unstable_reader,
            )
            self.assertFalse(result.matches)
            self.assertEqual(result.mode, "working-copy-unstable")

    def test_snapshot_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            db = open_leveldb(working / "db", create_if_missing=False)
            db.close()

            def mismatching_snapshot_reader(path: Path):
                result = _manifest(path)
                if path.name == "working" and path.parent.name.startswith(".working-equivalence-"):
                    result.append({"path": "copied-extra", "bytes": 1, "sha256": "unexpected"})
                return result

            result = self.compare(
                baseline, working, scratch, expected, baseline_files, mismatching_snapshot_reader,
            )
            self.assertFalse(result.matches)
            self.assertEqual(result.mode, "working-snapshot-mismatch")

    def test_source_change_during_logical_digest_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            db = open_leveldb(working / "db", create_if_missing=False)
            db.close()
            from core.plugin_working_equivalence import _logical_digest

            calls = 0

            def mutate_after_digest(world):
                nonlocal calls
                result = _logical_digest(world)
                calls += 1
                if calls == 1:
                    (working / "level.dat").write_bytes(b"changed during digest")
                return result

            with patch("core.plugin_working_equivalence._logical_digest", side_effect=mutate_after_digest):
                result = self.compare(baseline, working, scratch, expected, baseline_files)
            self.assertFalse(result.matches)
            self.assertEqual(result.mode, "working-digest-unstable")

    def test_database_close_failure_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            baseline, working, scratch, expected, baseline_files = self.fixture(Path(temporary))
            db = open_leveldb(working / "db", create_if_missing=False)
            db.close()

            class BadClose:
                def iterate(self):
                    return iter([(b"alpha", b"one"), (b"beta", b"two")])

                def close(self):
                    raise RuntimeError("close failed")

            with patch("core.plugin_working_equivalence.open_leveldb", return_value=BadClose()):
                result = self.compare(baseline, working, scratch, expected, baseline_files)
            self.assertFalse(result.matches)
            self.assertEqual(result.mode, "comparison-failed")


if __name__ == "__main__":
    unittest.main()
