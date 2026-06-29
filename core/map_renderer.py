from __future__ import annotations

import hashlib
from PySide6.QtGui import QColor, QImage

from .block_texture_colors import texture_color_for_block
from .constants import RENDER_STEP


NAMED_COLORS = {
    "grass": QColor(78, 142, 56),
    "leaves": QColor(58, 128, 52),
    "fern": QColor(72, 136, 58),
    "large_fern": QColor(72, 136, 58),
    "water": QColor(48, 98, 206, 210),
    "flowing_water": QColor(48, 98, 206, 210),
    "lava": QColor(236, 92, 22),
    "stone": QColor(116, 120, 120),
    "deepslate": QColor(72, 75, 78),
    "dirt": QColor(132, 91, 55),
    "sand": QColor(214, 198, 136),
    "gravel": QColor(132, 128, 122),
    "wood": QColor(126, 92, 50),
    "planks": QColor(154, 118, 67),
    "glass": QColor(158, 206, 222, 160),
    "snow": QColor(232, 238, 239),
    "ice": QColor(162, 207, 226, 190),
    "brick": QColor(148, 72, 56),
    "terracotta": QColor(160, 92, 66),
    "concrete": QColor(152, 152, 146),
    "rail": QColor(112, 94, 58),
    "daylight_detector": QColor(184, 154, 80),
    "wool": QColor(190, 190, 185),
    "clay": QColor(158, 164, 166),
}

DYE_COLORS = {
    "white": QColor(235, 238, 232),
    "orange": QColor(218, 126, 38),
    "magenta": QColor(190, 73, 201),
    "light_blue": QColor(83, 155, 214),
    "yellow": QColor(234, 196, 48),
    "lime": QColor(112, 185, 25),
    "pink": QColor(237, 141, 172),
    "gray": QColor(62, 68, 71),
    "light_gray": QColor(142, 142, 134),
    "cyan": QColor(21, 137, 145),
    "purple": QColor(121, 42, 172),
    "blue": QColor(53, 57, 157),
    "brown": QColor(114, 71, 40),
    "green": QColor(84, 109, 27),
    "red": QColor(161, 39, 34),
    "black": QColor(25, 22, 22),
}

COLOR_ALIASES = {
    "silver": "light_gray",
}

EXACT_COLORS = {
    "hardened_clay": QColor(160, 92, 66),
    "terracotta": QColor(160, 92, 66),
}

COLORED_FAMILIES = (
    "terracotta",
    "glazed_terracotta",
    "stained_hardened_clay",
    "concrete",
    "concrete_powder",
    "wool",
    "carpet",
    "stained_glass",
    "stained_glass_pane",
)

LEGACY_STONE_SLAB_TEXTURES = {
    "smooth_stone": "smooth_stone_slab_top",
    "sandstone": "sandstone_slab_top",
    "wood": "oak_planks",
    "cobblestone": "cobblestone",
    "brick": "brick",
    "stone_brick": "stonebrick",
    "quartz": "quartz_slab_top",
    "nether_brick": "nether_brick",
    "red_sandstone": "red_sandstone_slab_top",
    "purpur": "purpur_slab",
    "prismarine_rough": "prismarine_slab",
    "prismarine_dark": "dark_prismarine_slab",
    "prismarine_brick": "prismarine_brick_slab",
    "mossy_cobblestone": "mossy_cobblestone_slab",
    "smooth_sandstone": "smooth_sandstone_slab",
    "end_stone_brick": "end_stone_brick_slab",
    "smooth_red_sandstone": "smooth_red_sandstone_slab",
    "polished_andesite": "polished_andesite_slab",
    "andesite": "andesite_slab",
    "polished_diorite": "polished_diorite_slab",
    "diorite": "diorite_slab",
    "polished_granite": "polished_granite_slab",
    "granite": "granite_slab",
    "smooth_quartz": "smooth_quartz_slab",
    "stone": "stone",
    "cut_sandstone": "cut_sandstone_slab_top",
    "cut_red_sandstone": "cut_red_sandstone_slab_top",
    "mossy_stone_brick": "mossy_stone_brick_slab",
}

LEGACY_WALL_TEXTURES = {
    "cobblestone": "cobblestone_wall",
    "mossy_cobblestone": "mossy_cobblestone_wall",
    "granite": "granite_wall",
    "diorite": "diorite_wall",
    "andesite": "andesite_wall",
    "sandstone": "sandstone_wall",
    "red_sandstone": "red_sandstone_wall",
    "brick": "brick_wall",
    "stone_brick": "stone_brick_wall",
    "mossy_stone_brick": "mossy_stone_brick_wall",
    "nether_brick": "nether_brick_wall",
    "end_brick": "end_stone_brick_wall",
    "prismarine": "prismarine_wall",
}

WOOD_TEXTURES = {
    "oak": "oak_planks",
    "spruce": "spruce_planks",
    "birch": "birch_planks",
    "jungle": "jungle_planks",
    "acacia": "acacia_planks",
    "dark_oak": "dark_oak_planks",
    "mangrove": "mangrove_planks",
    "cherry": "cherry_planks",
    "bamboo": "bamboo_planks",
    "warped": "warped_planks",
    "crimson": "crimson_planks",
    "pale_oak": "pale_oak_planks",
}


def block_name(block) -> str:
    return (
        getattr(block, "base_name", None)
        or getattr(block, "namespaced_name", None)
        or str(block)
    )


def is_air_name(name: str) -> bool:
    return name == "air" or str(name).endswith(":air")


def apply_height_shade(color: QColor, height: int) -> QColor:
    shaded = QColor(color)
    shade = 0.78 + max(-64, min(192, height)) / 384
    shaded.setRed(max(0, min(255, int(shaded.red() * shade))))
    shaded.setGreen(max(0, min(255, int(shaded.green() * shade))))
    shaded.setBlue(max(0, min(255, int(shaded.blue() * shade))))
    return shaded


def grass_fill_color() -> QColor:
    return apply_height_shade(NAMED_COLORS["grass"], 64)


def property_value(block, name: str) -> str | None:
    value = getattr(block, "properties", {}).get(name)
    if value is None:
        return None
    if hasattr(value, "py_str"):
        return value.py_str
    return str(getattr(value, "py_str", value)).strip('"')


def first_property_value(block, names: tuple[str, ...]) -> str | None:
    for name in names:
        value = property_value(block, name)
        if value is not None:
            return value
    return None


def property_bool(block, name: str) -> bool | None:
    value = getattr(block, "properties", {}).get(name)
    if value is None:
        return None
    if hasattr(value, "py_bool"):
        return bool(value.py_bool)
    if hasattr(value, "py_int"):
        return bool(value.py_int)
    text = str(getattr(value, "py_str", value)).strip('"').lower()
    if text in {"true", "1"}:
        return True
    if text in {"false", "0"}:
        return False
    return None


def normalized_color_name(color_name: str | None) -> str | None:
    if color_name is None:
        return None
    return COLOR_ALIASES.get(color_name, color_name)


def color_name_from_block(key: str, state_color: str | None) -> str | None:
    color_name = normalized_color_name(state_color)
    if color_name in DYE_COLORS:
        return color_name
    if not any(family in key for family in COLORED_FAMILIES):
        return None
    for dye in sorted(DYE_COLORS, key=len, reverse=True):
        if key.startswith(f"{dye}_"):
            return dye
    return None


def is_terracotta_family(key: str) -> bool:
    return (
        "terracotta" in key
        or key in {"hardened_clay", "stained_hardened_clay"}
    ) and "glazed_terracotta" not in key


def is_glass_family(key: str) -> bool:
    return "stained_glass" in key or key.endswith("_glass") or key.endswith("_glass_pane")


def is_biome_tinted_plant(key: str) -> bool:
    return "grass" in key or "leaves" in key or key in {"fern", "large_fern"}


def texture_key_from_block_state(block, key: str) -> str | None:
    if key in {"wooden_slab", "double_wooden_slab", "fence"}:
        wood = property_value(block, "wood_type")
        return WOOD_TEXTURES.get(wood or "")
    if key == "cobblestone_wall":
        wall_type = property_value(block, "wall_block_type")
        return LEGACY_WALL_TEXTURES.get(wall_type or "")
    if key in {
        "stone_slab",
        "stone_block_slab",
        "stone_slab2",
        "stone_block_slab2",
        "stone_slab3",
        "stone_block_slab3",
        "stone_slab4",
        "stone_block_slab4",
        "double_stone_slab",
        "double_stone_block_slab",
        "double_stone_slab2",
        "double_stone_block_slab2",
        "double_stone_slab3",
        "double_stone_block_slab3",
        "double_stone_slab4",
        "double_stone_block_slab4",
    }:
        slab_type = first_property_value(
            block,
            ("stone_slab_type", "stone_slab_type_2", "stone_slab_type_3", "stone_slab_type_4"),
        )
        return LEGACY_STONE_SLAB_TEXTURES.get(slab_type or "")
    return None


def color_for_block(block, height: int) -> QColor:
    name = block_name(block)
    key = name.split(":")[-1]
    color_name = color_name_from_block(key, property_value(block, "color"))
    color = None
    if key not in {"water", "flowing_water", "lava", "flowing_lava"} and not is_biome_tinted_plant(key):
        state_texture_key = texture_key_from_block_state(block, key)
        if state_texture_key:
            color = texture_color_for_block(state_texture_key, color_name, property_bool(block, "lit"))
        if color is None:
            color = texture_color_for_block(key, color_name, property_bool(block, "lit"))
    if color is None and color_name in DYE_COLORS:
        color = QColor(DYE_COLORS[color_name])
        if is_terracotta_family(key):
            color.setRed(int(color.red() * 0.78 + 38))
            color.setGreen(int(color.green() * 0.70 + 28))
            color.setBlue(int(color.blue() * 0.62 + 22))
    if color is not None and is_glass_family(key):
        color.setAlpha(160)
    if color is None and key in EXACT_COLORS:
        color = QColor(EXACT_COLORS[key])
    for needle, mapped in NAMED_COLORS.items():
        if color is None and needle in key:
            color = QColor(mapped)
            break
    if color is None:
        digest = hashlib.sha1(key.encode("utf-8")).digest()
        color = QColor(70 + digest[0] % 130, 70 + digest[1] % 130, 70 + digest[2] % 130)
    return apply_height_shade(color, height)

