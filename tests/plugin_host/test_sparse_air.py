"""Omitted layers in real-world-style columns, using synthetic NBT only."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, IntTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch
from core.plugin_addition_height import prepare_height_updates
from core.plugin_contract import _canonical_state, _state_from_palette as read
from core.plugin_omitted_creation import creation_air_tag
from core.plugin_region_reader import read_region_copy, PluginRegionReadError
from core.plugin_world_export import PluginWorldExportError
from tests.plugin_host.test_addition_export import _FakeDB, _palette
from tests.plugin_host.test_template_api import empty_records, setup_api, VERSION


def key(suffix):
    return make_chunk_key(0, 0, None, suffix)


DATA = key(b"+")
BASE = key(b"/\0")
WORLD = "minecraft:overworld"
REGION = {"min": [0, 0, 0], "max": [16, 64, 16]}


def garden():
    records, _ = empty_records()
    layer = parse_subchunk(records[BASE], 0)
    storage = layer.storages[0]
    storage.palette[1] = _palette("minecraft:grass_block", VERSION)
    for name in ("poppy", "tall_grass", "tall_grass", "iron_bars", "andesite_wall"):
        storage.palette.append(_palette("minecraft:" + name, VERSION))
    storage.palette[3].compound["states"]["upper_block_bit"] = ByteTag(0)
    storage.palette[4].compound["states"]["upper_block_bit"] = ByteTag(1)
    wall = storage.palette[6].compound["states"]
    wall["wall_post_bit"] = ByteTag(1)
    for direction in ("east", "west", "north", "south"):
        wall["wall_connection_type_" + direction] = StringTag("none")
    storage.palette.append(_palette("custom:air", VERSION))
    storage.indices[1] = 2
    storage.indices[257:259] = [3, 4]
    storage.indices[513:515] = [5, 5]
    storage.indices[769:772] = [6, 6, 6]
    records[BASE] = encode_subchunk(layer)
    return records


class SparseAirTests(unittest.TestCase):
    def test_exact_templates_high_write_reload_and_gap_write(self):
        records = garden()
        original = records.copy()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)
        ), patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            api, baseline, world = setup_api(Path(tmp), (1, 21, 130, 0, 0))
            for y in (51, 19):
                scene = api.read_region_preview(baseline, REGION)
                self.assertFalse(scene["excluded_regions"])
                new = next(s for s in scene["template_states"] if s["name"] == "minecraft:blue_concrete")
                target = next(b for b in scene["blocks"] if b["pos"] == [8, y, 8])
                self.assertEqual(target["read_status"], "creatable_air")
                changes = [{"pos": target["pos"], "before": target["state"], "after": new}]
                result = api.validate_export_patch(baseline, REGION, changes)
                self.assertTrue(result["eligible"], result["errors"])
                applied = apply_addition_patch(world, WORLD, changes, read, _canonical_state,
                                                ((0, 0, 0), (16, 64, 16)))
                self.assertEqual(applied["created_subchunk_keys"], [key(b"/" + bytes([y // 16])).hex()])
                self.assertNotIn(key(b"/\2"), records)
                expected = bytearray(original[DATA])
                expected[272:274] = (51 + 65).to_bytes(2, "little")
                self.assertEqual(records[DATA], bytes(expected))
                self.assertEqual(records[BASE], original[BASE])
            with self.assertRaises(PluginRegionReadError):
                read_region_copy(world, WORLD, ((0, 32, 0), (1, 33, 1)), read, allow_omitted_layers=False)

    def test_ambiguous_air_referenced_custom_and_invalid_cover_fail_closed(self):
        for case in ("referenced", "ambiguous", "solid", "gap", "tall", "wall", "unsupported"):
            with self.subTest(case=case):
                records = garden()
                layer = parse_subchunk(records[BASE], 0)
                storage = layer.storages[0]
                if case == "referenced":
                    storage.indices[1] = 7
                elif case == "ambiguous":
                    storage.palette.append(_palette("minecraft:air", VERSION + 1))
                elif case == "solid":
                    storage.indices[1] = 1
                elif case == "gap":
                    storage.indices[513] = 0
                elif case == "tall":
                    storage.indices[258] = 3
                elif case == "wall":
                    storage.palette[6].compound["states"].clear()
                else:
                    storage.indices[0] = 0
                records[BASE] = encode_subchunk(layer)
                with self.assertRaises(PluginWorldExportError):
                    creation_air_tag(records, 0, 1, 0, read)
                if case != "ambiguous":
                    with self.assertRaises(PluginWorldExportError):
                        prepare_height_updates(records, [{"pos": [8, 32, 8], "after": read(storage.palette[1])}], read)

    def test_remote_legacy_zero_does_not_shadow_the_exact_template(self):
        records = garden()
        legacy = _palette("minecraft:blue_concrete", VERSION)
        spare = _palette("minecraft:blue_concrete", VERSION)
        air = _palette("minecraft:air", VERSION)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)
        ), patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            api, baseline, world = setup_api(Path(tmp), (1, 21, 130, 0, 0))
            change = {"pos": [5, 35, 5], "before": read(air), "after": read(spare)}
            remote = make_chunk_key(24, 9, None, b"/\x04")
            for val in (ShortTag(1), IntTag(0), ShortTag(0)):
                legacy.compound["val"] = val
                records[remote] = encode_subchunk(SubchunkData(
                    9, 4, [BlockStorage(1, [0] * 4095 + [1], [legacy, spare])]
                ))
                report = api.validate_export_patch(baseline, REGION, [change])
                if type(val) is not ShortTag or val.py_int:
                    self.assertFalse(report["eligible"])
                    self.assertEqual(report["errors"][0]["code"], "AMBIGUOUS_SAMPLED_CUBE_NBT")
                else:
                    self.assertTrue(report["eligible"], report["errors"])
            old = records[remote]
            apply_addition_patch(world, WORLD, [change], read, _canonical_state, ((0, 0, 0), (16, 64, 16)))
            self.assertEqual(records[remote], old)
            storage = parse_subchunk(records[key(b"/\x02")], 2).storages[0]
            self.assertNotIn("val", storage.palette[1].compound)

    def test_interior_gap_needs_lower_evidence_and_matching_height(self):
        for missing_floor in (False, True):
            records = garden()
            storage = BlockStorage(1, [0] * 4096, [_palette("minecraft:air", VERSION),
                                                   _palette("minecraft:stone", VERSION)])
            storage.indices[0] = 1
            records[key(b"/\2")] = encode_subchunk(SubchunkData(9, 2, [storage]))
            if missing_floor:
                layer = parse_subchunk(records[BASE], 0)
                layer.storages[0].indices[0:2] = [0, 0]
                records[BASE] = encode_subchunk(layer)
                records[DATA] = (97).to_bytes(2, "little") + records[DATA][2:]
            with self.assertRaises(PluginWorldExportError):
                creation_air_tag(records, 0, 1, 0, read)
