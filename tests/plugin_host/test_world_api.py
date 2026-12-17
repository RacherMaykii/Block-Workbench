from __future__ import annotations

import struct
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_api import MAX_PATCH_CHANGES, MAX_REGION_AXIS, MAX_REGION_BLOCKS, PluginHostAPI, PluginHostAPIError, _parse_region
from core.session import WorldSession


def _palette(name: str, *, states: dict | None = None, version: int = 1) -> NamedTag:
    state_tags = CompoundTag()
    for key, value in (states or {}).items():
        state_tags[key] = IntTag(value) if isinstance(value, int) else StringTag(value)
    return NamedTag(CompoundTag({"name": StringTag(name), "states": state_tags, "version": IntTag(version)}))


class _FakeDB:
    def __init__(self, values: dict[bytes, bytes]) -> None:
        self.values = dict(values)
        self.closed = False

    def iterate(self):
        return iter(self.values.items())

    def close(self) -> None:
        self.closed = True


@dataclass
class _Info:
    original_path: Path
    world_path: Path
    dimension: str = "minecraft:overworld"
    opened_at: float = 100.0
    safe_operation_mode: bool = True


class _Session:
    def __init__(self, info: _Info) -> None:
        self.info = info


class PluginHostWorldApiTests(unittest.TestCase):
    def _make_api(
        self,
        root: Path,
        *,
        safe: bool = True,
        region_selection_requester=None,
    ) -> tuple[PluginHostAPI, Path]:
        original = root / "original"
        source = root / "safe-copy"
        for world in (original, source):
            (world / "db").mkdir(parents=True)
            (world / "level.dat").write_bytes(b"level-data")
            (world / "db" / "CURRENT").write_bytes(b"CURRENT")
        info = _Info(original, source, safe_operation_mode=safe)
        return PluginHostAPI(
            root / "data",
            session_provider=lambda: _Session(info),
            selection_provider=lambda: {"dimension": "overworld", "chunks": [(1, 2), (1, 2), (-1, 0)]},
            region_selection_requester=region_selection_requester,
        ), source

    def _baseline(self, api: PluginHostAPI) -> str:
        return api.create_baseline("house_project")["baseline_id"]

    def test_session_and_selection_are_json_safe_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary))
            self.assertEqual(api.get_session_info()["dimension"], "minecraft:overworld")
            self.assertTrue(api.get_session_info()["safe_operation_mode"])
            self.assertEqual(api.get_selection(), {"dimension": "minecraft:overworld", "chunks": [[-1, 0], [1, 2]]})
            self.assertEqual(api.api_version, 1)
            self.assertTrue(api.capabilities()["export_world_copy"]["supported"])
            self.assertFalse(api.capabilities()["export_world_copy"]["air_addition_or_removal"])
            read_capability = api.capabilities()["read_region"]
            self.assertTrue(read_capability["supported"])
            self.assertEqual(read_capability["max_axis"], 256)
            self.assertEqual(read_capability["max_blocks"], 524288)
            preview_capability = api.capabilities()["read_region_preview"]
            self.assertTrue(preview_capability["supported"])
            self.assertIn("excluded_regions", preview_capability["omitted_modern_subchunk"])
            self.assertEqual(api.capabilities()["validate_patch"]["max_changes"], 8192)

    def test_region_read_and_patch_limits_are_independent(self) -> None:
        self.assertEqual(MAX_REGION_AXIS, 256)
        self.assertEqual(MAX_REGION_BLOCKS, 524288)
        self.assertEqual(MAX_PATCH_CHANGES, 8192)
        minimum, maximum = _parse_region({"min": [0, 0, 0], "max": [256, 16, 128]})
        self.assertEqual(tuple(b - a for a, b in zip(minimum, maximum)), (256, 16, 128))
        with self.assertRaisesRegex(PluginHostAPIError, "任一轴"):
            _parse_region({"min": [0, 0, 0], "max": [257, 1, 1]})
        with self.assertRaisesRegex(PluginHostAPIError, "总体积"):
            _parse_region({"min": [0, 0, 0], "max": [256, 17, 128]})
        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary))
            report = api.validate_patch(
                self._baseline(api),
                {"min": [0, 0, 0], "max": [1, 1, 1]},
                [{}] * (MAX_PATCH_CHANGES + 1),
            )
        self.assertFalse(report["valid"])
        self.assertEqual(report["errors"][0]["code"], "TOO_MANY_CHANGES")

    def test_region_selection_request_navigates_only_for_a_safe_session(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            opened: list[bool] = []
            api, _ = self._make_api(root, region_selection_requester=lambda: opened.append(True))

            result = api.request_region_selection()

            self.assertEqual(opened, [True])
            self.assertTrue(result["opened"])
            self.assertEqual(result["selection"], api.get_selection())

            unavailable, _ = self._make_api(root / "unavailable")
            with self.assertRaises(PluginHostAPIError) as unavailable_error:
                unavailable.request_region_selection()
            self.assertEqual(unavailable_error.exception.code, "SELECTION_UI_UNAVAILABLE")

            no_session = PluginHostAPI(root / "none", region_selection_requester=lambda: opened.append(False))
            with self.assertRaises(PluginHostAPIError) as no_session_error:
                no_session.request_region_selection()
            self.assertEqual(no_session_error.exception.code, "NO_SESSION")
            self.assertEqual(opened, [True])

            unsafe, _ = self._make_api(root / "unsafe", safe=False, region_selection_requester=lambda: opened.append(False))
            with self.assertRaises(PluginHostAPIError) as unsafe_error:
                unsafe.request_region_selection()
            self.assertEqual(unsafe_error.exception.code, "UNSAFE_SESSION")
            self.assertEqual(opened, [True])

    def test_loaded_map_metadata_marks_out_of_bounds_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api = PluginHostAPI(root / "data", selection_provider=lambda: {
                "dimension": "overworld",
                "chunks": [(1, 2), (4, 5)],
                "map_loaded": True,
                "loaded_map_bounds": (0, 0, 3, 3),
            })
            self.assertEqual(api.get_selection(), {
                "dimension": "minecraft:overworld",
                "chunks": [[1, 2], [4, 5]],
                "map_loaded": True,
                "loaded_map_bounds": [0, 0, 3, 3],
                "invalid_chunks": [[4, 5]],
                "selection_valid": False,
            })

    def test_baseline_never_opens_the_safe_source_database(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            api, source = self._make_api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb") as open_db:
                baseline = self._baseline(api)
            self.assertFalse(open_db.called)
            self.assertTrue((Path(temporary) / "data" / "build_projects" / "house_project" / "baselines" / baseline / "world" / "level.dat").exists())
            self.assertTrue((source / "level.dat").exists())

    def test_read_region_returns_every_cell_and_full_palette_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary))
            baseline = self._baseline(api)
            indices = [0] * 4096
            indices[0] = 1
            encoded = encode_subchunk(
                SubchunkData(9, 0, [BlockStorage(1, indices, [_palette("minecraft:air"), _palette("minecraft:stone", states={"stone_type": "stone"})])])
            )
            values = {make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0)): encoded}
            paths: list[Path] = []

            def open_fake(path, *, create_if_missing=False):
                paths.append(Path(path))
                return _FakeDB(values)

            with patch("core.plugin_region_reader.open_leveldb", side_effect=open_fake):
                result = api.read_region(baseline, {"min": [0, 0, 0], "max": [2, 1, 1]})
            self.assertEqual(result["dimension"], "minecraft:overworld")
            self.assertEqual(result["blocks"], [
                {"pos": [0, 0, 0], "state": {"name": "minecraft:stone", "states": {"stone_type": "stone"}, "version": 1}},
                {"pos": [1, 0, 0], "state": {"name": "minecraft:air", "states": {}, "version": 1}},
            ])
            self.assertEqual(len(paths), 1)
            self.assertNotIn("safe-copy", str(paths[0]))

    def test_validate_patch_checks_before_region_protection_and_sampled_after_states(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary))
            baseline = self._baseline(api)
            indices = [0] * 4096
            indices[0] = 1
            encoded = encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, [_palette("minecraft:air"), _palette("minecraft:stone")])]))
            values = {make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0)): encoded}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(values)):
                report = api.validate_patch(
                    baseline,
                    {"min": [0, 0, 0], "max": [2, 1, 1]},
                    [{"pos": [0, 0, 0], "before": {"name": "minecraft:stone", "states": {}, "version": 1}, "after": {"name": "minecraft:air", "states": {}, "version": 1}}],
                )
            self.assertTrue(report["valid"])
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(values)):
                protected = api.validate_patch(
                    baseline,
                    {"min": [0, 0, 0], "max": [2, 1, 1]},
                    [{"pos": [0, 0, 0], "before": {"name": "minecraft:stone", "states": {}, "version": 1}, "after": {"name": "minecraft:diamond_block", "states": {}, "version": 1}}],
                    {"min": [0, 0, 0], "max": [1, 1, 1]},
                )
            self.assertFalse(protected["valid"])
            self.assertEqual(protected["errors"][0]["code"], "PROTECTED_POSITION")

    def test_direct_session_and_missing_chunk_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary), safe=False)
            with self.assertRaisesRegex(PluginHostAPIError, "直接打开"):
                api.create_baseline("house_project")

        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary))
            baseline = self._baseline(api)
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB({})):
                with self.assertRaisesRegex(PluginHostAPIError, "未生成区块"):
                    api.read_region(baseline, {"min": [0, 0, 0], "max": [1, 1, 1]})

    def test_missing_subchunk_and_invalid_json_state_are_structured_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            api, _ = self._make_api(Path(temporary))
            baseline = self._baseline(api)
            values = {make_chunk_key(0, 0, None, b"v"): b"chunk-marker"}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(values)):
                with self.assertRaisesRegex(PluginHostAPIError, "缺失"):
                    api.read_region(baseline, {"min": [0, 0, 0], "max": [1, 1, 1]})

            encoded = encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:stone")])]))
            values = {make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0)): encoded}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(values)):
                report = api.validate_patch(
                    baseline,
                    {"min": [0, 0, 0], "max": [1, 1, 1]},
                    [{"pos": [0, 0, 0], "before": {"name": "minecraft:stone", "states": {1: "bad"}, "version": 1}, "after": {"name": "minecraft:stone", "states": {}, "version": 1}}],
                )
            self.assertFalse(report["valid"])
            self.assertEqual(report["errors"][0]["code"], "INVALID_STATE")

    def test_failed_post_copy_validation_leaves_no_published_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, _ = self._make_api(root)
            original = api._create_baseline_copy

            def corrupt_after_copy(*args, **kwargs):
                original(*args, **kwargs)
                (args[1] / "baseline.json").write_text("{}", encoding="utf-8")

            with patch.object(api, "_create_baseline_copy", side_effect=corrupt_after_copy):
                with self.assertRaises(PluginHostAPIError):
                    api.create_baseline("house_project")
            baselines = root / "data" / "build_projects" / "house_project" / "baselines"
            self.assertEqual(list(baselines.glob("b-*")), [])

    def test_session_lock_probe_does_not_open_leveldb_when_lock_is_absent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            db_path = Path(temporary) / "world" / "db"
            db_path.mkdir(parents=True)
            with patch("core.plugin_region_reader.open_leveldb") as open_db:
                locked, message = WorldSession._database_lock_status(db_path.parent)
            self.assertFalse(locked)
            self.assertEqual(message, "")
            self.assertFalse(open_db.called)


if __name__ == "__main__":
    unittest.main()
