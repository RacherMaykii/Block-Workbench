from __future__ import annotations

import struct
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_api import PluginHostAPI, PluginHostAPIError


def _palette(name: str) -> NamedTag:
    return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": IntTag(1)}))


class _FakeDB:
    def __init__(self, values):
        self.values = values

    def iterate(self):
        return iter(self.values.items())

    def close(self):
        pass


@dataclass
class _Info:
    original_path: Path
    world_path: Path
    dimension: str = "minecraft:overworld"
    opened_at: float = 1.0
    safe_operation_mode: bool = True


class _Session:
    def __init__(self, info):
        self.info = info


class PluginRegionPreviewTests(unittest.TestCase):
    def _fixture(self, root: Path):
        original, source = root / "original", root / "safe"
        for world in (original, source):
            (world / "db").mkdir(parents=True)
            (world / "db" / "CURRENT").write_bytes(b"current")
            (world / "level.dat").write_bytes(b"level")
        api = PluginHostAPI(root / "data", session_provider=lambda: _Session(_Info(original, source)))
        baseline_id = api.create_baseline("preview")["baseline_id"]
        palette = [_palette("minecraft:air"), _palette("minecraft:stone"), _palette("minecraft:dirt")]
        cy0 = [1] * 4096
        cy1 = [0] * 4096
        cy1[0] = 2
        records = {
            make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0)):
                encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, cy0, palette)])),
            make_chunk_key(0, 0, None, b"/" + struct.pack("b", 1)):
                encode_subchunk(SubchunkData(9, 1, [BlockStorage(1, cy1, palette)])),
            make_chunk_key(0, 0, None, b"+"): b"".join((95).to_bytes(2, "little") for _ in range(256)) + b"biomes",
            make_chunk_key(0, 0, None, b","): bytes([0x29]),
            make_chunk_key(0, 0, None, b"6"): (2).to_bytes(4, "little", signed=True),
        }
        return api, baseline_id, records

    def test_preview_fills_only_heightmap_proven_omitted_layer(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline_id, records = self._fixture(Path(temporary))
            region = {"min": [0, 16, 0], "max": [1, 33, 1]}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                result = api.read_region_preview(baseline_id, region)
            self.assertEqual(len(result["blocks"]), 17)
            self.assertEqual(result["blocks"][-1]["pos"], [0, 32, 0])
            self.assertEqual(result["blocks"][-1]["read_status"], "omitted_layer")
            self.assertEqual(result["blocks"][-1]["state"]["name"], "minecraft:air")
            self.assertEqual(result["excluded_regions"], [{
                "min": [0, 32, 0], "max": [1, 33, 1], "code": "OMITTED_SUBCHUNK",
                "reason": "列 X=0, Z=0 的 Data3D 高度 Y=30 与实测最高 Y=16 不符，无法核实覆盖物。",
            }])
            self.assertEqual(result["read_diagnostics"]["placeholder_blocks"], 1)
            self.assertFalse(result["read_diagnostics"]["complete"])

    def test_strict_read_and_unknown_chunk_still_reject(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline_id, records = self._fixture(Path(temporary))
            region = {"min": [0, 32, 0], "max": [1, 33, 1]}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                with self.assertRaisesRegex(PluginHostAPIError, "缺失"):
                    api.read_region(baseline_id, region)
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB({})):
                with self.assertRaisesRegex(PluginHostAPIError, "没有记录"):
                    api.read_region_preview(baseline_id, region)

    def test_omitted_target_rejects_but_existing_target_validates(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline_id, records = self._fixture(Path(temporary))
            region = {"min": [0, 0, 0], "max": [1, 33, 1]}
            stone = {"name": "minecraft:stone", "states": {}, "version": 1}
            dirt = {"name": "minecraft:dirt", "states": {}, "version": 1}
            air = {"name": "minecraft:air", "states": {}, "version": 1}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                valid = api.validate_patch(
                    baseline_id, region, [{"pos": [0, 0, 0], "before": stone, "after": dirt}]
                )
                omitted = api.validate_patch(
                    baseline_id, region, [{"pos": [0, 32, 0], "before": air, "after": stone}]
                )
            self.assertTrue(valid["valid"])
            self.assertFalse(omitted["valid"])
            self.assertEqual(omitted["errors"][0]["code"], "TARGET_SUBCHUNK_OMITTED")

    def test_preview_ignores_only_actually_all_air_extra_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline_id, records = self._fixture(Path(temporary))
            key = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
            primary = parse_subchunk(records[key], 0).storages[0]
            extra = BlockStorage(1, [0] * 4096, [_palette("minecraft:air"), _palette("minecraft:stone")])
            records[key] = encode_subchunk(SubchunkData(9, 0, [primary, extra]))
            region = {"min": [0, 0, 0], "max": [1, 17, 1]}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                preview = api.read_region_preview(baseline_id, region)
                with self.assertRaisesRegex(PluginHostAPIError, "严格读取"):
                    api.read_region(baseline_id, region)
            self.assertEqual(preview["blocks"][0]["state"]["name"], "minecraft:stone")
            self.assertEqual(preview["read_diagnostics"]["ignored_air_storage_layers"], 1)
            self.assertEqual(preview["read_diagnostics"]["subchunks_with_ignored_air_storage"], 1)
            self.assertEqual(preview["excluded_regions"], [])

            stone = {"name": "minecraft:stone", "states": {}, "version": 1}
            dirt = {"name": "minecraft:dirt", "states": {}, "version": 1}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)), patch(
                "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
            ):
                export = api.validate_export_patch(
                    baseline_id, region, [{"pos": [0, 0, 0], "before": stone, "after": dirt}]
                )
            self.assertTrue(export["eligible"], export["errors"])
            self.assertEqual(preview["write_preflight"]["preserved_extra_layers"], [[0, 0, 0]])

    def test_preview_rejects_non_air_extra_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline_id, records = self._fixture(Path(temporary))
            key = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
            primary = parse_subchunk(records[key], 0).storages[0]
            extra = BlockStorage(1, [0] * 4096, [_palette("minecraft:stone")])
            records[key] = encode_subchunk(SubchunkData(9, 0, [primary, extra]))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                with self.assertRaisesRegex(PluginHostAPIError, "实际非空气"):
                    api.read_region_preview(baseline_id, {"min": [0, 0, 0], "max": [1, 1, 1]})

    def test_missing_layer_below_heightmap_is_not_inferred(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline_id, records = self._fixture(Path(temporary))
            records.pop(make_chunk_key(0, 0, None, b"/" + struct.pack("b", 1)))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                with self.assertRaisesRegex(PluginHostAPIError, "没有满足"):
                    api.read_region_preview(baseline_id, {"min": [0, 16, 0], "max": [1, 17, 1]})


if __name__ == "__main__":
    unittest.main()
