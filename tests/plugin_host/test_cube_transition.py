from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, LongTag, NamedTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_block_templates import TemplateCatalog
from core.plugin_connection_rules import connection_solid
from core.plugin_export_capabilities import assess_supported_patch
from core.plugin_transition import resolve_cube_after_tag, transition_error
from tests.plugin_host.test_addition_export import _FakeDB


def state(name="minecraft:white_concrete", states=None, version=18168865):
    return {"name": name, "states": states or {}, "version": version}


def tag(value, *, long_version=False):
    values = {
        key: StringTag(item) if isinstance(item, str) else IntTag(item)
        for key, item in value["states"].items()
    }
    version = LongTag(value["version"]) if long_version else IntTag(value["version"])
    return NamedTag(CompoundTag({"name": StringTag(value["name"]), "states": CompoundTag(values), "version": version}))


def key(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _reader(value):
    root = value.compound
    return {"name": root["name"].py_str,
            "states": {name: tag.py_str if hasattr(tag, "py_str") else tag.py_int
                       for name, tag in root["states"].items()},
            "version": root["version"].py_int}


def _records():
    air, stone, white = tag(state("minecraft:air")), tag(state("minecraft:stone")), tag(state())
    values = [0] * 4096
    for x in range(16):
        for z in range(16):
            values[x * 256 + z * 16] = 1
    values[5 * 256 + 5 * 16 + 1] = 2
    heights = bytearray((65).to_bytes(2, "little") * 256)
    heights[(5 * 16 + 5) * 2:(5 * 16 + 6) * 2] = (66).to_bytes(2, "little")
    return {make_chunk_key(0, 0, None, b"/\0"): encode_subchunk(
        SubchunkData(9, 0, [BlockStorage(1, values, [air, stone, white])])),
        make_chunk_key(0, 0, None, b"+"): bytes(heights) + b"biomes",
        make_chunk_key(0, 0, None, b","): b")",
        make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0"}


class CubeTransitionTests(unittest.TestCase):
    def test_air_cube_cube_and_cube_air_are_explicitly_allowed(self):
        air = state("minecraft:air")
        white, black = state(), state("minecraft:black_concrete")
        self.assertIsNone(transition_error(air, white, False, frozenset()))
        self.assertIsNone(transition_error(white, black, False, frozenset()))
        self.assertIsNone(transition_error(white, air, False, frozenset()))

    def test_direct_replacement_both_directions_requires_valid_supported_states(self):
        from core.plugin_addition_export import ADDITION_BLOCKS
        white = state()
        for shape in (state("minecraft:oak_stairs", {"weirdo_direction": 0, "upside_down_bit": 0}),
                      state("minecraft:oak_slab", {"minecraft:vertical_half": "top"})):
            self.assertIsNone(transition_error(white, shape, True, ADDITION_BLOCKS))
            self.assertIsNone(transition_error(shape, white, True, ADDITION_BLOCKS))
            shape["states"]["extra"] = 1
            self.assertIsNotNone(transition_error(white, shape, True, ADDITION_BLOCKS))
            self.assertIsNotNone(transition_error(shape, white, True, ADDITION_BLOCKS))

    def test_shape_unknown_and_noncanonical_air_are_rejected(self):
        white = state()
        stair = state("minecraft:oak_stairs", {"weirdo_direction": 0, "upside_down_bit": 0})
        self.assertEqual(transition_error(white, stair, True, frozenset())[0], "CUBE_SHAPE_TRANSITION_UNSUPPORTED")
        self.assertEqual(transition_error(state("minecraft:cave_air"), white, False, frozenset())[0],
                         "CUBE_TRANSITION_UNSUPPORTED")
        self.assertEqual(transition_error(
            state("minecraft:air", {"invented": 1}), white, False, frozenset(),
        )[0], "AIR_STATE_SCHEMA_UNSUPPORTED")
        bad = state(states={"invented": 1})
        self.assertEqual(transition_error(state("minecraft:air"), bad, False, frozenset())[0],
                         "CUBE_STATE_KEYS_UNSUPPORTED")

    def test_template_or_exact_safe_sample_and_ambiguity_gate(self):
        after = state()
        canonical = key(after)
        exact = tag(after)
        chosen, error = resolve_cube_after_tag(after, canonical, {canonical: exact}, {}, set())
        self.assertIs(chosen, exact)
        chosen, error = resolve_cube_after_tag(after, canonical, {}, {canonical: exact}, set())
        self.assertIs(chosen, exact)
        self.assertIsNone(error)
        chosen, error = resolve_cube_after_tag(after, canonical, {canonical: exact}, {canonical: exact}, {canonical})
        self.assertIsNone(chosen)
        self.assertEqual(error[0], "AMBIGUOUS_SAMPLED_CUBE_NBT")
        chosen, error = resolve_cube_after_tag(after, canonical, {}, {canonical: tag(after, long_version=True)}, set())
        self.assertIsNone(chosen)
        self.assertEqual(error[0], "CUBE_RAW_TAG_TYPE_UNSUPPORTED")
        stone = state("minecraft:stone")
        stone_key = key(stone)
        legacy = NamedTag(CompoundTag({
            "name": StringTag("minecraft:stone"), "states": CompoundTag(),
            "version": IntTag(18168865), "val": ShortTag(0),
        }))
        chosen, error = resolve_cube_after_tag(stone, stone_key, {stone_key: tag(stone)}, {stone_key: legacy}, set())
        self.assertIs(chosen, legacy)
        self.assertIsNone(error)
        legacy.compound["val"] = ShortTag(1)
        chosen, error = resolve_cube_after_tag(stone, stone_key, {stone_key: tag(stone)}, {stone_key: legacy}, set())
        self.assertIsNone(chosen)
        self.assertEqual(error[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")

    def test_connection_support_needs_safe_cube_schema_and_excludes_glass(self):
        self.assertTrue(connection_solid(state()))
        self.assertIsNone(connection_solid(state(states={"invented": 1})))
        self.assertIsNone(connection_solid(state("minecraft:white_stained_glass")))

    def test_replace_and_delete_use_exact_tags_and_update_height(self):
        records = _records()
        white, black, air = state(), state("minecraft:black_concrete"), state("minecraft:air")
        templates = TemplateCatalog([black], {key(black): tag(black)}, {"supported": True})
        replace = {"pos": [5, 1, 5], "before": white, "after": black}
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ), patch("core.plugin_addition_export.load_template_catalog", return_value=templates):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [replace], _reader, key,
                                           ((0, 0, 0), (16, 16, 16)))
            applied = apply_addition_patch(Path(temporary), "minecraft:overworld", [replace], _reader, key,
                                           ((0, 0, 0), (16, 16, 16)))
        self.assertTrue(report["eligible"], report["errors"])
        self.assertEqual(report["policy"]["id"], "g7-template-cube-transition/v1")
        self.assertTrue(applied["independent_reopen_readback"])
        stored = parse_subchunk(records[make_chunk_key(0, 0, None, b"/\0")], 0).storages[0]
        self.assertEqual(_reader(stored.palette[stored.indices[5 * 256 + 5 * 16 + 1]]), black)
        delete = {"pos": [5, 1, 5], "before": black, "after": air}
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ), patch("core.plugin_addition_export.load_template_catalog", return_value=templates):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [delete], _reader, key,
                                           ((0, 0, 0), (16, 16, 16)))
            apply_addition_patch(Path(temporary), "minecraft:overworld", [delete], _reader, key,
                                 ((0, 0, 0), (16, 16, 16)))
        self.assertTrue(report["eligible"], report["errors"])
        self.assertEqual(int.from_bytes(records[make_chunk_key(0, 0, None, b"+")][170:172], "little"), 65)

    def test_known_profile_routes_g0_replacement_through_template_palette_growth(self):
        records = _records()
        stone, dirt = state("minecraft:stone"), state("minecraft:dirt")
        catalog = TemplateCatalog([dirt], {key(dirt): tag(dirt)}, {"supported": True})
        change = {"pos": [0, 0, 0], "before": stone, "after": dirt}
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ), patch("core.plugin_export_capabilities.load_template_catalog", return_value=catalog), patch(
            "core.plugin_addition_export.load_template_catalog", return_value=catalog,
        ):
            report = assess_supported_patch(
                Path(temporary), "minecraft:overworld", [change], _reader, key,
                ((0, 0, 0), (16, 16, 16)),
            )
        self.assertTrue(report["eligible"], report["errors"])
        self.assertEqual(report["policy"]["id"], "g7-template-cube-transition/v1")


if __name__ == "__main__":
    unittest.main()
