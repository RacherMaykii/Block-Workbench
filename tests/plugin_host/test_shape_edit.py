from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, NamedTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_export_capabilities import export_capabilities
from core.plugin_fixture_states import FIXTURES
from core.plugin_shape_transforms import SUPPORTED_SHAPE_BLOCKS, build_shape_tag_catalog
from core.plugin_slab_states import SLAB_BLOCKS
from core.plugin_stair_states import STAIR_BLOCKS
from core.plugin_trapdoor_states import TRAPDOOR_BLOCKS
from core.plugin_connection_states import CONNECTION_BLOCKS
from core.plugin_pane_states import PANE_BLOCKS
from core.plugin_gate_states import GATE_BLOCKS
from core.plugin_world_export import PluginWorldExportError, _tag_bytes
from tests.plugin_host.test_addition_export import _CorruptingDB, _FakeDB
from tests.plugin_host.connection_fixtures import add_known_air_neighbors, topology_box


HALF = "minecraft:vertical_half"
BOX = topology_box(((0, 0, 0), (16, 16, 16)))


def _tag(name: str, states: dict | None = None, *, byte_keys=(), version=1, val=None, extra=None) -> NamedTag:
    state_tags = CompoundTag()
    for key, value in (states or {}).items():
        if isinstance(value, str):
            state_tags[key] = StringTag(value)
        else:
            state_tags[key] = ByteTag(value) if key in byte_keys else IntTag(value)
    root = CompoundTag({"name": StringTag(name), "states": state_tags, "version": IntTag(version)})
    if val is not None:
        root["val"] = ShortTag(val)
    if extra is not None:
        root["unknown_root"] = IntTag(extra)
    return NamedTag(root)


def _state(tag: NamedTag) -> dict:
    root = tag.compound
    values = {}
    for key, value in root["states"].items():
        values[key] = value.py_str if isinstance(value, StringTag) else value.py_int
    return {"name": root["name"].py_str, "states": values, "version": root["version"].py_int}


def _key(state: dict) -> str:
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def _change(position, before, after):
    return {"pos": list(position), "before": before, "after": after}


def _heights(indices, palette):
    tops = [-65] * 256
    for index, palette_index in enumerate(indices):
        if _state(palette[palette_index])["name"] != "minecraft:air":
            x, z, y = index // 256, index // 16 % 16, index % 16
            tops[z * 16 + x] = max(tops[z * 16 + x], y)
    return b"".join((top + 65).to_bytes(2, "little") for top in tops) + b"biomes"


class ShapeEditTests(unittest.TestCase):
    def records(self):
        air = _tag("minecraft:air")
        slab = _tag("minecraft:smooth_stone_slab", {HALF: "bottom"})
        stair = _tag(
            "minecraft:oak_stairs",
            {"upside_down_bit": 0, "weirdo_direction": 0},
            byte_keys={"weirdo_direction"},
        )
        stone = _tag("minecraft:stone")
        palette = [air, slab, stair, stone]
        indices = [0] * 4096
        indices[0] = 1
        indices[256] = 2
        indices[512] = 3
        target = make_chunk_key(0, 0, None, b"/\0")
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, palette)])),
            make_chunk_key(0, 0, None, b"+"): _heights(indices, palette),
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, air, [(0, 0, 0)])
        return records, target

    def assess(self, records, changes, box=BOX):
        add_known_air_neighbors(records, _tag("minecraft:air"), [tuple(change["pos"]) for change in changes])
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            return assess_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, box)

    def test_original_shape_families_remain_in_expanded_catalog(self):
        original_slabs = {
            "minecraft:smooth_stone_slab", "minecraft:brick_slab", "minecraft:spruce_slab",
            "minecraft:oak_slab", "minecraft:birch_slab", "minecraft:cobblestone_slab",
            "minecraft:stone_brick_slab", "minecraft:sandstone_slab", "minecraft:quartz_slab",
            "minecraft:dark_oak_slab",
        }
        original_stairs = {
            "minecraft:oak_stairs", "minecraft:quartz_stairs", "minecraft:smooth_quartz_stairs",
            "minecraft:stone_brick_stairs", "minecraft:spruce_stairs", "minecraft:birch_stairs",
            "minecraft:cobblestone_stairs", "minecraft:brick_stairs", "minecraft:sandstone_stairs",
            "minecraft:dark_oak_stairs",
        }
        self.assertLess(original_slabs, SLAB_BLOCKS)
        self.assertLess(original_stairs, STAIR_BLOCKS)
        self.assertEqual(SUPPORTED_SHAPE_BLOCKS, SLAB_BLOCKS | STAIR_BLOCKS | TRAPDOOR_BLOCKS | CONNECTION_BLOCKS | PANE_BLOCKS | GATE_BLOCKS | FIXTURES)
        self.assertIn("minecraft:dark_oak_slab", SLAB_BLOCKS)
        self.assertIn("minecraft:smooth_quartz_stairs", STAIR_BLOCKS)

    def test_one_sample_derives_other_half_and_all_stair_variants_with_tag_types(self):
        records, target = self.records()
        catalog = build_shape_tag_catalog(records, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
        oak = [state for state in catalog.derived_states if state["name"] == "minecraft:oak_stairs"]
        slabs = [state for state in catalog.derived_states if state["name"] == "minecraft:smooth_stone_slab"]
        self.assertEqual(len(oak), 8)
        self.assertEqual(len(slabs), 2)
        slab_before = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "bottom"}, "version": 1}
        slab_after = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "top"}, "version": 1}
        stair_before = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": 0, "weirdo_direction": 0}, "version": 1}
        stair_after = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": 1, "weirdo_direction": 3}, "version": 1}
        changes = [_change((0, 0, 0), slab_before, slab_after), _change((1, 0, 0), stair_before, stair_after)]
        report = self.assess(records, changes)
        self.assertTrue(report["eligible"], report["errors"])
        self.assertEqual(report["policy"]["id"], "g5-region-derived-shape-edit/v1")
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            apply_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, BOX)
        storage = parse_subchunk(records[target], 0).storages[0]
        stair_tag = storage.palette[storage.indices[256]].compound["states"]
        self.assertIsInstance(stair_tag["weirdo_direction"], ByteTag)
        self.assertIsInstance(stair_tag["upside_down_bit"], IntTag)
        self.assertEqual(_state(storage.palette[storage.indices[0]]), slab_after)
        self.assertEqual(_state(storage.palette[storage.indices[256]]), stair_after)

    def test_delete_replace_cross_shape_and_mixed_cube_addition(self):
        records, target = self.records()
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        slab = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "bottom"}, "version": 1}
        stair = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": 0, "weirdo_direction": 2}, "version": 1}
        stone = {"name": "minecraft:stone", "states": {}, "version": 1}
        changes = [
            _change((0, 0, 0), slab, stair),
            _change((1, 0, 0), {**stair, "states": {"upside_down_bit": 0, "weirdo_direction": 0}}, air),
            _change((3, 0, 0), air, stone),
        ]
        self.assertTrue(self.assess(records, changes)["eligible"])
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            apply_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, BOX)
        storage = parse_subchunk(records[target], 0).storages[0]
        self.assertEqual(_state(storage.palette[storage.indices[0]]), stair)
        self.assertEqual(_state(storage.palette[storage.indices[256]]), air)
        self.assertEqual(_state(storage.palette[storage.indices[768]]), stone)

    def test_deleting_only_shape_retains_all_air_subchunk_record(self):
        records, target = self.records()
        subchunk = parse_subchunk(records[target], 0)
        subchunk.storages[0].indices = [0] * 4096
        subchunk.storages[0].indices[0] = 1
        records[target] = encode_subchunk(subchunk)
        records[make_chunk_key(0, 0, None, b"+")] = _heights(
            subchunk.storages[0].indices, subchunk.storages[0].palette,
        )
        slab = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "bottom"}, "version": 1}
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            result = apply_addition_patch(
                Path(temporary), "minecraft:overworld", [_change((0, 0, 0), slab, air)], _state, _key, BOX,
            )
        self.assertIn(target, records)
        storage = parse_subchunk(records[target], 0).storages[0]
        self.assertTrue(all(_state(storage.palette[index])["name"] == "minecraft:air" for index in storage.indices))
        self.assertNotIn(target.hex(), result["created_subchunk_keys"])

    def test_region_binding_version_ambiguity_and_unknown_states_fail_closed(self):
        records, _target = self.records()
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        top = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "top"}, "version": 1}
        outside = ((4, 0, 0), (16, 16, 16))
        report = self.assess(records, [_change((3, 0, 0), air, top)], outside)
        self.assertEqual(report["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        version_two = {**top, "version": 2}
        self.assertEqual(self.assess(records, [_change((3, 0, 0), air, version_two)])["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        corner = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": 0, "weirdo_direction": 0, "minecraft:corner": "none"}, "version": 1}
        self.assertEqual(self.assess(records, [_change((3, 0, 0), air, corner)])["errors"][0]["code"], "UNPROVEN_STAIR_STATE")
        boolean = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": False, "weirdo_direction": 0}, "version": 1}
        self.assertEqual(self.assess(records, [_change((3, 0, 0), air, boolean)])["errors"][0]["code"], "INVALID_STATE")

        ambiguous = _tag("minecraft:oak_stairs", {"upside_down_bit": 0, "weirdo_direction": 0})
        subchunk = parse_subchunk(records[make_chunk_key(0, 0, None, b"/\0")], 0)
        subchunk.storages[0].palette.append(ambiguous)
        subchunk.storages[0].indices[1024] = len(subchunk.storages[0].palette) - 1
        records[make_chunk_key(0, 0, None, b"/\0")] = encode_subchunk(subchunk)
        desired = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": 1, "weirdo_direction": 3}, "version": 1}
        self.assertEqual(self.assess(records, [_change((3, 0, 0), air, desired)])["errors"][0]["code"], "AMBIGUOUS_DERIVED_AFTER_NBT")

    def test_stair_aux_is_validated_and_synchronized_without_unknown_root_tags(self):
        air = _tag("minecraft:air")
        direction_zero = _tag(
            "minecraft:oak_stairs", {"upside_down_bit": 0, "weirdo_direction": 0}, val=0,
        )
        direction_one = _tag(
            "minecraft:oak_stairs", {"upside_down_bit": 0, "weirdo_direction": 1}, val=1,
        )
        indices = [0] * 4096
        indices[0], indices[1] = 1, 2
        key = make_chunk_key(0, 0, None, b"/\0")
        records = {key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, [air, direction_zero, direction_one])]))}
        catalog = build_shape_tag_catalog(records, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
        desired = {"name": "minecraft:oak_stairs", "states": {"upside_down_bit": 1, "weirdo_direction": 3}, "version": 1}
        derived = catalog.derived[_key(desired)]
        self.assertIsInstance(derived.compound["val"], ShortTag)
        self.assertEqual(derived.compound["val"].py_int, 7)
        for upside_down in (0, 1):
            for direction in range(4):
                state = {"name": "minecraft:oak_stairs", "states": {
                    "upside_down_bit": upside_down, "weirdo_direction": direction,
                }, "version": 1}
                tag = catalog.derived[_key(state)].compound["val"]
                self.assertIsInstance(tag, ShortTag)
                self.assertEqual(tag.py_int, direction + 4 * upside_down)

        for invalid in (
            _tag("minecraft:oak_stairs", {"upside_down_bit": 0, "weirdo_direction": 0}, val=3),
            _tag("minecraft:oak_stairs", {"upside_down_bit": 0, "weirdo_direction": 0}, extra=1),
        ):
            bad = {key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [invalid])]))}
            rejected = build_shape_tag_catalog(bad, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
            self.assertFalse(any(state["name"] == "minecraft:oak_stairs" for state in rejected.derived_states))

    def test_slab_aux_uses_verified_modern_zero_bottom_one_top_mapping(self):
        air = _tag("minecraft:air")
        bottom = _tag("minecraft:smooth_stone_slab", {HALF: "bottom"}, val=0)
        indices = [0] * 4096
        indices[0] = 1
        key = make_chunk_key(0, 0, None, b"/\0")
        records = {key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, [air, bottom])]))}
        catalog = build_shape_tag_catalog(records, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
        top = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "top"}, "version": 1}
        derived = catalog.derived[_key(top)]
        self.assertIsInstance(derived.compound["val"], ShortTag)
        self.assertEqual(derived.compound["val"].py_int, 1)
        bottom_derived = catalog.derived[_key({
            "name": "minecraft:smooth_stone_slab", "states": {HALF: "bottom"}, "version": 1,
        })]
        self.assertEqual(bottom_derived.compound["val"].py_int, 0)

        inconsistent = _tag("minecraft:smooth_stone_slab", {HALF: "bottom"}, val=8)
        bad = {key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [inconsistent])]))}
        rejected = build_shape_tag_catalog(bad, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
        self.assertFalse(any(state["name"] == "minecraft:smooth_stone_slab" for state in rejected.derived_states))

    def test_old_wrong_coordinate_or_wet_source_never_authorizes_derivation(self):
        air_tag = _tag("minecraft:air")
        slab_tag = _tag("minecraft:smooth_stone_slab", {HALF: "bottom"})
        target = make_chunk_key(0, 0, None, b"/\0")
        source = make_chunk_key(1, 0, None, b"/\0")
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        top = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "top"}, "version": 1}
        source_shapes = (
            SubchunkData(8, 0, [BlockStorage(1, [0] * 4096, [slab_tag])]),
            SubchunkData(9, 1, [BlockStorage(1, [0] * 4096, [slab_tag])]),
            SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [slab_tag]), BlockStorage(1, [0] * 4096, [_tag("minecraft:water")])]),
        )
        for subchunk in source_shapes:
            with self.subTest(version=subchunk.version, cy=subchunk.cy, layers=len(subchunk.storages)):
                records = {
                    target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [air_tag])])),
                    source: encode_subchunk(subchunk),
                    make_chunk_key(0, 0, None, b"+"): b"\0" * 512 + b"biomes",
                    make_chunk_key(0, 0, None, b","): b")",
                    make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
                }
                report = self.assess(records, [_change((0, 0, 0), air, top)], ((0, 0, 0), (32, 1, 1)))
                self.assertEqual(report["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")

    def test_shape_cube_g0_mix_limits_structure_and_corruption_are_rejected(self):
        records, target = self.records()
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        slab = {"name": "minecraft:smooth_stone_slab", "states": {HALF: "bottom"}, "version": 1}
        stone = {"name": "minecraft:stone", "states": {}, "version": 1}
        self.assertTrue(self.assess(records, [_change((0, 0, 0), slab, stone)])["eligible"])
        mixed = [_change((0, 0, 0), slab, air), _change((2, 0, 0), stone, {"name": "minecraft:dirt", "states": {}, "version": 1})]
        self.assertEqual(self.assess(records, mixed)["errors"][0]["code"], "CUBE_TEMPLATE_UNAVAILABLE")
        too_many = [_change((i, 0, 0), air, slab) for i in range(8193)]
        self.assertEqual(self.assess(records, too_many)["errors"][0]["code"], "TOO_MANY_CHANGES")
        records[make_chunk_key(0, 0, None, b"1")] = b"entity"
        self.assertEqual(self.assess(records, [_change((0, 0, 0), slab, air)])["errors"][0]["code"], "BLOCK_ENTITY_CHUNK")
        del records[make_chunk_key(0, 0, None, b"1")]
        primary = parse_subchunk(records[target], 0).storages[0]
        records[target] = encode_subchunk(SubchunkData(9, 0, [primary, BlockStorage(1, [0] * 4096, [_tag("minecraft:water")])]))
        self.assertEqual(self.assess(records, [_change((0, 0, 0), slab, air)])["errors"][0]["code"], "UNSUPPORTED_SUBCHUNK_SHAPE")

        records, _target = self.records()
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_CorruptingDB(records, b"unexpected"),
        ):
            with self.assertRaises(PluginWorldExportError):
                apply_addition_patch(Path(temporary), "minecraft:overworld", [_change((0, 0, 0), slab, air)], _state, _key, BOX)

    def test_capabilities_publish_derived_contract_and_g5(self):
        capabilities = export_capabilities()
        self.assertEqual(capabilities["derived_states"]["blocks"], sorted(SUPPORTED_SHAPE_BLOCKS))
        self.assertTrue(capabilities["derived_states"]["raw_nbt_checked_at_export"])
        self.assertIn("g5-region-derived-shape-edit/v1", capabilities["export_world_copy"]["policies"])
        self.assertIn("sampled air", capabilities["export_world_copy"]["shape_edit"]["removal"])


if __name__ == "__main__":
    unittest.main()
