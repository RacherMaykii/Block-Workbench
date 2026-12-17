"""Explicit full-cube write catalog for versioned Bedrock palettes."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.bedrock_nbt import CompoundTag, IntTag, ShortTag, StringTag


COLORS = (
    "black", "blue", "brown", "cyan", "gray", "green", "light_blue", "light_gray",
    "lime", "magenta", "orange", "pink", "purple", "red", "white", "yellow",
)
WOOD_SPECIES = (
    "acacia", "birch", "cherry", "dark_oak", "jungle", "mangrove", "oak", "pale_oak", "spruce",
)
PLANK_SPECIES = (*WOOD_SPECIES, "bamboo", "crimson", "warped")
PILLAR_AXIS = "pillar_axis"
PILLAR_VALUES = frozenset({"x", "y", "z"})
FACES = ("up", "down", "north", "south", "east", "west")


_COLOR_TEXTURES = {
    **{f"{color}_concrete": f"{color}_concrete" for color in COLORS},
    **{f"{color}_terracotta": f"{color}_terracotta" for color in COLORS},
    **{f"{color}_wool": f"wool_colored_{'silver' if color == 'light_gray' else color}" for color in COLORS},
    **{f"{color}_stained_glass": f"{color}_stained_glass" for color in COLORS},
    "glass": "glass",
}

_STONE_TEXTURES = {
    "dirt": "flattened_dirt", "stone": "flattened_stone", "cobblestone": "cobblestone",
    "mossy_cobblestone": "cobblestone_mossy", "smooth_stone": "smooth_stone",
    "brick_block": "brick", "mud_bricks": "mud_bricks", "stone_bricks": "stone_bricks",
    "mossy_stone_bricks": "mossy_stone_bricks", "cracked_stone_bricks": "cracked_stone_bricks",
    "chiseled_stone_bricks": "chiseled_stone_bricks", "andesite": "andesite",
    "polished_andesite": "polished_andesite", "diorite": "diorite",
    "polished_diorite": "polished_diorite", "granite": "granite",
    "polished_granite": "polished_granite", "cobbled_deepslate": "cobbled_deepslate",
    "polished_deepslate": "polished_deepslate", "deepslate_bricks": "deepslate_bricks",
    "cracked_deepslate_bricks": "cracked_deepslate_bricks", "deepslate_tiles": "deepslate_tiles",
    "cracked_deepslate_tiles": "cracked_deepslate_tiles", "chiseled_deepslate": "chiseled_deepslate",
    "tuff": "tuff", "polished_tuff": "polished_tuff", "tuff_bricks": "tuff_bricks",
    "smooth_sandstone": "smooth_sandstone", "smooth_red_sandstone": "smooth_red_sandstone",
    "quartz_bricks": "quartz_bricks", "nether_brick": "nether_brick",
    "red_nether_brick": "red_nether_brick", "end_bricks": "end_bricks",
    "prismarine": "flattened_prismarine",
    "prismarine_bricks": "prismarine_bricks", "dark_prismarine": "dark_prismarine",
    "polished_blackstone": "polished_blackstone",
    "polished_blackstone_bricks": "polished_blackstone_bricks", "sea_lantern": "sea_lantern",
}

# Only audited, non-falling blocks without inventories, redstone or block entities.
EXTRA_SOLIDS = frozenset("""
    iron_block gold_block emerald_block diamond_block lapis_block coal_block netherite_block
    raw_iron_block raw_gold_block raw_copper_block amethyst_block obsidian crying_obsidian
    hardened_clay clay packed_mud coarse_dirt dirt_with_roots moss_block pale_moss_block
    calcite dripstone_block smooth_basalt chiseled_polished_blackstone
    cracked_polished_blackstone_bricks gilded_blackstone end_stone netherrack
    chiseled_nether_bricks cracked_nether_bricks soul_soil nether_wart_block warped_wart_block
    resin_bricks chiseled_resin_bricks resin_block honeycomb_block bamboo_mosaic
    glowstone shroomlight snow packed_ice blue_ice ancient_debris
""".split())
_COPPER_TEXTURES = {
    wax + (stage + kind if wax or stage or kind != "copper" else "copper_block"):
    (stage + kind if stage or kind != "copper" else "copper_block")
    for stage in ("", "exposed_", "weathered_", "oxidized_")
    for wax in ("", "waxed_") for kind in ("copper", "cut_copper", "chiseled_copper")
}
COPPER_BLOCKS = frozenset(_COPPER_TEXTURES)
_SIX_FACE_TEXTURES = {
    "ancient_debris": ("ancient_debris_top", "ancient_debris_top", "ancient_debris_side"),
    "grass_block": ("grass_top", "grass_bottom", "grass_side"),
    "bookshelf": ("oak_planks", "oak_planks", "bookshelf"),
    "podzol": ("dirt_podzol_top", "flattened_dirt", "dirt_podzol_side"),
    "mycelium": ("mycelium_top", "flattened_dirt", "mycelium_side"),
    "crimson_nylium": ("crimson_nylium_top", "netherrack", "crimson_nylium_side"),
    "warped_nylium": ("warped_nylium_top", "netherrack", "warped_nylium_side"),
    "sandstone": ("sandstone_top", "sandstone_bottom", "sandstone_side"),
    "cut_sandstone": ("sandstone_top", "sandstone_bottom", "cut_sandstone"),
    "chiseled_sandstone": ("sandstone_top", "sandstone_bottom", "chiseled_sandstone"),
    "red_sandstone": ("redsandstone_top", "redsandstone_bottom", "redsandstone_side"),
    "cut_red_sandstone": ("redsandstone_top", "redsandstone_bottom", "cut_red_sandstone"),
    "chiseled_red_sandstone": ("redsandstone_top", "redsandstone_bottom", "chiseled_red_sandstone"),
    "blackstone": ("blackstone_top", "blackstone_top", "blackstone"),
    "chiseled_tuff": ("chiseled_tuff_top", "chiseled_tuff_top", "chiseled_tuff"),
    "chiseled_tuff_bricks": ("chiseled_tuff_bricks_top", "chiseled_tuff_bricks_top", "chiseled_tuff_bricks"),
}

_PILLAR_TEXTURES = {
    **{base: (base + "_top", base + "_side", False) for base in (
        "pearlescent_froglight", "ochre_froglight", "verdant_froglight", "basalt",
        "polished_basalt", "purpur_pillar")},
    **{base: (base + "_top", base, False) for base in ("bamboo_block", "stripped_bamboo_block")},
    "purpur_block": ("purpur_block", "purpur_block", True),
    **{f"{wood}_log": (f"{wood}_log_top", f"{wood}_log_side", False) for wood in WOOD_SPECIES},
    **{f"stripped_{wood}_log": (f"stripped_{wood}_log_top", f"stripped_{wood}_log_side", False)
       for wood in WOOD_SPECIES},
    **{f"{wood}_wood": (f"{wood}_log_side", f"{wood}_log_side", True) for wood in WOOD_SPECIES},
    **{f"stripped_{wood}_wood": (f"stripped_{wood}_log_side", f"stripped_{wood}_log_side", True)
       for wood in WOOD_SPECIES},
    "deepslate": ("deepslate_top", "deepslate", False),
    "quartz_block": ("quartz_block_top", "quartz_block_side", False),
    "chiseled_quartz_block": ("chiseled_quartz_block_top", "chiseled_quartz_block_side", False),
    "quartz_pillar": ("quartz_pillar_top", "quartz_pillar_side", False),
    "smooth_quartz": ("smooth_quartz", "smooth_quartz", True),
}
_DISTINCT_BOTTOM = {
    "quartz_block": "quartz_block_bottom",
}

_PLAIN_TEXTURES = {
    **_COLOR_TEXTURES,
    **_STONE_TEXTURES,
    **{name: name for name in EXTRA_SOLIDS if name not in _SIX_FACE_TEXTURES},
    **_COPPER_TEXTURES,
    "packed_ice": "ice_packed",
    **{f"{wood}_planks": f"{wood}_planks" for wood in PLANK_SPECIES},
}

_EMPTY_STATE_NAMES = frozenset(f"minecraft:{name}" for name in (*_PLAIN_TEXTURES, *_SIX_FACE_TEXTURES))
_PILLAR_NAMES = frozenset(f"minecraft:{name}" for name in _PILLAR_TEXTURES)
CUBE_BLOCKS = frozenset(_EMPTY_STATE_NAMES | _PILLAR_NAMES)
G0_LEGACY_VAL_VERSIONS = {
    "minecraft:stone": frozenset({18168865}),
    "minecraft:cobblestone": frozenset({18168865}),
    "minecraft:dirt": frozenset({18168865}),
}
CUBE_TEXTURES = {
    **{f"minecraft:{name}": texture for name, texture in _PLAIN_TEXTURES.items()},
    **{f"minecraft:{name}": faces for name, faces in _SIX_FACE_TEXTURES.items()},
    **{f"minecraft:{name}": values[:2] for name, values in _PILLAR_TEXTURES.items()},
}


def cube_state_error(state: Mapping[str, Any]) -> tuple[str, str] | None:
    if not isinstance(state, Mapping) or set(state) != {"name", "states", "version"}:
        return "CUBE_STATE_SCHEMA_UNSUPPORTED", "完整方块状态必须只包含 name、states 和 version。"
    name, states, version = state.get("name"), state.get("states"), state.get("version")
    if name not in CUBE_BLOCKS:
        return "CUBE_BLOCK_UNSUPPORTED", "方块不在显式完整方块目录中。"
    if type(version) is not int or not isinstance(states, Mapping):
        return "CUBE_STATE_SCHEMA_UNSUPPORTED", "完整方块 version 或 states 类型不受支持。"
    if name in _EMPTY_STATE_NAMES:
        if states:
            return "CUBE_STATE_KEYS_UNSUPPORTED", "该完整方块只允许固定 palette 中的空状态。"
        return None
    if set(states) != {PILLAR_AXIS} or type(states[PILLAR_AXIS]) is not str or states[PILLAR_AXIS] not in PILLAR_VALUES:
        return "CUBE_STATE_KEYS_UNSUPPORTED", "柱状完整方块只允许 pillar_axis=x/y/z。"
    return None


def cube_raw_state_error(root: Any) -> tuple[str, str] | None:
    standard_keys = {"name", "states", "version"}
    if not isinstance(root, Mapping) or not standard_keys.issubset(root):
        return "CUBE_RAW_ROOT_UNSUPPORTED", "完整方块原始 NBT 根必须只包含 name、states、version。"
    name_tag, states, version = root.get("name"), root.get("states"), root.get("version")
    if type(name_tag) is not StringTag or type(states) is not CompoundTag or type(version) is not IntTag:
        return "CUBE_RAW_TAG_TYPE_UNSUPPORTED", "完整方块原始 NBT 标签类型与固定 palette 不一致。"
    keys = set(root)
    if keys != standard_keys:
        legacy_val = root.get("val")
        if not (
            keys == standard_keys | {"val"}
            and version.py_int in G0_LEGACY_VAL_VERSIONS.get(name_tag.py_str, ())
            and not states
            and type(legacy_val) is ShortTag
            and legacy_val.py_int == 0
        ):
            return "CUBE_RAW_LEGACY_VAL_UNSUPPORTED", (
                "仅实证兼容特定 G0 名称、版本、空状态和 ShortTag val=0；其他附加根标签不受支持。"
            )
    state = {
        "name": name_tag.py_str,
        "states": {key: _plain_tag(value) for key, value in states.items()},
        "version": version.py_int,
    }
    error = cube_state_error(state)
    if error is not None:
        return error
    if state["name"] in _PILLAR_NAMES and any(type(value) is not StringTag for value in states.values()):
        return "CUBE_RAW_TAG_TYPE_UNSUPPORTED", "pillar_axis 必须保留 StringTag。"
    return None


def cube_material(base: str, states: Any):
    name = f"minecraft:{base}"
    state = {"name": name, "states": dict(states) if isinstance(states, Mapping) else states, "version": 0}
    if cube_state_error(state) is not None:
        return None
    if base in _SIX_FACE_TEXTURES:
        up, down, side = _SIX_FACE_TEXTURES[base]
        faces = {face: ([up if face == "up" else down if face == "down" else side], 0) for face in FACES}
    elif base in _PLAIN_TEXTURES:
        faces = {face: ([_PLAIN_TEXTURES[base]], 0) for face in FACES}
    else:
        top, side, bark_only = _PILLAR_TEXTURES[base]
        axis = states[PILLAR_AXIS]
        faces = _pillar_faces(top, side, axis, bark_only, _DISTINCT_BOTTOM.get(base))
    exact_shape = not (base in _DISTINCT_BOTTOM and states[PILLAR_AXIS] != "y")
    return faces, {"kind": "cube"} if exact_shape else None


def _pillar_faces(top: str, side: str, axis: str, bark_only: bool, bottom: str | None = None):
    ends = {"x": {"east", "west"}, "y": {"up", "down"}, "z": {"north", "south"}}[axis]
    rotations = {face: 0 for face in FACES}
    if axis == "x":
        rotations.update({"up": 90, "down": 90, "north": 90, "south": 90})
    elif axis == "z":
        rotations.update({"east": 90, "west": 90})
    result = {
        face: ([side if bark_only or face not in ends else top], rotations[face])
        for face in FACES
    }
    if bottom is not None and axis == "y":
        result["down"] = ([bottom], rotations["down"])
    return result


def _plain_tag(value: Any) -> Any:
    if hasattr(value, "py_str"):
        return value.py_str
    if hasattr(value, "py_int"):
        return value.py_int
    return object()
