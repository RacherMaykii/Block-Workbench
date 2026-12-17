"""End-to-end host contract for materials absent from the entire world."""
import copy
import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, ListTag, NamedTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk, parse_subchunk
from core.plugin_api import PluginHostAPI, _canonical_state, _state_from_palette
from core.plugin_addition_export import apply_addition_patch
from core.plugin_block_templates import load_template_catalog
from core.plugin_world_export import _tag_bytes
from tests.plugin_host.test_addition_export import _FakeDB, _palette
from tests.plugin_host.test_shape_api import _Info, _Session


VERSION = 18168865
AIR = {"name": "minecraft:air", "states": {}, "version": VERSION}
REGION = {"min": [0, 0, 0], "max": [16, 16, 16]}
BOX = ((0, 0, 0), (16, 16, 16))
NAMES = ("oak_slab", "oak_stairs", "trapdoor", "brick_wall", "oak_fence",
         "glass_pane", "fence_gate", "white_concrete")


def level_bytes(version=(1, 21, 90, 0, 0)):
    tag = NamedTag(CompoundTag({
        "lastOpenedWithVersion": ListTag([IntTag(v) for v in version], 3),
        "StorageVersion": IntTag(10),
    }))
    buffer = io.BytesIO()
    tag.save_to(buffer)
    body = buffer.getvalue()
    return struct.pack("<II", 10, len(body)) + body


def setup_api(root, version=(1, 21, 90, 0, 0)):
    original, working = root / "original", root / "working"
    for world in (original, working):
        (world / "db").mkdir(parents=True)
        (world / "db/CURRENT").write_bytes(b"current")
        (world / "level.dat").write_bytes(level_bytes(version))
    session = _Session(_Info(original, working))
    api = PluginHostAPI(root / "data", session_provider=lambda: session)
    baseline = api.create_baseline("no_material_samples")["baseline_id"]
    return api, baseline, working


def empty_records():
    indices = [0] * 4096
    for x in range(16):
        for z in range(16):
            indices[x * 256 + z * 16] = 1
    key = make_chunk_key(0, 0, None, b"/\0")
    return {
        key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, [
            _palette("minecraft:air", VERSION), _palette("minecraft:stone", VERSION),
        ])])),
        make_chunk_key(0, 0, None, b"+"): (65).to_bytes(2, "little") * 256 + b"biomes",
        make_chunk_key(0, 0, None, b","): b")",
        make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
    }, key


def changes_from(states):
    changes = []
    for i, name in enumerate(NAMES):
        candidates = [s for s in states if s["name"] == "minecraft:" + name]
        if name == "brick_wall":
            candidates = [s for s in candidates if s["states"]["wall_post_bit"] == 1
                          and all(s["states"]["wall_connection_type_" + d] == "none"
                                  for d in ("north", "south", "east", "west"))]
        changes.append({"pos": [2 + (i % 4) * 3, 2, 2 + (i // 4) * 5],
                        "before": copy.deepcopy(AIR), "after": candidates[0]})
    return changes


class TemplateApiTests(unittest.TestCase):
    def test_absent_materials_validate_export_and_exact_raw_readback(self):
        records, key = empty_records()
        self.assertEqual({t.compound["name"].py_str for t in parse_subchunk(records[key], 0).storages[0].palette},
                         {"minecraft:air", "minecraft:stone"})
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline, world = setup_api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)), patch(
                "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
            ):
                scene = api.read_region_preview(baseline, REGION)
                self.assertTrue(scene["template_info"]["supported"])
                self.assertFalse(scene["derived_states"])
                changes = changes_from(scene["template_states"])
                self.assertTrue(api.validate_patch(baseline, REGION, changes)["valid"])
                result = api.validate_export_patch(baseline, REGION, changes)
                self.assertTrue(result["eligible"], result)
                self.assertEqual(result["policy"]["id"], "g6-versioned-block-state-templates/v1")
                self.assertEqual(result["policy"]["template_target_count"], len(NAMES))
                verified = apply_addition_patch(world, "minecraft:overworld", changes,
                                                _state_from_palette, _canonical_state, BOX)
            self.assertTrue(verified["independent_reopen_readback"])
            templates = load_template_catalog(world)
            storage = parse_subchunk(records[key], 0).storages[0]
            for change in changes:
                x, y, z = change["pos"]
                raw = storage.palette[storage.indices[x * 256 + z * 16 + y]]
                self.assertEqual(_state_from_palette(raw), change["after"])
                self.assertEqual(_tag_bytes(raw), _tag_bytes(templates.tags[_canonical_state(change["after"])]))

    def test_client_template_mutation_does_not_authorize_fabricated_state(self):
        records, _ = empty_records()
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline, _ = setup_api(Path(temporary))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                scene = api.read_region_preview(baseline, REGION)
                changes = changes_from(scene["template_states"])
                fake = {**changes[0]["after"], "version": VERSION + 1}
                scene["template_states"].append(fake)
                changes[0]["after"] = fake
                result = api.validate_patch(baseline, REGION, changes)
                self.assertIn("UNSAMPLED_AFTER_STATE", {e["code"] for e in result["errors"]})
                clean = api.read_region_preview(baseline, REGION)
                self.assertNotIn(fake, clean["template_states"])

    def test_12621_iron_chain_no_sample_and_cross_version_rejection(self):
        self._check_iron_chain((1, 26, 21, 1, 0), "bedrock-1.26.21.1", 975)

    def test_121130_iron_chain_no_sample_and_cross_version_rejection(self):
        self._check_iron_chain((1, 21, 130, 0, 0), "bedrock-1.21.130", 898)

    def _check_iron_chain(self, version, profile, protocol):
        records, key = empty_records()
        with tempfile.TemporaryDirectory() as tmp:
            api, baseline, world = setup_api(Path(tmp), version)
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)), patch(
                "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)
            ):
                scene = api.read_region_preview(baseline, REGION)
                self.assertEqual(scene["template_info"]["profile_id"], profile)
                self.assertEqual(scene["template_info"]["protocol_version"], protocol)
                self.assertEqual(len(scene["template_states"]), 6071)
                names = {s["name"] for s in scene["template_states"]}
                self.assertEqual(len(names), 509)
                self.assertNotIn("minecraft:chain", names)
                self.assertFalse(any("sulfur" in n or "cinnabar" in n for n in names))
                chain = next(s for s in scene["template_states"] if s["name"] == "minecraft:iron_chain"
                             and s["states"] == {"pillar_axis": "y"})
                lamp = next(s for s in scene["template_states"] if s["name"] == "minecraft:lantern"
                            and s["states"] == {"hanging": 1})
                changes = [{"pos": [4, 4, 4], "before": AIR, "after": chain},
                           {"pos": [4, 3, 4], "before": AIR, "after": lamp}]
                old = dict(changes[0], after=dict(chain, name="minecraft:chain"))
                self.assertFalse(api.validate_patch(baseline, REGION, [old])["valid"])
                self.assertTrue(api.validate_export_patch(baseline, REGION, changes)["eligible"])
                result = apply_addition_patch(world, "minecraft:overworld", changes,
                                              _state_from_palette, _canonical_state, BOX)
                self.assertTrue(result["independent_reopen_readback"])
                storage = parse_subchunk(records[key], 0).storages[0]
                self.assertEqual(_state_from_palette(storage.palette[storage.indices[4*256 + 4*16 + 4]]), chain)

    def test_patch_build_not_rounded_to_matching_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, version in enumerate(((1, 21, 130, 1, 0), (1, 21, 131, 0, 0),
                                         (1, 26, 21, 0, 0), (1, 26, 21, 1, 1), (1, 26, 20, 1, 0))):
                _, _, world = setup_api(root / str(i), version)
                self.assertEqual(load_template_catalog(world).info["reason"], "PROFILE_NOT_AVAILABLE")

    def test_unknown_game_version_cannot_borrow_profile_from_block_version(self):
        records, _ = empty_records()
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline, _ = setup_api(Path(temporary), (1, 21, 91, 0, 0))
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                scene = api.read_region_preview(baseline, REGION)
            self.assertFalse(scene["template_info"]["supported"])
            self.assertEqual(scene["template_states"], [])


if __name__ == "__main__":
    unittest.main()
