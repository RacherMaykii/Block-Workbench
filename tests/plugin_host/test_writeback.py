from __future__ import annotations

import shutil
import json
import tempfile
import unittest
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import patch

from core.plugin_api import PluginHostAPI, PluginHostAPIError
from core.plugin_writeback import PluginWritebackError, _manifest, write_patch_to_original


def _world(path: Path, value: bytes = b"original") -> None:
    (path / "db").mkdir(parents=True)
    (path / "db" / "CURRENT").write_bytes(value)
    (path / "level.dat").write_bytes(b"level")


class _Session:
    def __init__(self, original: Path, working: Path, mode: str = "success") -> None:
        self.info = SimpleNamespace(
            original_path=original,
            world_path=working,
            safe_operation_mode=True,
            dimension="minecraft:overworld",
            opened_at=1.0,
        )
        self.lock = RLock()
        self.mode = mode
        self.busy = False

    def _database_lock_status(self, _path: Path):
        return self.busy, "busy" if self.busy else ""

    def _replace_directory(self, replacement: Path, destination: Path) -> None:
        old = destination.parent / f".{destination.name}.old"
        if old.exists():
            shutil.rmtree(old)
        if destination.exists():
            destination.rename(old)
        replacement.rename(destination)
        shutil.rmtree(old, ignore_errors=True)

    def save_to_original(self) -> None:
        if self.mode == "fail_before":
            raise RuntimeError("precommit failure")
        if self.mode == "concurrent":
            (self.info.original_path / "db" / "CURRENT").write_bytes(b"game-update")
            raise RuntimeError("game changed original")
        replacement = self.info.original_path.parent / ".save-replacement"
        shutil.copytree(self.info.world_path, replacement)
        self._replace_directory(replacement, self.info.original_path)
        if self.mode == "fail_after":
            raise RuntimeError("postcommit failure")


class _API:
    def __init__(self, root: Path, baseline: Path, session: _Session) -> None:
        files = _manifest(baseline)
        self.data_root = root / "data"
        self.data_root.mkdir()
        self.baseline = SimpleNamespace(
            baseline_id="b-test",
            world_path=baseline,
            dimension="minecraft:overworld",
            metadata={"files": files, "source": {"files": files, "session_id": "session"}},
        )
        self.session = session
        self.eligible = True

    def validate_export_patch(self, *_args):
        return {
            "eligible": self.eligible,
            "code": "ELIGIBLE",
            "policy": {"id": "test"},
            "validation": {"region": {"min": [0, 0, 0], "max": [1, 1, 1]}},
        }

    def _load_baseline(self, *_args, **_kwargs):
        return self.baseline

    def _require_safe_session(self):
        return self.session

    def _session_id(self, _info):
        return "session"

    def _session_marker(self, info):
        return (str(info.world_path), str(info.original_path), info.opened_at, info.safe_operation_mode)

    def _ensure_same_safe_session(self, session, marker):
        if self._session_marker(session.info) != marker:
            raise RuntimeError("session changed")


class PluginWritebackTests(unittest.TestCase):
    def fixture(self, root: Path, mode: str = "success"):
        baseline, working, original = root / "baseline", root / "working", root / "original"
        for path in (baseline, working, original):
            _world(path)
        session = _Session(original, working, mode)
        return _API(root, baseline, session), session, baseline, working, original

    @staticmethod
    def run_writeback(api: _API):
        change = {"before": {"name": "minecraft:air"}}

        def apply(world, *_args):
            (world / "db" / "CURRENT").write_bytes(b"patched")
            return {"independent_reopen_readback": True}

        with patch("core.plugin_writeback.apply_supported_patch", side_effect=apply):
            return write_patch_to_original(api, "b-test", {}, [change], None, lambda tag: tag, str)

    def test_success_keeps_verified_backup_and_syncs_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, _session, _baseline, working, original = self.fixture(Path(temporary))
            result = self.run_writeback(api)
            self.assertTrue(result["ok"])
            self.assertTrue(result["baseline_consumed"])
            report = json.loads(Path(result['diagnostic_path']).read_text(encoding='utf8'))
            self.assertEqual(report['status'], 'success')
            self.assertEqual(report['original_path'], str(original))
            self.assertTrue(all(check['matches'] for check in report['checks']))
            self.assertEqual((working / "db" / "CURRENT").read_bytes(), b"patched")
            self.assertEqual((original / "db" / "CURRENT").read_bytes(), b"patched")
            backup = Path(result["backup_path"])
            self.assertTrue(backup.is_dir())
            self.assertEqual((backup / "db" / "CURRENT").read_bytes(), b"original")

    def test_stale_working_or_original_is_rejected_before_commit(self):
        for stale in ("working", "original"):
            with self.subTest(stale=stale), tempfile.TemporaryDirectory() as temporary:
                api, _session, _baseline, working, original = self.fixture(Path(temporary))
                target = working if stale == "working" else original
                (target / "db" / "CURRENT").write_bytes(b"recent-edit")
                with self.assertRaises(PluginWritebackError) as caught:
                    self.run_writeback(api)
                self.assertEqual(caught.exception.code, "WORKING_COPY_CHANGED" if stale == "working" else "ORIGINAL_CHANGED")
                report_path = next((api.data_root / 'diagnostics').glob('writeback-*.json'))
                report = json.loads(report_path.read_text(encoding='utf8'))
                self.assertEqual(report['status'], 'failed')
                failed = [check for check in report['checks'] if not check['matches']]
                self.assertEqual(failed[0]['differences'][0]['path'], 'db/CURRENT')
                self.assertIn(str(report_path), str(caught.exception))
                self.assertEqual((original / "db" / "CURRENT").read_bytes(), b"recent-edit" if stale == "original" else b"original")

    def test_failure_before_original_commit_restores_only_working(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, _session, _baseline, working, original = self.fixture(Path(temporary), "fail_before")
            with self.assertRaises(PluginWritebackError):
                self.run_writeback(api)
            self.assertEqual((working / "db" / "CURRENT").read_bytes(), b"original")
            self.assertEqual((original / "db" / "CURRENT").read_bytes(), b"original")

    def test_failure_after_our_commit_rolls_both_copies_back(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, _session, _baseline, working, original = self.fixture(Path(temporary), "fail_after")
            with self.assertRaises(PluginWritebackError):
                self.run_writeback(api)
            self.assertEqual((working / "db" / "CURRENT").read_bytes(), b"original")
            self.assertEqual((original / "db" / "CURRENT").read_bytes(), b"original")

    def test_concurrent_original_change_is_never_overwritten_by_rollback(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, _session, _baseline, working, original = self.fixture(Path(temporary), "concurrent")
            with self.assertRaises(PluginWritebackError) as caught:
                self.run_writeback(api)
            self.assertIn("并发变化，未覆盖", str(caught.exception))
            self.assertEqual((working / "db" / "CURRENT").read_bytes(), b"original")
            self.assertEqual((original / "db" / "CURRENT").read_bytes(), b"game-update")

    def test_ineligible_patch_never_creates_backup_or_changes_worlds(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, _session, _baseline, working, original = self.fixture(Path(temporary))
            api.eligible = False
            result = self.run_writeback(api)
            self.assertFalse(result["ok"])
            self.assertEqual((working / "db" / "CURRENT").read_bytes(), b"original")
            self.assertEqual((original / "db" / "CURRENT").read_bytes(), b"original")
            self.assertFalse((Path(temporary) / ".chunk_workbench_backups").exists())

    def test_public_api_delegates_and_translates_writeback_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            api = PluginHostAPI(Path(temporary))
            with patch("core.plugin_api._write_patch_to_original", return_value={"ok": True}) as delegated:
                self.assertTrue(api.write_patch_to_original("b", {}, [])["ok"])
                delegated.assert_called_once()
            failure = PluginWritebackError("ORIGINAL_CHANGED", "stale")
            with patch("core.plugin_api._write_patch_to_original", side_effect=failure):
                with self.assertRaises(PluginHostAPIError) as caught:
                    api.write_patch_to_original("b", {}, [])
            self.assertEqual(caught.exception.code, "ORIGINAL_CHANGED")
            self.assertTrue(api.capabilities()["write_patch_to_original"]["persistent_backup"])


if __name__ == "__main__":
    unittest.main()
