"""Regression cases for primary writes, neighboring entities and frozen preflight."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ShortTag
from core.block_editor import BlockStorage, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_contract import _canonical_state, _state_from_palette as read
from core.plugin_storage import _tail
from core.plugin_world_export import PluginWorldExportError
from tests.plugin_host.test_addition_export import _FakeDB, _palette
from tests.plugin_host.test_garden_entities import record, DIM
from tests.plugin_host.test_template_api import setup_api, empty_records, VERSION


REGION = {"min": [0, 0, 0], "max": [16, 32, 16]}
BOX = tuple(map(tuple, REGION.values()))
ENTITY = make_chunk_key(0, 0, None, b"1")
BASE = make_chunk_key(0, 0, None, b"/\0")
UPPER = make_chunk_key(0, 0, None, b"/\1")
DATA = make_chunk_key(0, 0, None, b"+")


def layered_records():
    records, _ = empty_records()
    layer = parse_subchunk(records[BASE], 0)
    storage = layer.storages[0]
    storage.palette.append(_palette("minecraft:chest", VERSION))
    storage.indices[5 * 256 + 5 * 16 + 5] = 2
    records[ENTITY] = record(0, 5)[ENTITY]
    data = bytearray(records[DATA])
    data[170:172] = (70).to_bytes(2, "little")
    records[DATA] = bytes(data)
    layer.storages.append(BlockStorage(0, [0] * 4096, [
        _palette("minecraft:air", VERSION), _palette("minecraft:water", VERSION),
    ]))
    # Force a legal non-minimal 2-bit encoding. Normal re-encoding would lose it.
    raw = encode_subchunk(layer)
    suffix = _tail(raw)
    records[BASE] = raw[:-len(suffix)] + b"\4" + bytes(1024) + suffix[513:]
    return records


class WritePreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.api, self.baseline, self.world = setup_api(Path(tmp.name), (1, 21, 130, 0, 0))
        self.records = layered_records()
        for module in ("plugin_region_reader", "plugin_world_export"):
            mock = patch(f"core.{module}.open_leveldb", return_value=_FakeDB(self.records))
            mock.start()
            self.addCleanup(mock.stop)

    def scene(self):
        return self.api.read_region_preview(self.baseline, REGION)

    def changes(self):
        scene = self.scene()
        after = next(s for s in scene["template_states"] if s["name"] == "minecraft:blue_concrete")
        return [dict(pos=b["pos"], before=b["state"], after=after) for b in scene["blocks"]
                if b["pos"] in ([8, 3, 8], [8, 19, 8])]

    def test_layer_and_verified_entity_data_survive_growth_and_creation(self):
        scene = self.scene()
        report = scene["write_preflight"]
        self.assertTrue(report["advisory_only"])
        self.assertEqual(report["restricted_chunks"], [])
        self.assertIn("minecraft:blue_concrete", report["materials"]["template_names"])
        self.assertEqual(report["preserved_extra_layers"], [[0, 0, 0]])
        self.assertEqual(scene["read_diagnostics"]["creatable_subchunks"], 1)
        self.assertEqual(len(scene["entity_protection"]["positions"]), 7)
        old = self.records.copy()
        changes = self.changes()
        self.assertEqual(len(changes), 2)
        self.assertTrue(self.api.validate_export_patch(self.baseline, REGION, changes)["eligible"])
        result = apply_addition_patch(self.world, DIM, changes, read, _canonical_state, BOX)
        self.assertTrue(result["independent_reopen_readback"])
        self.assertEqual(self.records[ENTITY], old[ENTITY])
        self.assertEqual(_tail(self.records[BASE]), _tail(old[BASE]))
        self.assertEqual(self.records[DATA][512:], old[DATA][512:])
        self.assertEqual(set(self.records) - set(old), {UPPER})

    def test_neighbor_or_unknown_entity_cannot_be_bypassed(self):
        changes = self.changes()
        neighbor = dict(changes[0], pos=[5, 6, 5])
        result = self.api.validate_patch(self.baseline, REGION, [neighbor])
        self.assertEqual(result["errors"][0]["code"], "BLOCK_ENTITY_PROTECTED")
        self.records[ENTITY] = b"broken"
        scene = self.scene()
        self.assertEqual(scene["entity_protection"]["locked_chunks"], [[0, 0]])
        self.assertEqual(scene["read_diagnostics"]["creatable_subchunks"], 0)
        self.assertFalse(assess_addition_patch(self.world, DIM, changes, read, _canonical_state, BOX)["eligible"])

    def test_cross_chunk_chest_partner_visible_outside_preview(self):
        for cx, x, partner in ((0, 15, (16, 1)), (1, 16, (15, 0))):
            self.records.update(record(cx, x, pair=partner))
            key = make_chunk_key(cx, 0, None, b"/\0")
            layer = parse_subchunk(self.records[key], 0)
            layer.storages[0].palette.append(_palette("minecraft:air"))
            self.records[key] = encode_subchunk(layer)
        self.records[DATA] = b"\x50\0" * 256 + b"biomes"
        self.assertEqual(self.scene()["read_diagnostics"]["creatable_subchunks"], 1)
        del self.records[make_chunk_key(1, 0, None, b"1")]
        self.assertEqual(self.scene()["read_diagnostics"]["creatable_subchunks"], 0)

    def test_readback_catches_secondary_only_corruption(self):
        class Corrupt(_FakeDB):
            def put_batch(self, updates):
                super().put_batch(updates)
                raw = self.records[BASE]
                offset = len(raw) - len(_tail(raw))
                self.records[BASE] = raw[:offset] + bytes([raw[offset] ^ 1]) + raw[offset + 1:]

        with patch("core.plugin_world_export.open_leveldb", return_value=Corrupt(self.records)):
            with self.assertRaisesRegex(PluginWorldExportError, "附加层字节"):
                apply_addition_patch(self.world, DIM, self.changes(), read, _canonical_state, BOX)

    def test_existing_source_and_height_limits_have_coordinates(self):
        layer = parse_subchunk(self.records[BASE], 0)
        layer.storages[0].palette[1].compound["val"] = ShortTag(18)
        self.records[BASE] = encode_subchunk(layer)
        self.records[DATA] = b"\x42\0" + self.records[DATA][2:]
        scene = self.scene()
        self.assertEqual(scene["blocks"][0]["write_restriction"], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        issue = scene["write_preflight"]["restricted_chunks"][0]
        self.assertEqual(issue["chunk"], [0, 0])
        self.assertIn("X=0", issue["reason"])
        self.assertEqual(scene["excluded_regions"][0]["min"], [0, 16, 0])
