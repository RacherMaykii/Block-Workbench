from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, IntTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import assess_addition_patch
from core.plugin_gate_states import (
    CARDINAL_KEY,
    GATE_BLOCKS,
    GATE_FACINGS,
    GATE_TEXTURES,
    LEGACY_DIRECTION_KEY,
    LEGACY_GATE_KEYS,
    MODERN_GATE_KEYS,
    gate_aux,
    gate_facing,
    gate_material,
    gate_raw_state_error,
    gate_shape,
    gate_state_error,
    gate_variants,
)
from core.plugin_materials import BlockMaterialResolver
from core.plugin_shape_transforms import build_shape_tag_catalog
from core.plugin_world_export import _tag_bytes
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.test_gate_topology import AIR, fixture, gate, index
from tests.plugin_host.test_shape_edit import _key as _state_key, _state, _tag
from tests.plugin_host.test_shape_edit import BOX, _change


def _modern(name="minecraft:spruce_fence_gate", facing="south", opened=0, in_wall=0, version=1):
    return {"name": name, "version": version, "states": {
        CARDINAL_KEY: facing, "open_bit": opened, "in_wall_bit": in_wall,
    }}


def _legacy(name="minecraft:spruce_fence_gate", direction=0, opened=0, in_wall=0, version=1):
    return {"name": name, "version": version, "states": {
        LEGACY_DIRECTION_KEY: direction, "open_bit": opened, "in_wall_bit": in_wall,
    }}


def _key(state):
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def _catalog(tags):
    palette = [_tag("minecraft:air"), *tags]
    indices = list(range(1, len(tags) + 1)) + [0] * (4096 - len(tags))
    records = {make_chunk_key(0, 0, None, b"/\0"): encode_subchunk(
        SubchunkData(9, 0, [BlockStorage(1, indices, palette)]),
    )}
    return build_shape_tag_catalog(
        records, "minecraft:overworld", ((0, 0, 0), (16, 16, 16)),
        _state, _state_key, _tag_bytes,
    )


class GateStateTests(unittest.TestCase):
    def test_explicit_official_local_texture_intersection(self):
        self.assertEqual(len(GATE_BLOCKS), 12)
        self.assertEqual(GATE_BLOCKS, frozenset(GATE_TEXTURES))
        self.assertIn("minecraft:fence_gate", GATE_BLOCKS)
        self.assertIn("minecraft:pale_oak_fence_gate", GATE_BLOCKS)
        self.assertNotIn("minecraft:poplar_fence_gate", GATE_BLOCKS)
        self.assertNotIn("minecraft:invented_fence_gate", GATE_BLOCKS)

    def test_modern_and_legacy_schemas_are_exact_and_mutually_exclusive(self):
        self.assertEqual(MODERN_GATE_KEYS, {CARDINAL_KEY, "open_bit", "in_wall_bit"})
        self.assertEqual(LEGACY_GATE_KEYS, {LEGACY_DIRECTION_KEY, "open_bit", "in_wall_bit"})
        self.assertIsNone(gate_state_error(_modern()))
        self.assertIsNone(gate_state_error(_legacy()))
        invalid = [
            {**_modern(), "states": {}},
            {**_modern(), "states": []},
            {**_modern(), "states": None},
            {**_modern(), "states": {**_modern()["states"], LEGACY_DIRECTION_KEY: 0}},
            _modern(facing="up"), _legacy(direction=4),
            _modern(opened=True), _modern(in_wall=False), _legacy(direction=True),
            _modern(opened=2), _legacy(in_wall=2),
        ]
        self.assertTrue(all(gate_state_error(state) is not None for state in invalid))

    def test_facing_and_aux_match_both_sampled_raw_schemas(self):
        self.assertEqual(GATE_FACINGS, ("south", "west", "north", "east"))
        for direction, facing in enumerate(GATE_FACINGS):
            for opened in (0, 1):
                for in_wall in (0, 1):
                    expected = direction + 4 * opened + 8 * in_wall
                    modern = _modern(facing=facing, opened=opened, in_wall=in_wall)
                    legacy = _legacy(direction=direction, opened=opened, in_wall=in_wall)
                    self.assertEqual(gate_facing(modern), facing)
                    self.assertEqual(gate_facing(legacy), facing)
                    self.assertEqual(gate_aux(modern), expected)
                    self.assertEqual(gate_aux(legacy), expected)

    def test_variants_preserve_sample_identity_and_schema(self):
        for sample, key in ((_modern(version=18100737), CARDINAL_KEY),
                            (_legacy(version=17959425), LEGACY_DIRECTION_KEY)):
            with self.subTest(schema=key):
                variants = gate_variants(sample)
                self.assertEqual(len(variants), len({_key(state) for state in variants}))
                self.assertTrue(all(state["name"] == sample["name"] for state in variants))
                self.assertTrue(all(state["version"] == sample["version"] for state in variants))
                self.assertTrue(all(key in state["states"] for state in variants))
                other = LEGACY_DIRECTION_KEY if key == CARDINAL_KEY else CARDINAL_KEY
                self.assertTrue(all(other not in state["states"] for state in variants))
                self.assertEqual(len(variants), 8)
                self.assertEqual({gate_aux(state) for state in variants}, set(range(8)))
                self.assertTrue(all(state["states"]["in_wall_bit"] == 0 for state in variants))

    def test_raw_nbt_types_and_aux_are_strict_for_both_schemas(self):
        from tests.plugin_host.test_shape_edit import _tag

        modern = _tag("minecraft:spruce_fence_gate", _modern(facing="north")["states"],
                      byte_keys={"open_bit", "in_wall_bit"}, val=2)
        legacy = _tag("minecraft:spruce_fence_gate", _legacy(direction=3)["states"],
                      byte_keys={"open_bit", "in_wall_bit"}, val=3)
        self.assertIsNone(gate_raw_state_error(modern.compound))
        self.assertIsNone(gate_raw_state_error(legacy.compound))

        wrong = []
        item = _tag("minecraft:spruce_fence_gate", _modern()["states"],
                    byte_keys={"open_bit", "in_wall_bit"}, val=0)
        item.compound["states"][CARDINAL_KEY] = IntTag(0)
        wrong.append(item)
        item = _tag("minecraft:spruce_fence_gate", _legacy()["states"],
                    byte_keys={"open_bit", "in_wall_bit"}, val=0)
        item.compound["states"][LEGACY_DIRECTION_KEY] = ShortTag(0)
        wrong.append(item)
        item = _tag("minecraft:spruce_fence_gate", _modern()["states"], val=0)
        wrong.append(item)  # integer states default to IntTag, while bits require ByteTag.
        item = _tag("minecraft:spruce_fence_gate", _modern()["states"],
                    byte_keys={"open_bit", "in_wall_bit"}, val=1)
        wrong.append(item)
        item = _tag("minecraft:spruce_fence_gate", _modern()["states"],
                    byte_keys={"open_bit", "in_wall_bit"})
        item.compound["val"] = StringTag("0")
        wrong.append(item)
        wrong.append(_tag("minecraft:spruce_fence_gate", _modern()["states"],
                          byte_keys={"open_bit", "in_wall_bit"}, val=0, extra=1))
        self.assertTrue(all(gate_raw_state_error(tag.compound) is not None for tag in wrong))

    def test_raw_catalog_derives_both_schemas_with_exact_tag_types(self):
        modern = _tag("minecraft:spruce_fence_gate", _modern(version=18100737)["states"],
                      byte_keys={"open_bit", "in_wall_bit"}, version=18100737, val=0)
        legacy = _tag("minecraft:spruce_fence_gate", _legacy(version=17959425)["states"],
                      byte_keys={"open_bit", "in_wall_bit"}, version=17959425)
        legacy.compound["val"] = IntTag(0)
        catalog = _catalog([modern, legacy])
        modern_states = [state for state in catalog.derived_states if state["version"] == 18100737]
        legacy_states = [state for state in catalog.derived_states if state["version"] == 17959425]
        self.assertEqual(len(modern_states), 8)
        self.assertEqual(len(legacy_states), 8)
        for state in modern_states + legacy_states:
            tag = catalog.derived[_state_key(state)]
            raw_states = tag.compound["states"]
            self.assertIsInstance(raw_states["open_bit"], ByteTag)
            self.assertIsInstance(raw_states["in_wall_bit"], ByteTag)
            self.assertEqual(state["states"]["in_wall_bit"], 0)
            if CARDINAL_KEY in state["states"]:
                self.assertIsInstance(raw_states[CARDINAL_KEY], StringTag)
                self.assertIsInstance(tag.compound["val"], ShortTag)
            else:
                self.assertIsInstance(raw_states[LEGACY_DIRECTION_KEY], IntTag)
                self.assertIsInstance(tag.compound["val"], IntTag)
            self.assertEqual(tag.compound["val"].py_int, gate_aux(state))

    def test_raw_catalog_rejects_bad_types_aux_and_unknown_root(self):
        desired = _modern()
        bad_type = _tag(desired["name"], desired["states"], val=0)
        bad_aux = _tag(desired["name"], desired["states"],
                       byte_keys={"open_bit", "in_wall_bit"}, val=1)
        unknown_root = _tag(desired["name"], desired["states"],
                            byte_keys={"open_bit", "in_wall_bit"}, val=0, extra=1)
        for label, tag in (("bad_type", bad_type), ("bad_aux", bad_aux),
                           ("unknown_root", unknown_root)):
            with self.subTest(label=label):
                catalog = _catalog([tag])
                self.assertFalse(catalog.derived_states)
                self.assertFalse(catalog.derived)

    def test_deletion_rejects_wrong_current_raw_bit_type_and_aux(self):
        for label in ("bit_type", "aux"):
            with self.subTest(label=label):
                records, key = fixture()
                subchunk = parse_subchunk(records[key], 0)
                storage = subchunk.storages[0]
                tag = storage.palette[storage.indices[index((5, 5, 5))]]
                if label == "bit_type":
                    tag.compound["states"]["open_bit"] = IntTag(0)
                    expected = "UNPROVEN_GATE_NBT"
                else:
                    tag.compound["val"] = ShortTag(1)
                    expected = "UNPROVEN_GATE_AUX"
                records[key] = encode_subchunk(subchunk)
                with tempfile.TemporaryDirectory() as temporary, patch(
                    "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
                ):
                    result = assess_addition_patch(
                        Path(temporary), "minecraft:overworld",
                        [_change((5, 5, 5), gate(), AIR)], _state, _state_key, BOX,
                    )
                self.assertFalse(result["eligible"])
                self.assertIn(expected, {item["code"] for item in result["errors"]})

    def test_shape_reports_opening_direction_open_and_in_wall(self):
        self.assertEqual(gate_shape(_modern(facing="east", opened=1, in_wall=0)), {
            "kind": "gate", "facing": "east", "open": True,
            "in_wall": False, "connection_group": "gate",
        })
        self.assertEqual(gate_shape(_legacy(direction=2, opened=0, in_wall=1)), {
            "kind": "gate", "facing": "north", "open": False,
            "in_wall": True, "connection_group": "gate",
        })
        self.assertIsNone(gate_shape(_modern(facing="invalid")))

    def test_materials_resolve_all_explicit_ids_and_keep_shape(self):
        with tempfile.TemporaryDirectory() as temporary:
            resolver = BlockMaterialResolver(Path(temporary))
            for name in sorted(GATE_BLOCKS):
                with self.subTest(name=name):
                    state = _modern(name=name, facing="west")
                    material = resolver.get(state)
                    self.assertFalse(material["missing"], material)
                    self.assertEqual(material["shape"]["kind"], "gate")
                    direct = gate_material(name.removeprefix("minecraft:"), state["states"])
                    self.assertIsNotNone(direct)
                    self.assertTrue(all(value[0] == [GATE_TEXTURES[name]] for value in direct[0].values()))


if __name__ == "__main__":
    unittest.main()
