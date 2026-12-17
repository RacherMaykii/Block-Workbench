import unittest

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_addition_height import prepare_height_updates
from core.plugin_api import _state_from_palette
from core.plugin_world_export import PluginWorldExportError


class AdditionHeightTests(unittest.TestCase):
    def fixture(self, cy=0):
        def tag(name):
            return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": IntTag(1)}))
        indices = [0] * 4096
        indices[2 * 256 + 5 * 16 + 3] = 1
        heights = bytearray(512)
        column = 5 * 16 + 2
        heights[column * 2:column * 2 + 2] = (cy * 16 + 3 + 65).to_bytes(2, "little")
        key = make_chunk_key(-2, -1, None, b"+")
        records = {
            key: bytes(heights) + b"biome-bytes-unchanged",
            make_chunk_key(-2, -1, None, b","): b"\x29",
            make_chunk_key(-2, -1, None, b"6"): b"\x02\0\0\0",
            make_chunk_key(-2, -1, None, b"/" + bytes([cy & 255])):
                encode_subchunk(SubchunkData(9, cy, [BlockStorage(0, indices, [tag("minecraft:air"), tag("minecraft:stone")])])),
        }
        change = {"pos": [-30, cy * 16 + 7, -11], "before": {"name": "minecraft:air"}}
        return records, key, column, change

    def test_z_major_negative_height_and_unchanged_biomes(self):
        for cy in (0, -2):
            records, key, column, change = self.fixture(cy)
            result = prepare_height_updates(records, [change], _state_from_palette)[key]
            self.assertEqual(int.from_bytes(result[column * 2:column * 2 + 2], "little"), cy * 16 + 7 + 65)
            self.assertEqual(result[:column * 2], records[key][:column * 2])
            self.assertEqual(result[column * 2 + 2:], records[key][column * 2 + 2:])

    def test_height_mismatch_and_missing_data_refused(self):
        for missing in (False, True):
            records, key, _, change = self.fixture()
            if missing:
                del records[key]
            else:
                records[key] = b"\x10\x00" + records[key][2:]
            with self.assertRaises(PluginWorldExportError):
                prepare_height_updates(records, [change], _state_from_palette)

    def test_addition_below_existing_top_has_no_height_write(self):
        records, _, _, change = self.fixture()
        change["pos"][1] = 1
        self.assertEqual(prepare_height_updates(records, [change], _state_from_palette), {})
