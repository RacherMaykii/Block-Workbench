from __future__ import annotations

import struct
import unittest
from io import BytesIO

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, ListTag, NamedTag, StringTag, load_many
from core.block_editor import BlockStorage, ChestSpec, SubchunkData, build_chest_world_edits, encode_subchunk, parse_subchunk


def palette(name: str) -> NamedTag:
    return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": IntTag(1)}))


def tag_bytes(tag: NamedTag) -> bytes:
    buffer = BytesIO()
    tag.save_to(buffer, compressed=False, little_endian=True)
    return buffer.getvalue()


class FakeDB:
    def __init__(self, values: dict[bytes, bytes]) -> None:
        self.values = dict(values)

    def iterate(self):
        return iter(self.values.items())

    def get(self, key: bytes) -> bytes:
        if key not in self.values:
            raise KeyError(key)
        return self.values[key]


class BlockEditorTests(unittest.TestCase):
    def test_subchunk_round_trip_preserves_indices(self) -> None:
        indices = [0] * 4096
        indices[0] = 1
        indices[4095] = 1
        source = SubchunkData(9, 4, [BlockStorage(1, indices, [palette("minecraft:air"), palette("minecraft:stone")])])
        encoded = encode_subchunk(source)
        decoded = parse_subchunk(encoded, 4)
        self.assertEqual(decoded.version, 9)
        self.assertEqual(decoded.cy, 4)
        self.assertEqual(decoded.storages[0].indices, indices)
        self.assertEqual([tag.compound.get_string("name").py_str for tag in decoded.storages[0].palette], ["minecraft:air", "minecraft:stone"])

    def test_build_chest_edits_changes_only_target_block_and_adds_entity(self) -> None:
        dim_id = None
        target_subchunk_key = make_chunk_key(0, 0, dim_id, b"/" + struct.pack("b", 4))
        template_subchunk_key = make_chunk_key(1, 0, dim_id, b"/" + struct.pack("b", 4))
        target = encode_subchunk(SubchunkData(9, 4, [BlockStorage(1, [0] * 4096, [palette("minecraft:air")])]))
        template = encode_subchunk(
            SubchunkData(9, 4, [BlockStorage(1, [0] * 4096, [palette("minecraft:air"), palette("minecraft:chest")])])
        )
        chest_entity = NamedTag(
            CompoundTag(
                {
                    "id": StringTag("Chest"),
                    "x": IntTag(17),
                    "y": IntTag(64),
                    "z": IntTag(0),
                    "Items": ListTag([], element_type=10),
                }
            )
        )
        template_entity_key = make_chunk_key(1, 0, dim_id, b"1")
        db = FakeDB(
            {
                target_subchunk_key: target,
                template_subchunk_key: template,
                template_entity_key: tag_bytes(chest_entity),
            }
        )
        spec = ChestSpec(1, 64, 2, "测试地图画", ListTag([], element_type=10))
        edits = build_chest_world_edits(db, "minecraft:overworld", [spec])
        changed = parse_subchunk(edits.updates[target_subchunk_key], 4)
        target_index = 1 * 256 + 2 * 16
        block_name = changed.storages[0].palette[changed.storages[0].indices[target_index]].compound.get_string("name").py_str
        self.assertEqual(block_name, "minecraft:chest")
        self.assertEqual(sum(value != 0 for value in changed.storages[0].indices), 1)
        target_entity_key = make_chunk_key(0, 0, dim_id, b"1")
        entities = load_many(edits.updates[target_entity_key], compressed=False, little_endian=True)
        self.assertEqual(len(entities), 1)
        self.assertEqual(entities[0].compound.get_string("CustomName").py_str, "测试地图画")


if __name__ == "__main__":
    unittest.main()
