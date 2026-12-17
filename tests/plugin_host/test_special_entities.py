from unittest import TestCase
from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, IntTag
from core.block_editor import BlockStorage, encode_subchunk, parse_subchunk
from core.plugin_entity_protection import entity_protection
from core.plugin_special_entities import SPECIAL_BLOCKS
from tests.plugin_host.test_garden_entities import record, BOX, DIM, palette


def scene(records, box=BOX):
    return entity_protection(records, DIM, box, explain=True)


def bed(x, direction, head):
    records = record(x//16, x, "Bed", "bed")
    key = make_chunk_key(x//16, 0, None, b"/\0")
    sub = parse_subchunk(records[key], 0)
    fields = sub.storages[0].palette[1].compound["states"]
    fields.clear()
    fields.update(direction=IntTag(direction), head_piece_bit=ByteTag(head))
    records[key] = encode_subchunk(sub)
    return records


class SpecialEntities(TestCase):
    def test_catalog_positive_negative_and_neighbors(self):
        for kind, blocks in SPECIAL_BLOCKS.items():
            if kind == "bed":
                continue
            for block in blocks:
                with self.subTest(block=block):
                    result = scene(record(0, 5, kind, block[10:]))
                    self.assertEqual(result["locked_chunks"], [])
                    self.assertEqual(result["sources"][0]["kind"], kind)
                    self.assertEqual(len(result["positions"]), 7)
                    self.assertIn([5, 5, 5], result["positions"])
            mismatch = scene(record(0, 5, kind, "stone"))
            self.assertIn([0, 0], mismatch["locked_chunks"])
            self.assertNotIn("sources", mismatch["locks"][0])

    def test_edge_protection_not_whole_border(self):
        box = ((16, 0, 0), (32, 16, 16))
        for kind, block in (("DaylightDetector", "daylight_detector_inverted"),
                            ("Beehive", "bee_nest")):
            result = scene(record(0, 15, kind, block), box)
            self.assertEqual(result["positions"], [[16, 5, 5]])
            self.assertEqual(result["sources"][0]["pos"], [15, 5, 5])
            self.assertEqual(scene(record(0, 14, kind, block), box)["positions"], [])

    def test_bed_pair_and_missing_or_inconsistent_partner(self):
        foot = bed(15, 3, 0)
        pair = scene(foot | bed(16, 3, 1))
        self.assertFalse(pair["locked_chunks"])
        self.assertEqual(len(pair["positions"]), 12)
        self.assertEqual(len(pair["sources"]), 2)
        for other in ({}, bed(16, 1, 1), bed(16, 3, 0), record(1, 16, "Bed", "bed")):
            self.assertIn([0, 0], scene(foot | other)["locked_chunks"])

    def test_unknown_and_linked_behavior_remain_locked(self):
        for kind, block in (("SecretTestName", "stone"), ("PistonArm", "piston"),
                            ("CommandBlock", "command_block")):
            result = scene(record(0, 5, kind, block))
            self.assertIn([0, 0], result["locked_chunks"])
            self.assertIn([16, 9, 5], result["positions"])
            self.assertNotIn("SecretTestName", str(result["locks"]))
            self.assertTrue(result["locks"][0]["reason"])
            self.assertFalse(scene(record(0, 5, kind, block), ((16, 0, 16), (32, 8, 32)))["locks"])

    def test_extra_storage_is_only_ignored_if_empty(self):
        for name in ("air", "water"):
            records = record(0, 6, "Beehive", "beehive")
            key = make_chunk_key(0, 0, None, b"/\0")
            sub = parse_subchunk(records[key], 0)
            sub.storages.append(BlockStorage(1, [0]*4096, [palette("minecraft:" + name)]))
            records[key] = encode_subchunk(sub)
            self.assertEqual(bool(scene(records)["locked_chunks"]), name != "air")
