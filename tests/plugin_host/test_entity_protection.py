import unittest
from unittest.mock import patch
from pathlib import Path
from io import BytesIO
from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_entity_protection import entity_protection
from core.plugin_world_export import apply_g0_patch
from tests.plugin_host.test_world_export import _FakeDB


def palette(name):
    return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": IntTag(1)}))


def fixture():
    indices = [0] * 4096
    indices[15 * 256 + 5 * 16 + 5] = 1
    raw = encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, [palette("minecraft:stone"), palette("minecraft:chest"), palette("minecraft:dirt")])]))
    empty = encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [palette("minecraft:stone")])]))
    entity = NamedTag(CompoundTag({"id": StringTag("Chest"), "x": IntTag(15), "y": IntTag(5), "z": IntTag(5)}))
    out = BytesIO()
    entity.save_to(out, compressed=False, little_endian=True)
    return {make_chunk_key(0, 0, None, b"/\0"): raw, make_chunk_key(1, 0, None, b"/\0"): empty,
            make_chunk_key(0, 0, None, b"1"): out.getvalue()}


class EntityProtectionTests(unittest.TestCase):
    def test_solitary_chest_and_cross_chunk_neighbour(self):
        records = fixture()
        result = entity_protection(records, "minecraft:overworld", ((0, 0, 0), (32, 16, 16)))
        self.assertEqual(result["locked_chunks"], [])
        self.assertIn([15, 5, 5], result["positions"])
        self.assertIn([16, 5, 5], result["positions"])
        self.assertNotIn([4, 5, 5], result["positions"])

    def test_damage_and_conflict_lock(self):
        records = fixture()
        key = make_chunk_key(0, 0, None, b"1")
        for raw in (b"bad", records[key] + records[key]):
            records[key] = raw
            result = entity_protection(records, "minecraft:overworld", ((0, 0, 0), (16, 16, 16)))
            self.assertEqual(result["locked_chunks"], [[0, 0]])

    def test_damaged_record_locks_only_its_chunk_and_adjacent_edge(self):
        records = fixture()
        records[make_chunk_key(0, 0, None, b"1")] = b"broken"
        result = entity_protection(records, "minecraft:overworld", ((0, 0, 0), (32, 2, 16)))
        self.assertEqual(result["locked_chunks"], [[0, 0]])
        self.assertIn([16, 0, 5], result["positions"])
        self.assertNotIn([17, 0, 5], result["positions"])

    def test_missing_neighbour_locks(self):
        records = fixture()
        del records[make_chunk_key(1, 0, None, b"/\0")]
        result = entity_protection(records, "minecraft:overworld", ((0, 0, 0), (16, 16, 16)))
        self.assertEqual(result["locked_chunks"], [[0, 0]])

    def test_export_preserves_entity_bytes(self):
        records = fixture()
        key = make_chunk_key(0, 0, None, b"1")
        original = records[key]
        def state(tag):
            return {"name": tag.compound["name"].py_str, "states": {}, "version": 1}
        def state_key(value):
            return value["name"]
        stone = {"name": "minecraft:stone", "states": {}, "version": 1}
        dirt = {"name": "minecraft:dirt", "states": {}, "version": 1}
        with patch("core.plugin_world_export._open_db", side_effect=lambda _: _FakeDB(records)):
            apply_g0_patch(Path("unused"), "minecraft:overworld", [{"pos": [2, 5, 5], "before": stone, "after": dirt}], state, state_key)
        self.assertEqual(records[key], original)
