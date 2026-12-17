"""Regression coverage for development rules and extracted shared helpers."""
import json
from pathlib import Path
import tempfile
import typing
import unittest

from core import bedrock_nbt, diagnostics, level_dat, player_data
from core.plugin_baseline_files import _file_manifest
from core.plugin_writeback import _manifest
from tools.check_file_sizes import LIMIT, check, source_sizes, unique_fields


class FilePolicyTests(unittest.TestCase):
    def setUp(self):
        self.rule = {"max_lines": LIMIT + 2, "reason": "legacy", "split_plan": "extract reader"}

    def test_limit_and_registered_maximum_are_inclusive(self):
        self.assertEqual(check({"a": LIMIT}, {}), [])
        self.assertTrue(check({"a": LIMIT + 1}, {}))
        self.assertEqual(check({"a": LIMIT + 2}, {"a": self.rule}), [])
        self.assertTrue(check({"a": LIMIT + 3}, {"a": self.rule}))

    def test_missing_and_obsolete_exceptions(self):
        self.assertTrue(check({}, {"a": self.rule}))
        self.assertTrue(check({"a": LIMIT}, {"a": self.rule}))

    def test_incomplete_or_duplicate_exception(self):
        for field, bad in (("reason", " "), ("split_plan", []), ("max_lines", True)):
            with self.subTest(field=field):
                self.assertTrue(check({"a": LIMIT+1}, {"a": {**self.rule, field: bad}}))
        with self.assertRaises(ValueError):
            json.loads('{"core/a.py": {}, "core/a.py": {}}', object_pairs_hook=unique_fields)

    def test_owned_sources_only_and_physical_line_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("entry.py", "core/nested/foo.py", "core/__pycache__/a.py", "artifacts/b.py"):
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(b"\xef\xbb\xbf# note\r\n\r\nx = 2")
            self.assertEqual(source_sizes(root), {"entry.py": 3, "core/nested/foo.py": 3})


class SharedHelperTests(unittest.TestCase):
    def test_worker_exports_resolve_their_own_type_annotations(self):
        from ui import workers

        for name in workers.__all__:
            worker = getattr(workers, name)
            with self.subTest(worker=name):
                for method in vars(worker).values():
                    if getattr(method, "__annotations__", None):
                        typing.get_type_hints(method)

    def test_manifest_tracks_world_files_except_leveldb_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "db").mkdir()
            for name in ("level.dat", "db/LOCK", "db/letters", "LOCK"):
                (root / name).write_bytes(b"abc")
            manifest = _file_manifest(root)
            self.assertEqual({f["path"] for f in manifest}, {"level.dat", "db/letters", "LOCK"})
            (root / "db/LOCK").write_bytes(b"changed")
            self.assertEqual(manifest, _manifest(root))
            (root / "db/letters").write_bytes(b"def")
            self.assertNotEqual(manifest, _manifest(root))

    def test_preserve_byte_array_display_in_both_editors(self):
        tag = bedrock_nbt.ByteArrayTag(b"abc")
        self.assertEqual(bedrock_nbt.tag_display_value(tag), "3 bytes")
        for editor in (player_data, level_dat):
            self.assertEqual(editor.tag_display_value(tag), "3 entries")
            self.assertEqual(editor.tag_display_value(bedrock_nbt.IntTag(12)), "12")

    def test_diagnostic_redaction_and_counter_names(self):
        data = diagnostics._redact({"payload": {"nbt": b"contents", "player_id": 1234}})
        self.assertEqual(data["payload"]["nbt"]["bytes_len"], 8)
        self.assertNotIn("contents", json.dumps(data))
        self.assertTrue(data["payload"]["player_id"]["redacted"])
        self.assertIn("dirty_reason.unknown", diagnostics.KNOWN_COUNTERS)
