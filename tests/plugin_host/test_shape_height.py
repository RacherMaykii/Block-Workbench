from __future__ import annotations

import unittest

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_addition_height import prepare_height_updates
from core.plugin_api import _state_from_palette


AIR = {"name": "minecraft:air", "states": {}, "version": 1}
SLAB = {"name": "minecraft:smooth_stone_slab", "states": {"minecraft:vertical_half": "bottom"}, "version": 1}


def _tag(state):
    states = CompoundTag({key: StringTag(value) for key, value in state["states"].items()})
    return NamedTag(CompoundTag({"name": StringTag(state["name"]), "states": states, "version": IntTag(state["version"])}))


def _fixture(ys):
    palette = [_tag(AIR), _tag(SLAB)]
    indices = [0] * 4096
    for y in ys:
        indices[y] = 1
    heights = bytearray(512)
    heights[0:2] = (max(ys, default=-65) + 65).to_bytes(2, "little")
    return {
        make_chunk_key(0, 0, None, b"/\0"): encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, palette)])),
        make_chunk_key(0, 0, None, b"+"): bytes(heights) + b"biomes-unchanged",
        make_chunk_key(0, 0, None, b","): b")",
        make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
    }


def _change(y, before, after):
    return {"pos": [0, y, 0], "before": before, "after": after}


def _height(update):
    return int.from_bytes(update[0:2], "little")


class ShapeHeightTests(unittest.TestCase):
    def test_delete_top_lowers_and_delete_non_top_leaves_height(self):
        records = _fixture({0, 3})
        key = make_chunk_key(0, 0, None, b"+")
        lowered = prepare_height_updates(records, [_change(3, SLAB, AIR)], _state_from_palette)
        self.assertEqual(_height(lowered[key]), 65)
        self.assertEqual(lowered[key][512:], b"biomes-unchanged")
        self.assertEqual(prepare_height_updates(records, [_change(0, SLAB, AIR)], _state_from_palette), {})

    def test_delete_last_block_sets_empty_column_height_zero(self):
        records = _fixture({0})
        key = make_chunk_key(0, 0, None, b"+")
        update = prepare_height_updates(records, [_change(0, SLAB, AIR)], _state_from_palette)
        self.assertEqual(_height(update[key]), 0)
        self.assertEqual(update[key][2:], records[key][2:])

    def test_multiple_edits_same_column_are_overlaid_before_rescan(self):
        records = _fixture({0, 3})
        key = make_chunk_key(0, 0, None, b"+")
        changes = [_change(3, SLAB, AIR), _change(5, AIR, SLAB), _change(0, SLAB, AIR)]
        update = prepare_height_updates(records, changes, _state_from_palette)
        self.assertEqual(_height(update[key]), 70)
        self.assertEqual(update[key][512:], b"biomes-unchanged")


if __name__ == "__main__":
    unittest.main()
