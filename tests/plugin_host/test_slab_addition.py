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
from core.plugin_world_export import _tag_bytes
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.connection_fixtures import add_known_air_neighbors, topology_box


HALF = "minecraft:vertical_half"
FIXTURE_BOX = topology_box(((0, 0, 0), (16, 16, 16)))


def _palette(name: str, states: dict[str, str] | None = None, version: int = 1) -> NamedTag:
    state_tags = CompoundTag({key: StringTag(value) for key, value in (states or {}).items()})
    return NamedTag(CompoundTag({"name": StringTag(name), "states": state_tags, "version": IntTag(version)}))


def _state(tag: NamedTag) -> dict[str, object]:
    root = tag.compound
    states = {key: value.py_str for key, value in root["states"].items()}
    return {"name": root["name"].py_str, "states": states, "version": root["version"].py_int}


def _key(state: dict[str, object]) -> str:
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def _change(name: str, half: str, pos: list[int] | None = None, states: dict | None = None) -> dict:
    return {
        "pos": pos or [0, 0, 0],
        "before": {"name": "minecraft:air", "states": {}, "version": 1},
        "after": {"name": name, "states": states if states is not None else {HALF: half}, "version": 1},
    }


class SlabAdditionTests(unittest.TestCase):
    def _records(self) -> tuple[dict[bytes, bytes], bytes, list[NamedTag]]:
        target = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
        source = make_chunk_key(1, 0, None, b"/" + struct.pack("b", 0))
        samples = [
            _palette("minecraft:smooth_stone_slab", {HALF: "top"}),
            _palette("minecraft:smooth_stone_slab", {HALF: "bottom"}),
            _palette("minecraft:brick_slab", {HALF: "bottom"}),
            _palette("minecraft:spruce_slab", {HALF: "top"}),
        ]
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:air")])])),
            source: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [index % 4 for index in range(4096)], samples)])),
            make_chunk_key(0, 0, None, b"+"): b"\0" * 512 + b"biomes-unchanged",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, _palette("minecraft:air"), [(0, 0, 0)])
        return records, target, samples

    def _assess(self, records: dict[bytes, bytes], changes: list[dict]) -> dict:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            return assess_addition_patch(Path(temporary.name), "minecraft:overworld", changes, _state, _key, FIXTURE_BOX)

    def test_three_sampled_modern_slab_families_are_eligible(self) -> None:
        for name, half in (
            ("minecraft:smooth_stone_slab", "top"),
            ("minecraft:brick_slab", "bottom"),
            ("minecraft:spruce_slab", "top"),
        ):
            with self.subTest(name=name, half=half):
                records, _target, _samples = self._records()
                report = self._assess(records, [_change(name, half)])
                self.assertTrue(report["eligible"], report["errors"])
                self.assertEqual(report["policy"]["id"], "g5-region-derived-shape-edit/v1")
                self.assertTrue(report["policy"]["half_slab_states"]["requires_region_template_nbt"])

    def test_top_and_bottom_write_exact_sampled_tags_and_height(self) -> None:
        records, target, samples = self._records()
        changes = [
            _change("minecraft:smooth_stone_slab", "top", [0, 0, 0]),
            _change("minecraft:smooth_stone_slab", "bottom", [1, 0, 0]),
        ]
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ):
            result = apply_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, FIXTURE_BOX)
        storage = parse_subchunk(records[target], 0).storages[0]
        self.assertEqual(_tag_bytes(storage.palette[storage.indices[0]]), _tag_bytes(samples[0]))
        self.assertEqual(_tag_bytes(storage.palette[storage.indices[256]]), _tag_bytes(samples[1]))
        heights = records[make_chunk_key(0, 0, None, b"+")]
        self.assertEqual(int.from_bytes(heights[0:2], "little"), 65)
        self.assertEqual(int.from_bytes(heights[2:4], "little"), 65)
        self.assertEqual(heights[512:], b"biomes-unchanged")
        self.assertTrue(result["independent_reopen_readback"])

    def test_invalid_or_unknown_slab_states_are_rejected_before_sampling(self) -> None:
        invalid = (
            _change("minecraft:smooth_stone_slab", "top", states={}),
            _change("minecraft:smooth_stone_slab", "top", states={"vertical_half": "top"}),
            _change("minecraft:smooth_stone_slab", "top", states={HALF: "middle"}),
            _change("minecraft:smooth_stone_slab", "top", states={HALF: "top", "waterlogged_bit": 0}),
            _change("minecraft:smooth_stone_slab", "top", states={"top_slot_bit": 1}),
        )
        for change in invalid:
            with self.subTest(states=change["after"]["states"]):
                records, _target, _samples = self._records()
                report = self._assess(records, [change])
                self.assertFalse(report["eligible"])
                self.assertIn(report["errors"][0]["code"], {"UNPROVEN_SLAB_STATE", "UNPROVEN_SLAB_HALF"})
        records, _target, _samples = self._records()
        report = self._assess(records, [_change("minecraft:jungle_slab", "bottom")])
        self.assertEqual(report["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        report = self._assess(records, [_change("minecraft:not_a_real_slab", "bottom")])
        self.assertEqual(report["errors"][0]["code"], "UNPROVEN_BLOCK_TRANSITION")

    def test_valid_but_unsampled_half_and_multilayer_target_are_rejected(self) -> None:
        records, target, _samples = self._records()
        unsampled = _change("minecraft:brick_slab", "top")
        unsampled["after"]["version"] = 2
        self.assertEqual(self._assess(records, [unsampled])["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        records, target, _samples = self._records()
        primary = parse_subchunk(records[target], 0).storages[0]
        records[target] = encode_subchunk(SubchunkData(9, 0, [primary, BlockStorage(1, [0] * 4096, [_palette("minecraft:water")])]))
        report = self._assess(records, [_change("minecraft:smooth_stone_slab", "bottom")])
        self.assertEqual(report["errors"][0]["code"], "UNSUPPORTED_SUBCHUNK_SHAPE")

    def test_sampled_slab_can_create_only_height_proven_omitted_layer(self) -> None:
        existing = make_chunk_key(0, 0, None, b"/\0")
        created = make_chunk_key(0, 0, None, b"/\1")
        air, stone = _palette("minecraft:air"), _palette("minecraft:stone")
        sample = _palette("minecraft:smooth_stone_slab", {HALF: "bottom"})
        records = {
            existing: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [1] * 4096, [air, stone])])),
            make_chunk_key(1, 0, None, b"/\0"): encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [sample])])),
            make_chunk_key(0, 0, None, b"+"): (80).to_bytes(2, "little") * 256 + b"biomes",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, air, [(0, 16, 0)])
        change = _change("minecraft:smooth_stone_slab", "bottom", [0, 16, 0])
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ):
            region_box = ((-1, 0, -1), (17, 32, 17))
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [change], _state, _key, region_box)
            result = apply_addition_patch(Path(temporary), "minecraft:overworld", [change], _state, _key, region_box)
        self.assertTrue(report["eligible"], report["errors"])
        self.assertEqual(report["policy"]["id"], "g5-region-derived-shape-edit/v1")
        self.assertEqual(result["created_subchunk_keys"], [created.hex()])
        storage = parse_subchunk(records[created], 1).storages[0]
        self.assertEqual(_state(storage.palette[storage.indices[0]]), _state(sample))
        self.assertEqual(_state(storage.palette[storage.indices[1]])["name"], "minecraft:air")


if __name__ == "__main__":
    unittest.main()
