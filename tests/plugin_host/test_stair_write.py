from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_export_capabilities import export_capabilities
from core.plugin_stair_states import stair_shape
from core.plugin_world_export import _tag_bytes
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.connection_fixtures import add_known_air_neighbors, topology_box


STAIRS = (
    "minecraft:oak_stairs",
    "minecraft:quartz_stairs",
    "minecraft:smooth_quartz_stairs",
    "minecraft:stone_brick_stairs",
)
FIXTURE_BOX = topology_box(((0, 0, 0), (16, 16, 16)))


def _palette(name: str, states: dict[str, int] | None = None, version: int = 1) -> NamedTag:
    tags = CompoundTag({key: IntTag(value) for key, value in (states or {}).items()})
    return NamedTag(CompoundTag({"name": StringTag(name), "states": tags, "version": IntTag(version)}))


def _state(tag: NamedTag) -> dict[str, object]:
    root = tag.compound
    states = {key: value.py_int for key, value in root["states"].items()}
    return {"name": root["name"].py_str, "states": states, "version": root["version"].py_int}


def _key(state: dict[str, object]) -> str:
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def _change(name: str, direction: int, upside_down: int, pos: list[int] | None = None,
            states: dict | None = None, version: int = 1) -> dict:
    return {
        "pos": pos or [0, 0, 0],
        "before": {"name": "minecraft:air", "states": {}, "version": 1},
        "after": {
            "name": name,
            "states": states if states is not None else {
                "upside_down_bit": upside_down,
                "weirdo_direction": direction,
            },
            "version": version,
        },
    }


class StairWriteTests(unittest.TestCase):
    def _records(self):
        target = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
        source = make_chunk_key(1, 0, None, b"/" + struct.pack("b", 0))
        samples = [
            _palette(name, {"upside_down_bit": half, "weirdo_direction": direction})
            for name in STAIRS for half in (0, 1) for direction in range(4)
        ]
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:air")])])),
            source: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [index % len(samples) for index in range(4096)], samples)])),
            make_chunk_key(0, 0, None, b"+"): b"\0" * 512 + b"biomes-unchanged",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, _palette("minecraft:air"), [(0, 0, 0)])
        return records, target, samples

    def _assess(self, records, changes):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            return assess_addition_patch(Path(temporary.name), "minecraft:overworld", changes, _state, _key, FIXTURE_BOX)

    def test_four_sampled_families_and_shape_contract(self):
        directions = {0: "east", 1: "west", 2: "south", 3: "north"}
        records, _target, _samples = self._records()
        for name in STAIRS:
            for half in (0, 1):
                for direction, facing in directions.items():
                    with self.subTest(name=name, half=half, direction=direction):
                        change = _change(name, direction, half)
                        report = self._assess(records, [change])
                        self.assertTrue(report["eligible"], report["errors"])
                        self.assertEqual(report["policy"]["id"], "g5-region-derived-shape-edit/v1")
                        self.assertEqual(stair_shape(change["after"]), {
                            "kind": "stairs", "half": "top" if half else "bottom", "facing": facing,
                        })

    def test_eight_orientations_write_exact_sampled_nbt_and_height(self):
        records, target, samples = self._records()
        quartz_samples = samples[8:16]
        changes = [
            _change("minecraft:quartz_stairs", direction, half, [half * 4 + direction, 0, 0])
            for half in (0, 1) for direction in range(4)
        ]
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ):
            result = apply_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, FIXTURE_BOX)
        storage = parse_subchunk(records[target], 0).storages[0]
        for index, sample in enumerate(quartz_samples):
            local_index = index * 256
            self.assertEqual(_tag_bytes(storage.palette[storage.indices[local_index]]), _tag_bytes(sample))
        heights = records[make_chunk_key(0, 0, None, b"+")]
        self.assertEqual([int.from_bytes(heights[i:i + 2], "little") for i in range(0, 16, 2)], [65] * 8)
        self.assertEqual(heights[512:], b"biomes-unchanged")
        self.assertTrue(result["independent_reopen_readback"])

    def test_invalid_unknown_unsampled_and_multilayer_states_are_rejected(self):
        invalid = (
            {},
            {"weirdo_direction": 0},
            {"upside_down_bit": 0, "weirdo_direction": 4},
            {"upside_down_bit": 2, "weirdo_direction": 0},
            {"upside_down_bit": False, "weirdo_direction": 0},
            {"upside_down_bit": 0, "weirdo_direction": 0.0},
            {"upside_down_bit": 0, "weirdo_direction": 0, "minecraft:corner": "none"},
            {"upside_down_bit": 0, "weirdo_direction": 0, "waterlogged_bit": 0},
        )
        for states in invalid:
            with self.subTest(states=states):
                records, _target, _samples = self._records()
                report = self._assess(records, [_change("minecraft:quartz_stairs", 0, 0, states=states)])
                self.assertFalse(report["eligible"])
                self.assertIn(
                    report["errors"][0]["code"],
                    {"INVALID_STATE", "UNPROVEN_STAIR_STATE", "UNPROVEN_STAIR_DIRECTION", "UNPROVEN_STAIR_HALF"},
                )
        records, target, _samples = self._records()
        report = self._assess(records, [_change("minecraft:jungle_stairs", 0, 0)])
        self.assertEqual(report["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        report = self._assess(records, [_change("minecraft:not_a_real_stairs", 0, 0)])
        self.assertEqual(report["errors"][0]["code"], "UNPROVEN_BLOCK_TRANSITION")
        report = self._assess(records, [_change("minecraft:quartz_stairs", 0, 0, version=2)])
        self.assertEqual(report["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        primary = parse_subchunk(records[target], 0).storages[0]
        records[target] = encode_subchunk(SubchunkData(9, 0, [primary, BlockStorage(1, [0] * 4096, [_palette("minecraft:water")])]))
        report = self._assess(records, [_change("minecraft:quartz_stairs", 0, 0)])
        self.assertEqual(report["errors"][0]["code"], "UNSUPPORTED_SUBCHUNK_SHAPE")

    def test_capabilities_publish_g4_without_relaxing_confirmation(self):
        capabilities = export_capabilities()
        self.assertIn("g4-sampled-straight-stair-addition/v1", capabilities["export_world_copy"]["policies"])
        self.assertTrue(capabilities["export_world_copy"]["requires_gui_confirmation"])
        self.assertTrue(capabilities["write_patch_to_original"]["requires_gui_confirmation"])
        self.assertTrue(capabilities["export_world_copy"]["air_removal"]["supported"])
        self.assertEqual(
            capabilities["export_world_copy"]["air_removal"]["policy"],
            "supported full cube to exact sampled minecraft:air only",
        )


if __name__ == "__main__":
    unittest.main()
