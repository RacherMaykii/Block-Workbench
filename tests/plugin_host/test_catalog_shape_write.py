from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ShortTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_addition_export import apply_addition_patch, assess_addition_patch
from core.plugin_shape_catalog import PREVIEW_DOUBLE_SLABS, WRITABLE_SLABS, WRITABLE_STAIRS
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.connection_fixtures import add_known_air_neighbors
from tests.plugin_host.test_shape_edit import BOX, HALF, _change, _heights, _key, _state, _tag


def _position(index: int) -> tuple[int, int, int]:
    return index // 256, index % 16, index // 16 % 16


class CatalogShapeWriteTests(unittest.TestCase):
    def _records_and_changes(self):
        air = _tag("minecraft:air")
        palette = [air]
        indices = [0] * 4096
        changes = []
        expected = []
        names = [(name, "slab") for name in sorted(WRITABLE_SLABS)]
        names.extend((name, "stairs") for name in sorted(WRITABLE_STAIRS))
        for offset, (name, kind) in enumerate(names):
            if kind == "slab":
                before_states = {HALF: "bottom"}
                after_states = {HALF: "top"}
                expected_aux = 1
            else:
                before_states = {"upside_down_bit": 0, "weirdo_direction": 0}
                after_states = {"upside_down_bit": 1, "weirdo_direction": 3}
                expected_aux = 7
            palette.append(_tag(name, before_states, val=0))
            indices[offset] = len(palette) - 1
            target_index = 256 + offset
            before = _state(air)
            after = {"name": name, "states": after_states, "version": 1}
            changes.append(_change(_position(target_index), before, after))
            expected.append((target_index, after, expected_aux))
        target = make_chunk_key(0, 0, None, b"/\0")
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, palette)])),
            make_chunk_key(0, 0, None, b"+"): _heights(indices, palette),
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        add_known_air_neighbors(records, air, [_position(target_index) for target_index, _after, _aux in expected])
        return records, target, changes, expected

    def test_every_write_candidate_derives_raw_nbt_and_reads_back(self):
        records, target, changes, expected = self._records_and_changes()
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            report = apply_addition_patch(
                Path(temporary), "minecraft:overworld", changes, _state, _key, BOX,
            )
        self.assertTrue(report["independent_reopen_readback"])
        self.assertTrue(report["only_declared_subchunk_and_height_keys_changed"])
        storage = parse_subchunk(records[target], 0).storages[0]
        for target_index, expected_state, expected_aux in expected:
            tag = storage.palette[storage.indices[target_index]]
            self.assertEqual(_state(tag), expected_state)
            self.assertIsInstance(tag.compound["val"], ShortTag)
            self.assertEqual(tag.compound["val"].py_int, expected_aux)

    def test_unsampled_candidate_and_preview_only_double_are_rejected(self):
        records, _target, _changes, _expected = self._records_and_changes()
        for key in list(records):
            if key.endswith(b"/\0"):
                air = _tag("minecraft:air")
                records[key] = encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, [0] * 4096, [air])]))
                records[make_chunk_key(0, 0, None, b"+")] = _heights([0] * 4096, [air])
                break
        air_state = {"name": "minecraft:air", "states": {}, "version": 1}
        slab = {"name": sorted(WRITABLE_SLABS)[0], "states": {HALF: "bottom"}, "version": 1}
        double = {"name": sorted(PREVIEW_DOUBLE_SLABS)[0], "states": {}, "version": 1}
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            unsampled = assess_addition_patch(
                Path(temporary), "minecraft:overworld", [_change((0, 0, 0), air_state, slab)], _state, _key, BOX,
            )
            preview_only = assess_addition_patch(
                Path(temporary), "minecraft:overworld", [_change((0, 0, 0), air_state, double)], _state, _key, BOX,
            )
        self.assertEqual(unsampled["errors"][0]["code"], "REGION_SHAPE_TEMPLATE_NOT_SAMPLED")
        self.assertEqual(preview_only["errors"][0]["code"], "UNPROVEN_BLOCK_TRANSITION")


if __name__ == "__main__":
    unittest.main()
