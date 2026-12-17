from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, LongTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_omitted_creation import creation_air_tag
from core.plugin_world_export import PluginWorldExportError, _tag_bytes
from tests.plugin_host.connection_fixtures import add_known_air_neighbors, topology_box


FIXTURE_BOX = topology_box(((0, 0, 0), (16, 16, 16)))


def _palette(name: str, version: int = 1) -> NamedTag:
    return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": IntTag(version)}))


def _palette_with_version_tag(name: str, version_tag: object) -> NamedTag:
    return NamedTag(CompoundTag({"name": StringTag(name), "states": CompoundTag(), "version": version_tag}))


def _state(tag: NamedTag) -> dict[str, object]:
    root = tag.compound
    return {"name": root.get_string("name").py_str, "states": {}, "version": root["version"].py_int}


def _key(state: dict[str, object]) -> str:
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


class _FakeDB:
    def __init__(self, records: dict[bytes, bytes]) -> None:
        self.records = records

    def iterate(self):
        return iter(self.records.items())

    def put_batch(self, updates: dict[bytes, bytes]) -> None:
        self.records.update(updates)

    def close(self) -> None:
        pass


class _CorruptingDB(_FakeDB):
    def __init__(self, records: dict[bytes, bytes], extra: bytes) -> None:
        super().__init__(records)
        self.extra = extra

    def put_batch(self, updates: dict[bytes, bytes]) -> None:
        super().put_batch(updates)
        self.records[self.extra] = b"unexpected"


class AdditionExportTests(unittest.TestCase):
    def _records(self) -> tuple[dict[bytes, bytes], bytes]:
        target = make_chunk_key(0, 0, None, b"/" + struct.pack("b", 0))
        source = make_chunk_key(1, 0, None, b"/" + struct.pack("b", 0))
        target_palette = [_palette("minecraft:air") for _ in range(16)]
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, target_palette)])),
            source: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:smooth_stone")])])),
            make_chunk_key(0, 0, None, b"+"): b"\0" * 512 + b"biomes-unchanged",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, target_palette[0], [(0, 0, 0)])
        return records, target

    @staticmethod
    def _change(after: str = "minecraft:smooth_stone") -> dict[str, object]:
        return {
            "pos": [0, 0, 0],
            "before": {"name": "minecraft:air", "states": {}, "version": 1},
            "after": {"name": after, "states": {}, "version": 1},
        }

    def test_large_patch_crosses_subchunk_boundary_and_reads_back(self):
        records, target = self._records()
        upper = make_chunk_key(0, 0, None, b"/\x01")
        air = _palette("minecraft:air")
        records[upper] = encode_subchunk(SubchunkData(9, 1, [BlockStorage(1, [0] * 4096, [air])]))
        add_known_air_neighbors(records, air, [(0, 16, 0)])
        changes = [dict(self._change(), pos=[x, y, z])
                   for x in range(16) for y in range(32) for z in range(16)]
        box = ((-1, 0, -1), (17, 32, 17))
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ):
            result = apply_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, box)
        self.assertTrue(result["independent_reopen_readback"])
        for cy, key in enumerate((target, upper)):
            storage = parse_subchunk(records[key], cy).storages[0]
            self.assertEqual({_state(storage.palette[i])["name"] for i in set(storage.indices)},
                             {"minecraft:smooth_stone"})

    def test_appends_sampled_tag_and_grows_palette_width(self) -> None:
        records, target = self._records()
        old = parse_subchunk(records[target], 0)
        old_tags = [_tag_bytes(tag) for tag in old.storages[0].palette]
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
        ):
            world = Path(temporary)
            report = assess_addition_patch(world, "minecraft:overworld", [self._change()], _state, _key, FIXTURE_BOX)
            result = apply_addition_patch(world, "minecraft:overworld", [self._change()], _state, _key, FIXTURE_BOX)
        self.assertTrue(report["eligible"])
        self.assertTrue(result["height_updates_exact"])
        updated = parse_subchunk(records[target], 0)
        self.assertEqual(len(updated.storages[0].palette), 17)
        self.assertEqual(records[target][3] >> 1, 5)
        self.assertEqual([_tag_bytes(tag) for tag in updated.storages[0].palette[:16]], old_tags)
        self.assertEqual(_state(updated.storages[0].palette[updated.storages[0].indices[0]])["name"], "minecraft:smooth_stone")
        self.assertEqual(records[make_chunk_key(0, 0, None, b"+")][512:], b"biomes-unchanged")

    def test_rejects_non_air_unsampled_entities_and_extra_layers(self) -> None:
        records, target = self._records()
        non_air = self._change()
        non_air["before"] = {"name": "minecraft:stone", "states": {}, "version": 1}
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [non_air], _state, _key, FIXTURE_BOX)
        self.assertEqual(report["errors"][0]["code"], "BEFORE_MISMATCH")

        records, target = self._records()
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [self._change("minecraft:sea_lantern")], _state, _key, FIXTURE_BOX)
        self.assertEqual(report["errors"][0]["code"], "CUBE_TEMPLATE_UNAVAILABLE")

        records, target = self._records()
        records[make_chunk_key(0, 0, None, b"1")] = b"entity"
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [self._change()], _state, _key, FIXTURE_BOX)
        self.assertEqual(report["errors"][0]["code"], "BLOCK_ENTITY_CHUNK")

        records, target = self._records()
        base = parse_subchunk(records[target], 0).storages[0]
        records[target] = encode_subchunk(SubchunkData(9, 0, [base, BlockStorage(1, [0] * 4096, [_palette("minecraft:water")])]))
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [self._change()], _state, _key, FIXTURE_BOX)
        self.assertEqual(report["errors"][0]["code"], "UNSUPPORTED_SUBCHUNK_SHAPE")

    def test_readback_rejects_unrelated_logical_record_change(self) -> None:
        records, _target = self._records()
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_CorruptingDB(records, b"unexpected")
        ):
            with self.assertRaises(PluginWorldExportError):
                apply_addition_patch(Path(temporary), "minecraft:overworld", [self._change()], _state, _key, FIXTURE_BOX)

    def test_palette_growth_from_three_to_nine_uses_four_bits(self) -> None:
        target = make_chunk_key(0, 0, None, b"/\0")
        names = ["minecraft:smooth_stone", "minecraft:sandstone", "minecraft:white_concrete",
                 "minecraft:light_blue_stained_glass", "minecraft:black_terracotta", "minecraft:sea_lantern"]
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:air")] * 3)])),
            make_chunk_key(0, 0, None, b"+"): b"\0" * 512 + b"biomes",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        for index, name in enumerate(names, 1):
            records[make_chunk_key(index, 0, None, b"/\0")] = encode_subchunk(
                SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette(name)])])
            )
        changes = [{"pos": [index, 0, 0], "before": {"name": "minecraft:air", "states": {}, "version": 1},
                    "after": {"name": name, "states": {}, "version": 1}} for index, name in enumerate(names)]
        add_known_air_neighbors(records, _palette("minecraft:air"), [(index, 0, 0) for index in range(len(names))])
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            apply_addition_patch(Path(temporary), "minecraft:overworld", changes, _state, _key, FIXTURE_BOX)
        updated = parse_subchunk(records[target], 0)
        self.assertEqual(len(updated.storages[0].palette), 9)
        self.assertEqual(records[target][3] >> 1, 4)

    def test_requested_canonical_state_with_two_raw_nbt_encodings_is_rejected(self) -> None:
        records, _target = self._records()
        records[make_chunk_key(2, 0, None, b"/\0")] = encode_subchunk(SubchunkData(
            9, 0, [BlockStorage(1, [0] * 4096, [_palette_with_version_tag("minecraft:smooth_stone", LongTag(1))])]
        ))
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [self._change()], _state, _key, FIXTURE_BOX)
        self.assertEqual(report["errors"][0]["code"], "AMBIGUOUS_SAMPLED_CUBE_NBT")

    def test_creates_height_proven_omitted_layer_from_unused_local_air_template(self) -> None:
        existing = make_chunk_key(0, 0, None, b"/\0")
        created = make_chunk_key(0, 0, None, b"/\1")
        indices = [1] * 4096
        heights = (80).to_bytes(2, "little") * 256
        records = {
            existing: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, [_palette("minecraft:air"), _palette("minecraft:stone")])])),
            make_chunk_key(1, 0, None, b"/\0"): encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:smooth_stone")])])),
            make_chunk_key(0, 0, None, b"+"): heights + b"biomes",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, _palette("minecraft:air"), [(0, 16, 0)])
        change = {"pos": [0, 16, 0], "before": {"name": "minecraft:air", "states": {}, "version": 1},
                  "after": {"name": "minecraft:smooth_stone", "states": {}, "version": 1}}
        self.assertEqual(_state(creation_air_tag(records, 0, 1, 0, _state))["name"], "minecraft:air")
        with tempfile.TemporaryDirectory() as temporary, patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
            report = assess_addition_patch(Path(temporary), "minecraft:overworld", [change], _state, _key, ((-1, 0, -1), (17, 32, 17)))
            result = apply_addition_patch(Path(temporary), "minecraft:overworld", [change], _state, _key, ((-1, 0, -1), (17, 32, 17)))
        self.assertTrue(report["eligible"])
        self.assertEqual(report["policy"]["id"], "g2-omitted-air-subchunk-creation/v1")
        self.assertEqual(result["created_subchunk_keys"], [created.hex()])
        output = parse_subchunk(records[created], 1).storages[0]
        self.assertEqual(_state(output.palette[output.indices[0]])["name"], "minecraft:smooth_stone")
        self.assertEqual(_state(output.palette[output.indices[1]])["name"], "minecraft:air")

    def test_omitted_creation_refuses_unproven_height(self) -> None:
        records = {
            make_chunk_key(0, 0, None, b"/\0"): encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [_palette("minecraft:air")])])),
            make_chunk_key(0, 0, None, b"+"): b"\0" * 512 + b"biomes",
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        records[make_chunk_key(0, 0, None, b"+")] = (1).to_bytes(2, "little") * 256 + b"biomes"
        with self.assertRaises(PluginWorldExportError):
            creation_air_tag(records, 0, 1, 0, _state)


if __name__ == "__main__":
    unittest.main()
