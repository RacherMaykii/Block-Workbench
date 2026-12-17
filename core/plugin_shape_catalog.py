"""Explicit vanilla slab/stair catalog backed by official IDs and bundled textures.

Block/state evidence: Microsoft Learn ``Default Minecraft Block Listings`` stable
page, accessed 2026-09-18. Texture evidence: the bundled vanilla
``terrain_texture.json`` whose SHA-256 is recorded below. Names are deliberately
listed here; suffix matching never grants preview or write support.
"""

from __future__ import annotations

from dataclasses import dataclass
from core.plugin_trapdoor_states import TRAPDOOR_TEXTURES
from core.plugin_connection_states import WALL_TEXTURES, FENCE_TEXTURES, CONNECTION_BLOCKS, FENCE_BLOCKS
from core.plugin_pane_states import PANE_TEXTURES, GLASS_PANES
from core.plugin_fixture_states import FIXTURES, DOORS, CARPETS, LANTERNS, PLANTS, TORCHES
from core.plugin_gate_states import GATE_TEXTURES


CATALOG_EVIDENCE = {
    "blocks": "https://learn.microsoft.com/minecraft/creator/reference/content/vanillalistingsreference/blocks?view=minecraft-bedrock-stable",
    "blocks_json": "https://raw.githubusercontent.com/Mojang/bedrock-samples/main/resource_pack/blocks.json",
    "blocks_json_sha256": "59267aa7553d7fea1ba2bccf46b540ba72d54ba8a0c2e18733cfb8bbbf1682cf",
    "accessed": "2026-09-18",
    "terrain_sha256": "fe8c2199f6b21c095f5f4612ea183f0ab358c74d6ba5580f3c1cabe00fc29329",
}

CATALOG_COMPATIBILITY = (
    {
        "block_name": "minecraft:cobblestone_stairs",
        "status": "legacy_compatibility",
        "reason": "retained from the verified 0.14 host allowlist; absent from the pinned official blocks.json",
    },
)

CATALOG_LIMITATIONS = (
    {"candidate": "colored concrete slab/stair families", "reason": "not included in this curated snapshot"},
    {"candidate": "colored wool slab/stair families", "reason": "not included in this curated snapshot"},
    {"candidate": "stairs carrying minecraft:corner", "reason": "preview material only; derivation rejects unknown state keys"},
    {"candidate": "double slabs", "reason": "preview-only cube; never a write candidate"},
)


@dataclass(frozen=True)
class ShapeSpec:
    block_name: str
    kind: str
    up: str
    down: str
    side: str
    write_candidate: bool

    @property
    def face_keys(self) -> dict[str, str]:
        return {
            "up": self.up, "down": self.down,
            "north": self.side, "south": self.side,
            "east": self.side, "west": self.side,
        }


# (slab ID, double-slab ID, stair ID, up, down, side, optional stair texture)
# Every ID is an explicit entry from the cited listing. Texture keys are present
# in the pinned bundled terrain index; a row is not inferred from an ID suffix.
_FAMILIES = (
    ("acacia_slab", "acacia_double_slab", "acacia_stairs", "acacia_planks", "acacia_planks", "acacia_planks", "wood_acacia"),
    ("bamboo_slab", "bamboo_double_slab", "bamboo_stairs", "bamboo_planks", "bamboo_planks", "bamboo_planks", None),
    ("bamboo_mosaic_slab", "bamboo_mosaic_double_slab", "bamboo_mosaic_stairs", "bamboo_mosaic", "bamboo_mosaic", "bamboo_mosaic", None),
    ("birch_slab", "birch_double_slab", "birch_stairs", "birch_planks", "birch_planks", "birch_planks", "wood_birch"),
    ("cherry_slab", "cherry_double_slab", "cherry_stairs", "cherry_planks", "cherry_planks", "cherry_planks", None),
    ("crimson_slab", "crimson_double_slab", "crimson_stairs", "crimson_planks", "crimson_planks", "crimson_planks", None),
    ("dark_oak_slab", "dark_oak_double_slab", "dark_oak_stairs", "dark_oak_planks", "dark_oak_planks", "dark_oak_planks", None),
    ("jungle_slab", "jungle_double_slab", "jungle_stairs", "jungle_planks", "jungle_planks", "jungle_planks", None),
    ("mangrove_slab", "mangrove_double_slab", "mangrove_stairs", "mangrove_planks", "mangrove_planks", "mangrove_planks", None),
    ("oak_slab", "oak_double_slab", "oak_stairs", "oak_planks", "oak_planks", "oak_planks", None),
    ("pale_oak_slab", "pale_oak_double_slab", "pale_oak_stairs", "pale_oak_planks", "pale_oak_planks", "pale_oak_planks", None),
    ("spruce_slab", "spruce_double_slab", "spruce_stairs", "spruce_planks", "spruce_planks", "spruce_planks", None),
    ("warped_slab", "warped_double_slab", "warped_stairs", "warped_planks", "warped_planks", "warped_planks", None),
    ("andesite_slab", "andesite_double_slab", "andesite_stairs", "andesite_slab", "andesite_slab", "andesite_slab", "andesite"),
    ("polished_andesite_slab", "polished_andesite_double_slab", "polished_andesite_stairs", "polished_andesite_slab", "polished_andesite_slab", "polished_andesite_slab", "polished_andesite"),
    ("diorite_slab", "diorite_double_slab", "diorite_stairs", "diorite_slab", "diorite_slab", "diorite_slab", "diorite"),
    ("polished_diorite_slab", "polished_diorite_double_slab", "polished_diorite_stairs", "polished_diorite_slab", "polished_diorite_slab", "polished_diorite_slab", "polished_diorite"),
    ("granite_slab", "granite_double_slab", "granite_stairs", "granite_slab", "granite_slab", "granite_slab", "granite"),
    ("polished_granite_slab", "polished_granite_double_slab", "polished_granite_stairs", "polished_granite_slab", "polished_granite_slab", "polished_granite_slab", "polished_granite"),
    ("cobblestone_slab", "cobblestone_double_slab", "cobblestone_stairs", "cobblestone_slab", "cobblestone_slab", "cobblestone_slab", "cobblestone"),
    ("mossy_cobblestone_slab", "mossy_cobblestone_double_slab", "mossy_cobblestone_stairs", "mossy_cobblestone_slab", "mossy_cobblestone_slab", "mossy_cobblestone_slab", None),
    ("stone_brick_slab", "stone_brick_double_slab", "stone_brick_stairs", "stone_brick_slab", "stone_brick_slab", "stone_brick_slab", "stone_bricks"),
    ("mossy_stone_brick_slab", "mossy_stone_brick_double_slab", "mossy_stone_brick_stairs", "mossy_stone_brick_slab", "mossy_stone_brick_slab", "mossy_stone_brick_slab", "mossy_stone_bricks"),
    ("normal_stone_slab", "normal_stone_double_slab", "normal_stone_stairs", "normal_stone_slab", "normal_stone_slab", "normal_stone_slab", "stone"),
    ("brick_slab", "brick_double_slab", "brick_stairs", "brick_slab", "brick_slab", "brick_slab", None),
    ("smooth_stone_slab", "smooth_stone_double_slab", None, "smooth_stone_slab_top", "smooth_stone_slab_bottom", "smooth_stone_slab_side", None),
    ("mud_brick_slab", "mud_brick_double_slab", "mud_brick_stairs", "mud_bricks", "mud_bricks", "mud_bricks", None),
    ("sandstone_slab", "sandstone_double_slab", "sandstone_stairs", "sandstone_slab_top", "sandstone_slab_bottom", "sandstone_slab_side", None),
    ("smooth_sandstone_slab", "smooth_sandstone_double_slab", "smooth_sandstone_stairs", "smooth_sandstone_slab", "smooth_sandstone_slab", "smooth_sandstone_slab", None),
    ("cut_sandstone_slab", "cut_sandstone_double_slab", None, "cut_sandstone_slab_top", "sandstone_slab_bottom", "cut_sandstone_slab_side", None),
    ("red_sandstone_slab", "red_sandstone_double_slab", "red_sandstone_stairs", "red_sandstone_slab_top", "red_sandstone_slab_bottom", "red_sandstone_slab_side", None),
    ("smooth_red_sandstone_slab", "smooth_red_sandstone_double_slab", "smooth_red_sandstone_stairs", "smooth_red_sandstone_slab", "smooth_red_sandstone_slab", "smooth_red_sandstone_slab", None),
    ("cut_red_sandstone_slab", "cut_red_sandstone_double_slab", None, "cut_red_sandstone_slab_top", "red_sandstone_slab_bottom", "cut_red_sandstone_slab_side", None),
    ("quartz_slab", "quartz_double_slab", "quartz_stairs", "quartz_slab_top", "quartz_slab_bottom", "quartz_slab_side", None),
    ("smooth_quartz_slab", "smooth_quartz_double_slab", "smooth_quartz_stairs", "smooth_quartz_slab", "smooth_quartz_slab", "smooth_quartz_slab", None),
    ("nether_brick_slab", "nether_brick_double_slab", "nether_brick_stairs", "nether_brick_slab", "nether_brick_slab", "nether_brick_slab", None),
    ("red_nether_brick_slab", "red_nether_brick_double_slab", "red_nether_brick_stairs", "red_nether_brick_slab", "red_nether_brick_slab", "red_nether_brick_slab", None),
    ("end_stone_brick_slab", "end_stone_brick_double_slab", "end_brick_stairs", "end_stone_brick_slab", "end_stone_brick_slab", "end_stone_brick_slab", "end_bricks"),
    ("purpur_slab", "purpur_double_slab", "purpur_stairs", "purpur_slab", "purpur_slab", "purpur_slab", None),
    ("prismarine_slab", "prismarine_double_slab", "prismarine_stairs", "prismarine_slab", "prismarine_slab", "prismarine_slab", None),
    ("prismarine_brick_slab", "prismarine_brick_double_slab", "prismarine_bricks_stairs", "prismarine_brick_slab", "prismarine_brick_slab", "prismarine_brick_slab", None),
    ("dark_prismarine_slab", "dark_prismarine_double_slab", "dark_prismarine_stairs", "dark_prismarine_slab", "dark_prismarine_slab", "dark_prismarine_slab", None),
    ("blackstone_slab", "blackstone_double_slab", "blackstone_stairs", "blackstone_top", "blackstone_top", "blackstone", None),
    ("polished_blackstone_slab", "polished_blackstone_double_slab", "polished_blackstone_stairs", "polished_blackstone", "polished_blackstone", "polished_blackstone", None),
    ("polished_blackstone_brick_slab", "polished_blackstone_brick_double_slab", "polished_blackstone_brick_stairs", "polished_blackstone_bricks", "polished_blackstone_bricks", "polished_blackstone_bricks", None),
    ("cobbled_deepslate_slab", "cobbled_deepslate_double_slab", "cobbled_deepslate_stairs", "cobbled_deepslate", "cobbled_deepslate", "cobbled_deepslate", None),
    ("polished_deepslate_slab", "polished_deepslate_double_slab", "polished_deepslate_stairs", "polished_deepslate", "polished_deepslate", "polished_deepslate", None),
    ("deepslate_brick_slab", "deepslate_brick_double_slab", "deepslate_brick_stairs", "deepslate_bricks", "deepslate_bricks", "deepslate_bricks", None),
    ("deepslate_tile_slab", "deepslate_tile_double_slab", "deepslate_tile_stairs", "deepslate_tiles", "deepslate_tiles", "deepslate_tiles", None),
    ("tuff_slab", "tuff_double_slab", "tuff_stairs", "tuff", "tuff", "tuff", None),
    ("polished_tuff_slab", "polished_tuff_double_slab", "polished_tuff_stairs", "polished_tuff", "polished_tuff", "polished_tuff", None),
    ("tuff_brick_slab", "tuff_brick_double_slab", "tuff_brick_stairs", "tuff_bricks", "tuff_bricks", "tuff_bricks", None),
    ("resin_brick_slab", "resin_brick_double_slab", "resin_brick_stairs", "resin_bricks", "resin_bricks", "resin_bricks", None),
)

_COPPER = (
    ("cut_copper_slab", "double_cut_copper_slab", "cut_copper_stairs", "cut_copper"),
    ("exposed_cut_copper_slab", "exposed_double_cut_copper_slab", "exposed_cut_copper_stairs", "exposed_cut_copper"),
    ("weathered_cut_copper_slab", "weathered_double_cut_copper_slab", "weathered_cut_copper_stairs", "weathered_cut_copper"),
    ("oxidized_cut_copper_slab", "oxidized_double_cut_copper_slab", "oxidized_cut_copper_stairs", "oxidized_cut_copper"),
    ("waxed_cut_copper_slab", "waxed_double_cut_copper_slab", "waxed_cut_copper_stairs", "cut_copper"),
    ("waxed_exposed_cut_copper_slab", "waxed_exposed_double_cut_copper_slab", "waxed_exposed_cut_copper_stairs", "exposed_cut_copper"),
    ("waxed_weathered_cut_copper_slab", "waxed_weathered_double_cut_copper_slab", "waxed_weathered_cut_copper_stairs", "weathered_cut_copper"),
    ("waxed_oxidized_cut_copper_slab", "waxed_oxidized_double_cut_copper_slab", "waxed_oxidized_cut_copper_stairs", "oxidized_cut_copper"),
)

_STAIR_FACES = {
    "normal_stone_stairs": ("flattened_stone", "flattened_stone", "flattened_stone"),
    "quartz_stairs": ("stair_quartz_block_top", "stair_quartz_block_bottom", "stair_quartz_block_side"),
    "sandstone_stairs": ("flattened_sandstone_top", "flattened_sandstone_bottom", "flattened_sandstone"),
    "red_sandstone_stairs": ("flattened_redsandstone_top", "flattened_redsandstone_bottom", "flattened_redsandstone"),
}

_STAIR_ONLY = (
    ("stone_stairs", "cobblestone", "cobblestone", "cobblestone"),
)


def _build_catalog() -> dict[str, ShapeSpec]:
    result: dict[str, ShapeSpec] = {}
    for slab, double, stair, up, down, side, stair_texture in _FAMILIES:
        result[f"minecraft:{slab}"] = ShapeSpec(f"minecraft:{slab}", "slab", up, down, side, True)
        result[f"minecraft:{double}"] = ShapeSpec(f"minecraft:{double}", "double_slab", up, down, side, False)
        if stair:
            inherited = (stair_texture, stair_texture, stair_texture) if stair_texture else (up, down, side)
            stair_up, stair_down, stair_side = _STAIR_FACES.get(stair, inherited)
            result[f"minecraft:{stair}"] = ShapeSpec(
                f"minecraft:{stair}", "stairs", stair_up, stair_down, stair_side, True,
            )
    for slab, double, stair, texture in _COPPER:
        for name, kind, writable in ((slab, "slab", True), (double, "double_slab", False), (stair, "stairs", True)):
            result[f"minecraft:{name}"] = ShapeSpec(f"minecraft:{name}", kind, texture, texture, texture, writable)
    for name, texture in TRAPDOOR_TEXTURES.items():
        result[name] = ShapeSpec(name, "trapdoor", texture, texture, texture, True)
    for name, (face, edge) in PANE_TEXTURES.items():
        result[name] = ShapeSpec(name, "pane", edge, edge, face, True)
    for name, texture in GATE_TEXTURES.items():
        result[name] = ShapeSpec(name, "gate", texture, texture, texture, True)
    for kind, textures in (("wall", WALL_TEXTURES), ("fence", FENCE_TEXTURES)):
        for name, texture in textures.items():
            result[name] = ShapeSpec(name, kind, texture, texture, texture, name in CONNECTION_BLOCKS)
    for stair, up, down, side in _STAIR_ONLY:
        result[f"minecraft:{stair}"] = ShapeSpec(f"minecraft:{stair}", "stairs", up, down, side, True)
    return result


SHAPE_CATALOG = _build_catalog()
WRITABLE_SLABS = frozenset(name for name, spec in SHAPE_CATALOG.items() if spec.kind == "slab" and spec.write_candidate)
WRITABLE_STAIRS = frozenset(name for name, spec in SHAPE_CATALOG.items() if spec.kind == "stairs" and spec.write_candidate)
PREVIEW_DOUBLE_SLABS = frozenset(name for name, spec in SHAPE_CATALOG.items() if spec.kind == "double_slab")


def shape_spec(block_name: str) -> ShapeSpec | None:
    return SHAPE_CATALOG.get(block_name)


def shape_catalog_info() -> dict:
    """Return JSON-safe evidence and scope metadata for host/plugin support UIs."""
    return {
        "evidence": dict(CATALOG_EVIDENCE),
        "catalog_entries": len(SHAPE_CATALOG),
        "fixture_entries": len(FIXTURES),
        "writable_plants": len(PLANTS),
        "writable_floor_torches": len(TORCHES),
        "writable_moss_carpet": 1,
        "writable_doors": len(DOORS),
        "writable_carpets": len(CARPETS),
        "writable_lanterns": len(LANTERNS),
        "writable_ladders": 1,
        "writable_chains": 1,
        "chain_identifiers": ["minecraft:chain", "minecraft:iron_chain"],
        "writable_slabs": len(WRITABLE_SLABS),
        "writable_stairs": len(WRITABLE_STAIRS),
        "writable_trapdoors": len(TRAPDOOR_TEXTURES),
        "writable_walls": len(WALL_TEXTURES),
        "writable_fences": len(FENCE_BLOCKS),
        "writable_glass_panes": len(GLASS_PANES),
        "writable_iron_bars": 1,
        "writable_fence_gates": len(GATE_TEXTURES),
        "preview_legacy_fences": len(FENCE_TEXTURES) - len(FENCE_BLOCKS),
        "preview_double_slabs": len(PREVIEW_DOUBLE_SLABS),
        "compatibility": [dict(item) for item in CATALOG_COMPATIBILITY],
        "limitations": [dict(item) for item in CATALOG_LIMITATIONS],
    }
