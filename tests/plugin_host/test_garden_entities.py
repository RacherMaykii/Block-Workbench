"""Regression coverage for small decorations and block-entity protection."""
from io import BytesIO
from unittest import TestCase

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, NamedTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_entity_protection import entity_protection
from core.plugin_world_export import _plan
from core.plugin_api import _canonical_state, _state_from_palette
from core.plugin_fixture_states import fixture_error, PLANTS, TORCHES
from tests.plugin_host.test_fixture_edits import state, check, AIR, STONE
from tests.plugin_host.test_entity_protection import palette

DIM = "minecraft:overworld"
BOX = ((0, 0, 0), (32, 16, 16))


def record(cx, x, kind="Chest", block="chest", pair=None, facing=2):
    entry = palette("minecraft:" + block)
    entry.compound["states"]["facing_direction"] = IntTag(facing)
    indices = [0] * 4096
    indices[(x % 16) * 256 + 5 * 16 + 5] = 1
    storage = BlockStorage(1, indices, [palette("minecraft:stone"), entry])
    raw = encode_subchunk(SubchunkData(9, 0, [storage]))
    root = CompoundTag({"id": StringTag(kind), "x": IntTag(x), "y": IntTag(5), "z": IntTag(5)})
    if pair:
        root.update(pairx=IntTag(pair[0]), pairz=IntTag(5), pairlead=ByteTag(pair[1]))
    buf = BytesIO()
    NamedTag(root).save_to(buf, compressed=False, little_endian=True)
    return {make_chunk_key(cx, 0, None, b"/\0"): raw, make_chunk_key(cx, 0, None, b"1"): buf.getvalue()}


class EntityTests(TestCase):
    def test_cross_chunk_pair_has_local_protection(self):
        records = record(0, 15, pair=(16, 1)) | record(1, 16, pair=(15, 0))
        result = entity_protection(records, DIM, BOX)
        self.assertFalse(result["locked_chunks"])
        self.assertEqual(len(result["positions"]), 12)
        self.assertIn([16, 6, 5], result["positions"])
        self.assertIn([14, 5, 5], result["positions"])
        self.assertNotIn([13, 5, 5], result["positions"])
        clipped = entity_protection(records, DIM, ((17, 5, 5), (18, 6, 6)))
        self.assertEqual(clipped, {"positions": [[17, 5, 5]], "locked_chunks": []})

    def test_broken_partner_facing_or_lead_cannot_unlock(self):
        first = record(0, 15, pair=(16, 1))
        for other in ({}, record(1, 16, pair=(15, 1)), record(1, 16, pair=(14, 0)),
                      record(1, 16, pair=(15, 0), facing=3),
                      record(1, 16, block="trapped_chest", pair=(15, 0)), record(1, 16)):
            result = entity_protection(first | other, DIM, BOX)
            self.assertIn([0, 0], result["locked_chunks"])

    def test_known_entity_must_match_actual_block(self):
        for kind, block in (("Sign", "wall_sign"), ("Sign", "darkoak_standing_sign"),
                            ("HangingSign", "oak_hanging_sign"), ("Furnace", "lit_furnace"),
                            ("BlastFurnace", "blast_furnace"), ("Smoker", "smoker"),
                            ("Barrel", "barrel"), ("FlowerPot", "flower_pot"),
                            ("DecoratedPot", "decorated_pot"), ("Banner", "wall_banner"),
                            ("GlowItemFrame", "glow_frame"), ("ItemFrame", "frame"),
                            ("ChiseledBookshelf", "chiseled_bookshelf"), ("Cauldron", "cauldron"),
                            ("SporeBlossom", "spore_blossom")):
            result = entity_protection(record(0, 5, kind, block), DIM, BOX)
            self.assertFalse(result["locked_chunks"], kind)
            self.assertEqual(len(result["positions"]), 7)
            wrong = entity_protection(record(0, 5, kind, "stone"), DIM, BOX)
            self.assertEqual(wrong["locked_chunks"], [[0, 0]])

    def test_unknown_entity_still_locks_chunk_and_border(self):
        result = entity_protection(record(0, 5, "CommandBlock", "command_block"), DIM, BOX)
        self.assertEqual(result["locked_chunks"], [[0, 0]])
        self.assertIn([16, 1, 4], result["positions"])


class GardenTests(TestCase):
    def test_old_palette_only_path_cannot_replace_soil_under_plant(self):
        indices = [0] * 4096
        indices[1] = 2
        tags = [palette("minecraft:" + name) for name in ("dirt", "stone", "poppy")]
        raw = encode_subchunk(SubchunkData(9, 0, [BlockStorage(2, indices, tags)]))
        records = {make_chunk_key(0, 0, None, b"/\0"): raw}
        changes = [{"pos": [0, 0, 0], "before": state("dirt"), "after": STONE}]
        errors, plans = _plan(records, DIM, changes, _state_from_palette, _canonical_state)
        self.assertEqual(errors[0]["code"], "PLANT_SOIL_REQUIRED")
        self.assertFalse(plans)

    def test_all_plants_on_final_soil(self):
        p, support = (2, 1, 2), (2, 0, 2)
        for name in PLANTS:
            plant = state(name.split(":")[1])
            self.assertFalse(check({}, {p: plant, support: state("grass_block")}))
            self.assertIn("PLANT_SOIL_REQUIRED", check({support: STONE}, {p: plant}))
            self.assertIn("PLANT_SOIL_REQUIRED", check({support: state("dirt"), p: plant}, {support: AIR}))
            self.assertFalse(check({support: state("dirt"), p: plant}, {support: AIR, p: AIR}))

    def test_floor_torches_and_moss_carpet_require_support(self):
        p, support = (2, 1, 2), (2, 0, 2)
        for name in TORCHES:
            self.assertIsNotNone(fixture_error(state(name.split(":")[1], torch_facing_direction="unknown")))
        for block in (state("torch", torch_facing_direction="top"),
                      state("soul_torch", torch_facing_direction="top"), state("moss_carpet")):
            self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({}, {p: block}))
            self.assertFalse(check({}, {p: block, support: STONE}))
            self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({support: STONE, p: block}, {support: AIR}))
