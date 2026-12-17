from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtGui import QImage

from core.constants import VANILLA_ASSETS
from core.plugin_api import PluginHostAPI, PluginHostAPIError
from core.plugin_materials import BlockMaterialResolver, FACES


def _state(name: str, states: dict | None = None) -> dict:
    return {"name": f"minecraft:{name}", "states": states or {}, "version": 0}


class BlockMaterialResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.data_root = Path(self.temporary.name)
        self.resolver = BlockMaterialResolver(self.data_root)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_candidate_cube_materials_resolve_all_faces(self) -> None:
        names = (
            "smooth_stone", "white_concrete", "black_terracotta",
            "light_blue_stained_glass", "sea_lantern", "stripped_oak_wood",
        )
        for name in names:
            with self.subTest(name=name):
                result = self.resolver.get(_state(name, {"pillar_axis": "y"} if name.endswith("_wood") else None))
                self.assertFalse(result["missing"])
                self.assertEqual(set(result["faces"]), set(FACES))
                for face in result["faces"].values():
                    self.assertTrue(Path(face["path"]).is_file())
                    self.assertEqual(Path(face["path"]).suffix.lower(), ".png")

    def test_grass_uses_distinct_faces_and_cached_tga(self) -> None:
        result = self.resolver.get(_state("grass_block"))
        self.assertFalse(result["missing"])
        self.assertTrue(result["approximate"])
        self.assertFalse(result["transparent"])
        self.assertNotEqual(result["faces"]["up"]["source"], result["faces"]["north"]["source"])
        self.assertNotEqual(result["faces"]["down"]["source"], result["faces"]["north"]["source"])
        side = Path(result["faces"]["north"]["path"])
        self.assertTrue(side.is_relative_to(self.data_root))
        image = QImage(str(side))
        self.assertFalse(image.isNull())
        self.assertEqual(image.width(), image.height())
        self.assertTrue(all(image.pixelColor(x, y).alpha() == 255 for y in range(image.height()) for x in range(image.width())))

    def test_pillar_axis_moves_end_faces(self) -> None:
        materials = {
            axis: self.resolver.get(_state("oak_log", {"pillar_axis": axis}))
            for axis in "xyz"
        }
        self.assertTrue(all(not value["missing"] for value in materials.values()))
        self.assertTrue(all(Path(face["path"]).is_file() for value in materials.values() for face in value["faces"].values()))
        self.assertEqual(materials["y"]["faces"]["up"]["source"], "oak_log_top")
        self.assertEqual(materials["y"]["faces"]["north"]["source"], "oak_log_side")
        self.assertEqual(materials["x"]["faces"]["east"]["source"], "oak_log_top")
        self.assertEqual(materials["x"]["faces"]["up"]["source"], "oak_log_side")
        self.assertEqual(materials["z"]["faces"]["north"]["source"], "oak_log_top")
        self.assertEqual(materials["z"]["faces"]["east"]["source"], "oak_log_side")
        depth = self.resolver.get(_state("stripped_spruce_wood", {"pillar_axis": "z"}))
        self.assertEqual(depth["faces"]["up"]["rotation"], 0)
        self.assertEqual(depth["faces"]["east"]["rotation"], 90)

    def test_common_aliases_and_transparency_are_explicit(self) -> None:
        for name in ("white_wool", "smooth_stone_double_slab", "dark_oak_leaves"):
            with self.subTest(name=name):
                self.assertFalse(self.resolver.get(_state(name))["missing"])
        self.assertTrue(self.resolver.get(_state("light_blue_stained_glass"))["transparent"])
        leaves = self.resolver.get(_state("dark_oak_leaves"))
        self.assertTrue(leaves["transparent"])
        self.assertEqual(leaves["alpha_mode"], "cutout")

    def test_air_and_unknown_never_receive_guessed_faces(self) -> None:
        air = self.resolver.get(_state("air"))
        self.assertEqual(air["faces"], {})
        self.assertFalse(air["missing"])
        unknown = self.resolver.get(_state("definitely_unknown_block"))
        self.assertEqual(unknown["faces"], {})
        self.assertTrue(unknown["missing"])
        self.assertEqual(unknown["code"], "TEXTURE_NOT_FOUND")

    def test_index_cannot_escape_assets_root(self) -> None:
        assets = self.data_root / "assets"
        assets.mkdir()
        (assets / "terrain_texture.json").write_text(
            json.dumps({"texture_data": {"escape": {"textures": "../../outside"}}}), encoding="utf-8"
        )
        result = BlockMaterialResolver(self.data_root / "cache", assets).get(_state("escape"))
        self.assertTrue(result["missing"])
        self.assertEqual(result["faces"], {})

    def test_host_api_works_without_world_and_validates_state(self) -> None:
        api = PluginHostAPI(self.data_root)
        self.assertFalse(api.get_block_material(_state("stone"))["missing"])
        self.assertTrue(api.capabilities()["block_materials"]["supported"])
        with self.assertRaises(PluginHostAPIError) as raised:
            api.get_block_material({"name": "minecraft:stone", "states": {}})
        self.assertEqual(raised.exception.code, "INVALID_STATE")


if __name__ == "__main__":
    unittest.main()
