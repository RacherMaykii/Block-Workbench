from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from core.constants import VANILLA_ASSETS
from core.plugin_materials import BlockMaterialResolver
from core.plugin_shape_catalog import (
    CATALOG_EVIDENCE,
    PREVIEW_DOUBLE_SLABS,
    SHAPE_CATALOG,
    WRITABLE_SLABS,
    WRITABLE_STAIRS,
    shape_catalog_info,
    shape_spec,
)
from core.plugin_slab_states import slab_state_error
from core.plugin_stair_states import stair_state_error


class ShapeCatalogTests(unittest.TestCase):
    def test_snapshot_counts_evidence_and_explicit_names(self):
        digest = hashlib.sha256((VANILLA_ASSETS / "terrain_texture.json").read_bytes()).hexdigest()
        self.assertEqual(digest, CATALOG_EVIDENCE["terrain_sha256"])
        self.assertEqual((len(SHAPE_CATALOG), len(WRITABLE_SLABS), len(WRITABLE_STAIRS), len(PREVIEW_DOUBLE_SLABS)),
                         (278, 61, 59, 61))
        self.assertIsNone(shape_spec("minecraft:invented_slab"))
        self.assertIsNone(shape_spec("minecraft:invented_stairs"))
        self.assertTrue(WRITABLE_SLABS.isdisjoint(PREVIEW_DOUBLE_SLABS))
        self.assertTrue(WRITABLE_STAIRS.isdisjoint(PREVIEW_DOUBLE_SLABS))
        info = shape_catalog_info()
        self.assertEqual(info["catalog_entries"], 278)
        self.assertEqual(info["writable_fence_gates"], 12)
        self.assertEqual(info["writable_glass_panes"], 17)
        self.assertEqual(info["writable_iron_bars"], 1)
        self.assertEqual(info["writable_trapdoors"], 21)
        self.assertEqual(info["writable_walls"], 32)
        self.assertEqual(info["writable_fences"], 13)
        self.assertEqual(info["preview_legacy_fences"], 1)
        self.assertEqual(info["evidence"]["blocks_json_sha256"],
                         "59267aa7553d7fea1ba2bccf46b540ba72d54ba8a0c2e18733cfb8bbbf1682cf")
        self.assertEqual(info["compatibility"][0]["block_name"], "minecraft:cobblestone_stairs")
        self.assertTrue(any("corner" in row["candidate"] for row in info["limitations"]))

    def test_every_catalog_texture_key_exists_in_bundled_index(self):
        text = (VANILLA_ASSETS / "terrain_texture.json").read_text(encoding="utf-8")
        terrain = json.loads("\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//")))["texture_data"]
        missing = {
            key for spec in SHAPE_CATALOG.values()
            for key in spec.face_keys.values() if key not in terrain
        }
        self.assertEqual(missing, set())

    def test_all_catalog_materials_resolve_and_known_animated_strip_is_explicit(self):
        approximate = set()
        with tempfile.TemporaryDirectory() as temporary:
            resolver = BlockMaterialResolver(Path(temporary))
            for name, spec in SHAPE_CATALOG.items():
                states = ({"minecraft:vertical_half": "bottom"} if spec.kind == "slab" else
                          {**{'wall_connection_type_' + side: 'none' for side in ('north', 'east', 'south', 'west')},
                           'wall_post_bit': 1} if spec.kind == 'wall' else
                          {"direction": 0, "open_bit": 0, "upside_down_bit": 0} if spec.kind == "trapdoor" else
                          {"direction": 0, "open_bit": 0, "in_wall_bit": 0} if spec.kind == "gate" else
                          {"upside_down_bit": 0, "weirdo_direction": 0} if spec.kind == "stairs" else {})
                result = resolver.get({"name": name, "states": states, "version": 0})
                self.assertFalse(result["missing"], name)
                self.assertEqual(set(result["faces"]), {"up", "down", "north", "south", "east", "west"})
                if result["approximate"]:
                    approximate.add(name)
        self.assertEqual(approximate, {
            "minecraft:prismarine_slab", "minecraft:prismarine_double_slab", "minecraft:prismarine_stairs",
            "minecraft:prismarine_wall", "minecraft:fence",
        })

    def test_face_regressions_double_preview_and_corner_fail_closed(self):
        smooth = shape_spec("minecraft:smooth_stone_slab")
        self.assertEqual((smooth.up, smooth.down, smooth.side),
                         ("smooth_stone_slab_top", "smooth_stone_slab_bottom", "smooth_stone_slab_side"))
        quartz = shape_spec("minecraft:quartz_stairs")
        self.assertEqual((quartz.up, quartz.down, quartz.side),
                         ("stair_quartz_block_top", "stair_quartz_block_bottom", "stair_quartz_block_side"))
        blackstone = shape_spec("minecraft:blackstone_stairs")
        self.assertEqual((blackstone.up, blackstone.down, blackstone.side),
                         ("blackstone_top", "blackstone_top", "blackstone"))
        legacy_stone = shape_spec("minecraft:stone_stairs")
        normal_stone = shape_spec("minecraft:normal_stone_stairs")
        self.assertEqual({legacy_stone.up, legacy_stone.down, legacy_stone.side}, {"cobblestone"})
        self.assertEqual({normal_stone.up, normal_stone.down, normal_stone.side}, {"flattened_stone"})
        self.assertIsNone(shape_spec("minecraft:end_stone_brick_stairs"))
        end_stairs = shape_spec("minecraft:end_brick_stairs")
        self.assertEqual({end_stairs.up, end_stairs.down, end_stairs.side}, {"end_bricks"})
        self.assertFalse(shape_spec("minecraft:oak_double_slab").write_candidate)
        corner = {"name": "minecraft:oak_stairs", "version": 0,
                  "states": {"upside_down_bit": 0, "weirdo_direction": 0, "minecraft:corner": "none"}}
        self.assertEqual(stair_state_error(corner)[0], "UNPROVEN_STAIR_STATE")
        valid_slab = {"name": "minecraft:mangrove_slab", "version": 0,
                      "states": {"minecraft:vertical_half": "top"}}
        self.assertIsNone(slab_state_error(valid_slab))

    def test_wall_material_cache_does_not_share_mutable_connection_arms(self):
        states = {'wall_connection_type_' + side: 'none' for side in ('north', 'east', 'south', 'west')}
        state = {'name': 'minecraft:cobblestone_wall', 'states': {**states, 'wall_post_bit': 1}, 'version': 1}
        with tempfile.TemporaryDirectory() as temporary:
            resolver = BlockMaterialResolver(Path(temporary))
            first = resolver.get(state)
            first['shape']['arms']['east'] = 'tall'
            self.assertEqual(resolver.get(state)['shape']['arms']['east'], 'none')


if __name__ == "__main__":
    unittest.main()
