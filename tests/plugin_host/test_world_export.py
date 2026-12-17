from __future__ import annotations

import struct
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_api import PluginHostAPI, PluginHostAPIError


def _palette(name: str) -> NamedTag:
    return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": IntTag(1)}))


class _FakeDB:
    def __init__(self, values: dict[bytes, bytes], mutate_unrelated: bool = False) -> None:
        self.values = values
        self.mutate_unrelated = mutate_unrelated

    def iterate(self):
        return iter(self.values.items())

    def put_batch(self, updates):
        self.values.update(updates)
        if self.mutate_unrelated:
            self.values[b"unrelated"] = b"corrupt"

    def close(self):
        pass


class _DatabaseRouter:
    def __init__(self, baseline: dict[bytes, bytes], *, mutate_stage: bool = False) -> None:
        self.baseline = baseline
        self.stage = dict(baseline)
        self.mutate_stage = mutate_stage
        self.paths: list[Path] = []

    def open(self, path, *, create_if_missing=False):
        self.paths.append(Path(path).resolve())
        is_stage = ".staging" in str(path)
        return _FakeDB(self.stage if is_stage else self.baseline, self.mutate_stage and is_stage)


@dataclass
class _Info:
    original_path: Path
    world_path: Path
    dimension: str = "minecraft:overworld"
    opened_at: float = 1.0
    safe_operation_mode: bool = True


class _Session:
    def __init__(self, info: _Info) -> None:
        self.info = info


class PluginWorldExportTests(unittest.TestCase):
    def _fixture(self, root: Path, *, version: int = 9, block_entity: bool = False):
        original, source = root / "original", root / "safe"
        for world in (original, source):
            (world / "db").mkdir(parents=True)
            (world / "db" / "CURRENT").write_bytes(b"current")
            (world / "level.dat").write_bytes(b"level")
        api = PluginHostAPI(root / "data", session_provider=lambda: _Session(_Info(original, source)))
        baseline_id = api.create_baseline("project")["baseline_id"]
        indices = [0] * 4096
        indices[256] = 1
        indices[512] = 2
        key = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
        records = {key: encode_subchunk(SubchunkData(version, 0, [BlockStorage(1, indices, [
            _palette("minecraft:stone"), _palette("minecraft:dirt"), _palette("minecraft:air"),
        ])]))}
        if block_entity:
            records[make_chunk_key(0, 0, None, b"1")] = b"block-entity"
        region = {"min": [0, 0, 0], "max": [3, 1, 1]}
        stone = {"name": "minecraft:stone", "states": {}, "version": 1}
        dirt = {"name": "minecraft:dirt", "states": {}, "version": 1}
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        return api, baseline_id, key, records, region, stone, dirt, air

    def _patches(self, router: _DatabaseRouter):
        return patch("core.plugin_region_reader.open_leveldb", side_effect=router.open), patch(
            "core.plugin_world_export.open_leveldb", side_effect=router.open
        )

    def test_eligible_existing_palette_patch_exports_new_verified_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, baseline_id, key, records, region, stone, dirt, _ = self._fixture(root)
            router = _DatabaseRouter(records)
            changes = [{"pos": [0, 0, 0], "before": stone, "after": dirt}]
            exports = root / "exports"
            exports.mkdir()
            first, second = self._patches(router)
            with first, second:
                eligible = api.validate_export_patch(baseline_id, region, changes)
                result = api.export_world_copy(baseline_id, exports / "house", region, changes)
            self.assertTrue(eligible["eligible"])
            self.assertTrue(result["ok"])
            self.assertTrue((exports / "house" / "level.dat").is_file())
            self.assertEqual(result["readback"]["changed_keys"], [key.hex()])
            self.assertEqual(parse_subchunk(router.baseline[key], 0).storages[0].indices[0], 0)
            self.assertEqual(parse_subchunk(router.stage[key], 0).storages[0].indices[0], 1)
            forbidden = {(root / "original" / "db").resolve(), (root / "safe" / "db").resolve()}
            self.assertTrue(router.paths)
            self.assertTrue(forbidden.isdisjoint(router.paths))

    def test_air_block_entity_and_old_subchunk_are_ineligible(self):
        for label, version, block_entity, use_air, expected in (
            ("air", 9, False, True, "CONNECTION_CONTEXT_OUTSIDE_REGION"),
            ("block_entity", 9, True, False, "BLOCK_ENTITY_CHUNK"),
            ("v8", 8, False, False, "UNSUPPORTED_SUBCHUNK_SHAPE"),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                api, baseline_id, _, records, region, stone, dirt, air = self._fixture(
                    root, version=version, block_entity=block_entity
                )
                router = _DatabaseRouter(records)
                first, second = self._patches(router)
                with first, second:
                    report = api.validate_export_patch(
                        baseline_id, region, [{"pos": [0, 0, 0], "before": stone, "after": air if use_air else dirt}]
                    )
                self.assertFalse(report["eligible"])
                self.assertEqual(report["errors"][0]["code"], expected)

    def test_after_state_must_exist_in_the_target_subchunk_palette(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, baseline_id, _, _, _, stone, dirt, _ = self._fixture(root)
            key0 = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
            key1 = make_chunk_key(1, 0, None, b"/" + struct.pack("b", 0))
            records = {
                key0: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:stone")])])),
                key1: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:dirt")])])),
            }
            router = _DatabaseRouter(records)
            first, second = self._patches(router)
            with first, second:
                report = api.validate_export_patch(
                    baseline_id, {"min": [0, 0, 0], "max": [17, 1, 1]},
                    [{"pos": [0, 0, 0], "before": stone, "after": dirt}],
                )
            self.assertFalse(report["eligible"])
            self.assertEqual(report["errors"][0]["code"], "AFTER_STATE_NOT_IN_TARGET_PALETTE")

    def test_g0_accepts_the_observed_zero_short_val_schema_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, baseline_id, key, records, region, stone, dirt, _ = self._fixture(root)
            subchunk = parse_subchunk(records[key], 0)
            legacy_stone = {"name": "minecraft:stone", "states": {}, "version": 18168865}
            subchunk.storages[0].palette[0] = NamedTag(CompoundTag({
                "name": StringTag("minecraft:stone"), "states": CompoundTag(),
                "version": IntTag(18168865), "val": ShortTag(0),
            }))
            records[key] = encode_subchunk(subchunk)
            router = _DatabaseRouter(records)
            first, second = self._patches(router)
            with first, second:
                report = api.validate_export_patch(
                    baseline_id, region, [{"pos": [0, 0, 0], "before": legacy_stone, "after": dirt}],
                )
            self.assertTrue(report["eligible"], report["errors"])

    def test_readback_failure_does_not_publish_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, baseline_id, _, records, region, stone, dirt, _ = self._fixture(root)
            router = _DatabaseRouter({**records, b"unrelated": b"safe"}, mutate_stage=True)
            exports = root / "exports"
            exports.mkdir()
            destination = exports / "rejected"
            first, second = self._patches(router)
            with first, second, self.assertRaisesRegex(PluginHostAPIError, "未声明记录"):
                api.export_world_copy(
                    baseline_id, destination, region, [{"pos": [0, 0, 0], "before": stone, "after": dirt}]
                )
            self.assertFalse(destination.exists())
            self.assertEqual(list(exports.glob(".*.staging")), [])

    def test_existing_and_host_data_destinations_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, baseline_id, _, records, region, stone, dirt, _ = self._fixture(root)
            changes = [{"pos": [0, 0, 0], "before": stone, "after": dirt}]
            existing = root / "existing"
            existing.mkdir()
            router = _DatabaseRouter(records)
            first, second = self._patches(router)
            with first, second:
                with self.assertRaisesRegex(PluginHostAPIError, "尚不存在"):
                    api.export_world_copy(baseline_id, existing, region, changes)
                with self.assertRaisesRegex(PluginHostAPIError, "插件数据"):
                    api.export_world_copy(baseline_id, api.data_root / "bad", region, changes)
                with self.assertRaisesRegex(PluginHostAPIError, "插件数据"):
                    api.export_world_copy(baseline_id, root / "safe" / "nested-export", region, changes)

    def test_export_requires_the_current_baseline_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            api, baseline_id, _, records, region, stone, dirt, _ = self._fixture(root)
            api._session_provider = lambda: _Session(_Info(root / "original", root / "safe", opened_at=2.0))
            router = _DatabaseRouter(records)
            exports = root / "exports"
            exports.mkdir()
            first, second = self._patches(router)
            with first, second, self.assertRaisesRegex(PluginHostAPIError, "不属于当前"):
                api.export_world_copy(
                    baseline_id, exports / "wrong-session", region,
                    [{"pos": [0, 0, 0], "before": stone, "after": dirt}],
                )
            self.assertFalse((exports / "wrong-session").exists())


if __name__ == "__main__":
    unittest.main()
