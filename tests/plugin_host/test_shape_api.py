from __future__ import annotations

import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_api import PluginHostAPI
from core.plugin_shape_transforms import SUPPORTED_SHAPE_BLOCKS
from tests.plugin_host.test_world_api import _FakeDB
from tests.plugin_host.connection_fixtures import add_known_air_neighbors


HALF = "minecraft:vertical_half"
AIR = {"name": "minecraft:air", "states": {}, "version": 1}
BOTTOM = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "bottom"}, "version": 1}
TOP = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "top"}, "version": 1}


def _tag(state):
    states = CompoundTag({key: StringTag(value) for key, value in state["states"].items()})
    return NamedTag(CompoundTag({"name": StringTag(state["name"]), "states": states, "version": IntTag(state["version"])}))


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


class ShapeApiTests(unittest.TestCase):
    def _api(self, root):
        original, working = root / "original", root / "working"
        for world in (original, working):
            (world / "db").mkdir(parents=True)
            (world / "db" / "CURRENT").write_bytes(b"current")
            (world / "level.dat").write_bytes(b"level")
        api = PluginHostAPI(root / "data", session_provider=lambda: _Session(_Info(original, working)))
        return api, api.create_baseline("shape_project")["baseline_id"]

    @staticmethod
    def _records():
        indices = [0] * 4096
        indices[0] = 1
        heights = bytearray(512)
        heights[0:2] = (65).to_bytes(2, "little")
        records = {
            make_chunk_key(0, 0, None, b"/\0"): encode_subchunk(
                SubchunkData(9, 0, [BlockStorage(1, indices, [_tag(AIR), _tag(BOTTOM)])])
            ),
            make_chunk_key(0, 0, None, b"+"): bytes(heights) + b"biomes",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, _tag(AIR), [(0, 0, 0)])
        return records

    def test_preview_publishes_region_derived_complete_states(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline = self._api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(self._records())):
                result = api.read_region_preview(baseline, {"min": [0, 0, 0], "max": [2, 1, 1]})
        self.assertEqual(result["derived_states"], [BOTTOM, TOP])
        self.assertEqual(result["blocks"][0]["state"], BOTTOM)

    def test_validate_accepts_derived_after_but_keeps_before_and_region_strict(self):
        region = {"min": [-1, 0, -1], "max": [2, 1, 2]}
        change = {"pos": [0, 0, 0], "before": BOTTOM, "after": TOP}
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline = self._api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(self._records())):
                self.assertTrue(api.validate_patch(baseline, region, [change])["valid"])
            wrong = {**change, "before": TOP}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(self._records())):
                report = api.validate_patch(baseline, region, [wrong])
            self.assertEqual(report["errors"][0]["code"], "BEFORE_MISMATCH")
            outside = {**change, "pos": [2, 0, 0]}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(self._records())):
                report = api.validate_patch(baseline, region, [outside])
            self.assertEqual(report["errors"][0]["code"], "OUTSIDE_REGION")
            wrong_version = {**change, "after": {**TOP, "version": 2}}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(self._records())):
                report = api.validate_patch(baseline, region, [wrong_version])
            self.assertEqual(report["errors"][0]["code"], "UNSAMPLED_AFTER_STATE")

    def test_sample_outside_supplied_region_does_not_authorize_derivation(self):
        region = {"min": [1, 0, 0], "max": [2, 1, 1]}
        change = {"pos": [1, 0, 0], "before": AIR, "after": TOP}
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline = self._api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(self._records())):
                report = api.validate_patch(baseline, region, [change])
        self.assertEqual(report["errors"][0]["code"], "UNSAMPLED_AFTER_STATE")

    def test_validate_export_routes_region_derived_shape_policy(self):
        region = {"min": [0, 0, 0], "max": [2, 1, 1]}
        change = {"pos": [0, 0, 0], "before": BOTTOM, "after": TOP}
        records = self._records()
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline = self._api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)), patch(
                "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
            ):
                report = api.validate_export_patch(baseline, region, [change])
        self.assertTrue(report["eligible"], report["errors"])
        self.assertEqual(report["policy"]["id"], "g5-region-derived-shape-edit/v1")

    def test_capability_exposes_concrete_shape_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, _baseline = self._api(Path(temporary))
            contract = api.capabilities()["derived_states"]
        self.assertEqual(contract["blocks"], sorted(SUPPORTED_SHAPE_BLOCKS))
        self.assertTrue(contract["region_sample_required"])
        self.assertTrue(contract["raw_nbt_checked_at_export"])


if __name__ == "__main__":
    unittest.main()
