from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, ShortTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_export_capabilities import export_capabilities
from core.plugin_materials import BlockMaterialResolver
from core.plugin_shape_catalog import SHAPE_CATALOG
from core.plugin_shape_transforms import build_shape_tag_catalog
from core.plugin_trapdoor_states import (
    TRAPDOOR_BLOCKS,
    TRAPDOOR_KEYS,
    TRAPDOOR_PANEL_EDGES,
    trapdoor_aux,
    trapdoor_state_error,
    trapdoor_variants,
)
from core.plugin_world_export import _tag_bytes
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.connection_fixtures import add_known_air_neighbors, topology_box
from tests.plugin_host.test_shape_edit import BOX, _change, _heights, _key, _state, _tag


FIXTURE_BOX = topology_box(BOX)


def _trapdoor(name: str, direction: int, opened: int, upper: int, *, version: int = 1, val=True, extra=None):
    states = {"direction": direction, "open_bit": opened, "upside_down_bit": upper}
    aux = direction + 4 * upper + 8 * opened if val else None
    return _tag(name, states, byte_keys=TRAPDOOR_KEYS, version=version, val=aux, extra=extra)


def _json_state(name: str, direction: int, opened: int, upper: int, *, version: int = 1):
    return {
        "name": name,
        "states": {"direction": direction, "open_bit": opened, "upside_down_bit": upper},
        "version": version,
    }


def _records(tags, indices=None):
    palette = [_tag("minecraft:air"), *tags]
    values = [0] * 4096 if indices is None else list(indices)
    key = make_chunk_key(0, 0, None, b"/\0")
    records = {
        key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, values, palette)])),
        make_chunk_key(0, 0, None, b"+"): _heights(values, palette),
        make_chunk_key(0, 0, None, b","): b")",
        make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
    }
    add_known_air_neighbors(records, palette[0], [(0, 0, 0)])
    return records, key


class TrapdoorWriteTests(unittest.TestCase):
    def assess(self, records, changes, box=FIXTURE_BOX):
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            return assess_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, box)

    def test_explicit_catalog_and_strict_state_schema(self):
        self.assertEqual(len(TRAPDOOR_BLOCKS), 21)
        self.assertIn("minecraft:trapdoor", TRAPDOOR_BLOCKS)
        self.assertIn("minecraft:waxed_oxidized_copper_trapdoor", TRAPDOOR_BLOCKS)
        self.assertNotIn("minecraft:oak_trapdoor", TRAPDOOR_BLOCKS)
        self.assertNotIn("minecraft:poplar_trapdoor", TRAPDOOR_BLOCKS)
        self.assertNotIn("minecraft:invented_trapdoor", TRAPDOOR_BLOCKS)
        self.assertTrue(all(SHAPE_CATALOG[name].kind == "trapdoor" for name in TRAPDOOR_BLOCKS))

        valid = _json_state("minecraft:iron_trapdoor", 3, 1, 0)
        self.assertIsNone(trapdoor_state_error(valid))
        invalid = [
            {**valid, "states": {"direction": 0, "open_bit": 0}},
            {**valid, "states": {**valid["states"], "waterlogged_bit": 0}},
            {**valid, "states": {**valid["states"], "direction": 4}},
            {**valid, "states": {**valid["states"], "direction": True}},
            {**valid, "states": {**valid["states"], "open_bit": False}},
            {**valid, "states": {**valid["states"], "upside_down_bit": 2}},
        ]
        self.assertTrue(all(trapdoor_state_error(state) is not None for state in invalid))

    def test_variants_and_aux_cover_exact_sixteen_states(self):
        sample = _json_state("minecraft:iron_trapdoor", 1, 0, 1, version=18168865)
        variants = trapdoor_variants(sample)
        self.assertEqual(len(variants), 16)
        self.assertEqual(len({_key(state) for state in variants}), 16)
        self.assertEqual({trapdoor_aux(state) for state in variants}, set(range(16)))
        self.assertTrue(all(state["name"] == sample["name"] for state in variants))
        self.assertTrue(all(state["version"] == sample["version"] for state in variants))

    def test_direction_maps_to_verified_panel_edges_in_host_material_shape(self):
        self.assertEqual(TRAPDOOR_PANEL_EDGES, {0: "west", 1: "east", 2: "north", 3: "south"})
        with tempfile.TemporaryDirectory() as temporary:
            resolver = BlockMaterialResolver(Path(temporary))
            for direction, edge in TRAPDOOR_PANEL_EDGES.items():
                state = _json_state("minecraft:iron_trapdoor", direction, 1, 0)
                material = resolver.get(state)
                self.assertFalse(material["missing"])
                self.assertEqual(material["shape"], {
                    "kind": "trapdoor", "half": "bottom", "facing": edge, "open": True,
                })

    def test_all_explicit_families_derive_raw_nbt_with_preserved_types(self):
        tags = [_trapdoor(name, 0, 0, 0) for name in sorted(TRAPDOOR_BLOCKS)]
        indices = [0] * 4096
        for index in range(len(tags)):
            indices[index] = index + 1
        records, _key_bytes = _records(tags, indices)
        catalog = build_shape_tag_catalog(records, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
        self.assertEqual(len(catalog.derived_states), len(TRAPDOOR_BLOCKS) * 16)
        for name in TRAPDOOR_BLOCKS:
            for direction in range(4):
                for opened in (0, 1):
                    for upper in (0, 1):
                        expected = _json_state(name, direction, opened, upper)
                        tag = catalog.derived[_key(expected)]
                        states = tag.compound["states"]
                        self.assertEqual(_state(tag), expected)
                        self.assertIsInstance(tag.compound["val"], ShortTag)
                        self.assertEqual(tag.compound["val"].py_int, trapdoor_aux(expected))
                        self.assertTrue(all(isinstance(states[key], ByteTag) for key in TRAPDOOR_KEYS))

    def test_add_replace_delete_and_readback_exact_raw_aux(self):
        name = "minecraft:iron_trapdoor"
        tags = [_trapdoor(name, direction, 0, 0) for direction in range(3)]
        indices = [0] * 4096
        indices[0], indices[256], indices[512] = 1, 2, 3
        records, target = _records(tags, indices)
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        changes = [
            _change((0, 0, 0), _json_state(name, 0, 0, 0), _json_state(name, 3, 1, 0)),
            _change((1, 0, 0), _json_state(name, 1, 0, 0), _json_state(name, 1, 0, 1)),
            _change((2, 0, 0), _json_state(name, 2, 0, 0), air),
            _change((3, 0, 0), air, _json_state(name, 2, 1, 1)),
        ]
        assessment = self.assess(records, changes)
        self.assertTrue(assessment["eligible"], assessment["errors"])
        self.assertEqual(assessment["policy"]["id"], "g5-region-derived-shape-edit/v1")
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            applied = apply_addition_patch(
                Path(temporary), "minecraft:overworld", changes, _state, _key, FIXTURE_BOX,
            )
        self.assertIn(target, records)
        self.assertEqual(applied["created_subchunk_keys"], [])
        storage = parse_subchunk(records[target], 0).storages[0]
        for position, expected in ((0, changes[0]["after"]), (256, changes[1]["after"]),
                                   (512, air), (768, changes[3]["after"])):
            tag = storage.palette[storage.indices[position]]
            self.assertEqual(_state(tag), expected)
            if expected["name"] != "minecraft:air":
                self.assertIsInstance(tag.compound["val"], ShortTag)
                self.assertEqual(tag.compound["val"].py_int, trapdoor_aux(expected))

    def test_aux_root_region_and_structure_gates_fail_closed(self):
        name = "minecraft:iron_trapdoor"
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        desired = _json_state(name, 3, 1, 1)
        for bad in (
            _tag(name, desired["states"], byte_keys=TRAPDOOR_KEYS, val=0),
            _trapdoor(name, 0, 0, 0, extra=1),
        ):
            records, _ = _records([bad], [1] + [0] * 4095)
            report = self.assess(records, [_change((3, 0, 0), air, desired)])
            self.assertEqual(report["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")

        records, target = _records([_trapdoor(name, 0, 0, 0)], [1] + [0] * 4095)
        outside = self.assess(records, [_change((3, 0, 0), air, desired)], ((2, 0, 0), (16, 16, 16)))
        self.assertEqual(outside["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        wrong_version = {**desired, "version": 2}
        self.assertEqual(
            self.assess(records, [_change((3, 0, 0), air, wrong_version)])["errors"][0]["code"],
            "REGION_SHAPE_TEMPLATE_NOT_SAMPLED",
        )
        records[make_chunk_key(0, 0, None, b"1")] = b"block-entity"
        self.assertEqual(
            self.assess(records, [_change((0, 0, 0), _json_state(name, 0, 0, 0), air)])["errors"][0]["code"],
            "BLOCK_ENTITY_CHUNK",
        )
        del records[make_chunk_key(0, 0, None, b"1")]
        primary = parse_subchunk(records[target], 0).storages[0]
        records[target] = encode_subchunk(SubchunkData(9, 0, [primary, BlockStorage(1, [0] * 4096, [_tag("minecraft:water")])]))
        self.assertEqual(
            self.assess(records, [_change((0, 0, 0), _json_state(name, 0, 0, 0), air)])["errors"][0]["code"],
            "UNSUPPORTED_SUBCHUNK_SHAPE",
        )

    def test_capabilities_publish_trapdoor_contract(self):
        capabilities = export_capabilities()
        contract = capabilities["derived_states"]["trapdoor"]
        self.assertEqual(contract["blocks"], sorted(TRAPDOOR_BLOCKS))
        self.assertEqual(contract["keys"], ["direction", "open_bit", "upside_down_bit"])
        self.assertTrue(TRAPDOOR_BLOCKS <= set(capabilities["export_world_copy"]["allowed_blocks"]))
        self.assertTrue(TRAPDOOR_BLOCKS <= set(capabilities["export_world_copy"]["shape_edit"]["allowed_blocks"]))
        self.assertTrue(capabilities["export_world_copy"]["requires_gui_confirmation"])


if __name__ == "__main__":
    unittest.main()
