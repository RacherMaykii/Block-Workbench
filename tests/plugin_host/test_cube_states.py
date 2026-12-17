from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ShortTag, StringTag
from core.plugin_block_templates import load_template_catalog
from core.plugin_cube_states import (
    COLORS,
    CUBE_BLOCKS,
    PILLAR_AXIS,
    cube_raw_state_error,
    cube_state_error,
)
from tests.plugin_host.test_template_api import level_bytes


VERSION = 18168865


def _state(name: str, states=None):
    return {"name": name, "states": states or {}, "version": VERSION}


def _root(name: str, states=None):
    return CompoundTag({
        "name": StringTag(name),
        "states": CompoundTag(states or {}),
        "version": IntTag(VERSION),
    })


class CubeStateTests(unittest.TestCase):
    def test_catalog_is_explicit_and_contains_requested_families(self):
        self.assertEqual(len(CUBE_BLOCKS), 249)
        for color in COLORS:
            for suffix in ("concrete", "terracotta", "wool", "stained_glass"):
                self.assertIn(f"minecraft:{color}_{suffix}", CUBE_BLOCKS)
        for name in (
            "glass", "oak_planks", "oak_log", "stripped_oak_wood", "brick_block",
            "stone_bricks", "smooth_quartz", "quartz_block", "sea_lantern",
        ):
            self.assertIn(f"minecraft:{name}", CUBE_BLOCKS)
        self.assertNotIn("minecraft:invented_blue_concrete", CUBE_BLOCKS)
        self.assertNotIn("minecraft:concrete_powder", CUBE_BLOCKS)
        self.assertNotIn("minecraft:bedrock", CUBE_BLOCKS)

    def test_empty_and_pillar_schemas_are_exact(self):
        self.assertIsNone(cube_state_error(_state("minecraft:blue_concrete")))
        self.assertEqual(cube_state_error(_state("minecraft:blue_concrete", {"extra": 0}))[0],
                         "CUBE_STATE_KEYS_UNSUPPORTED")
        for axis in ("x", "y", "z"):
            self.assertIsNone(cube_state_error(_state("minecraft:spruce_log", {PILLAR_AXIS: axis})))
        for invalid in ("north", 1, True, None):
            self.assertEqual(cube_state_error(
                _state("minecraft:spruce_log", {PILLAR_AXIS: invalid})
            )[0], "CUBE_STATE_KEYS_UNSUPPORTED")
        self.assertEqual(cube_state_error(_state("minecraft:fake_planks"))[0], "CUBE_BLOCK_UNSUPPORTED")

    def test_json_state_top_level_and_version_are_strict(self):
        bad = _state("minecraft:stone")
        bad["annotation"] = "trusted"
        self.assertEqual(cube_state_error(bad)[0], "CUBE_STATE_SCHEMA_UNSUPPORTED")
        self.assertEqual(cube_state_error({**_state("minecraft:stone"), "version": True})[0],
                         "CUBE_STATE_SCHEMA_UNSUPPORTED")

    def test_raw_nbt_requires_exact_root_and_tag_classes(self):
        root = _root("minecraft:spruce_log", {PILLAR_AXIS: StringTag("x")})
        self.assertIsNone(cube_raw_state_error(root))
        legacy = _root("minecraft:stone")
        legacy["val"] = ShortTag(0)
        self.assertIsNone(cube_raw_state_error(legacy))
        legacy["version"] = IntTag(1)
        self.assertEqual(cube_raw_state_error(legacy)[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        older_dirt = _root("minecraft:dirt")
        older_dirt["version"], older_dirt["val"] = IntTag(18163713), ShortTag(0)
        self.assertEqual(cube_raw_state_error(older_dirt)[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        unproven_dirt = _root("minecraft:dirt")
        unproven_dirt["version"], unproven_dirt["val"] = IntTag(18153475), ShortTag(0)
        self.assertEqual(cube_raw_state_error(unproven_dirt)[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        for bad_val in (ShortTag(1), IntTag(0)):
            invalid = _root("minecraft:stone")
            invalid["val"] = bad_val
            self.assertEqual(cube_raw_state_error(invalid)[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        non_g0 = _root("minecraft:white_concrete")
        non_g0["val"] = ShortTag(0)
        self.assertEqual(cube_raw_state_error(non_g0)[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        old_stateful_dirt = _root("minecraft:dirt", {"dirt_type": StringTag("normal")})
        old_stateful_dirt["version"], old_stateful_dirt["val"] = IntTag(18153475), ShortTag(0)
        self.assertEqual(cube_raw_state_error(old_stateful_dirt)[0], "CUBE_RAW_LEGACY_VAL_UNSUPPORTED")
        wrong_axis = _root("minecraft:spruce_log", {PILLAR_AXIS: IntTag(0)})
        self.assertEqual(cube_raw_state_error(wrong_axis)[0], "CUBE_STATE_KEYS_UNSUPPORTED")
        wrong_version = _root("minecraft:stone")
        wrong_version["version"] = ByteTag(1)
        self.assertEqual(cube_raw_state_error(wrong_version)[0], "CUBE_RAW_TAG_TYPE_UNSUPPORTED")

    def test_bundled_profile_covers_every_cube_with_only_declared_schemas(self):
        with tempfile.TemporaryDirectory() as temporary:
            world = Path(temporary)
            (world / "level.dat").write_bytes(level_bytes())
            catalog = load_template_catalog(world)
        states = [state for state in catalog.states if state["name"] in CUBE_BLOCKS]
        self.assertEqual({state["name"] for state in states}, CUBE_BLOCKS)
        self.assertEqual(len(states), 349)
        self.assertTrue(all(cube_state_error(state) is None for state in states))
        for state in states:
            key = __import__("json").dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            self.assertIsNone(cube_raw_state_error(catalog.tags[key].compound))


if __name__ == "__main__":
    unittest.main()
