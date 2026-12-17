"""Explicit wall/fence schemas, materials, shapes and verified modern wall aux."""
from __future__ import annotations

from collections.abc import Mapping


WALL_TEXTURES = {
    "minecraft:andesite_wall": "andesite_wall",
    "minecraft:blackstone_wall": "blackstone",
    "minecraft:brick_wall": "brick_wall",
    "minecraft:cinnabar_brick_wall": "cinnabar_bricks",
    "minecraft:cinnabar_wall": "cinnabar",
    "minecraft:cobbled_deepslate_wall": "cobbled_deepslate",
    "minecraft:cobblestone_wall": "flattened_cobblestone_wall",
    "minecraft:deepslate_brick_wall": "deepslate_bricks",
    "minecraft:deepslate_tile_wall": "deepslate_tiles",
    "minecraft:diorite_wall": "diorite_wall",
    "minecraft:end_stone_brick_wall": "end_stone_brick_wall",
    "minecraft:granite_wall": "granite_wall",
    "minecraft:mossy_cobblestone_wall": "mossy_cobblestone_wall",
    "minecraft:mossy_stone_brick_wall": "mossy_stone_brick_wall",
    "minecraft:mud_brick_wall": "mud_bricks",
    "minecraft:nether_brick_wall": "nether_brick_wall",
    "minecraft:polished_blackstone_brick_wall": "polished_blackstone_bricks",
    "minecraft:polished_blackstone_wall": "polished_blackstone",
    "minecraft:polished_cinnabar_wall": "polished_cinnabar",
    "minecraft:polished_deepslate_wall": "polished_deepslate",
    "minecraft:polished_sulfur_wall": "polished_sulfur",
    "minecraft:polished_tuff_wall": "polished_tuff",
    "minecraft:prismarine_wall": "prismarine_wall",
    "minecraft:red_nether_brick_wall": "red_nether_brick_wall",
    "minecraft:red_sandstone_wall": "red_sandstone_wall",
    "minecraft:resin_brick_wall": "resin_bricks",
    "minecraft:sandstone_wall": "sandstone_wall",
    "minecraft:stone_brick_wall": "stone_brick_wall",
    "minecraft:sulfur_brick_wall": "sulfur_bricks",
    "minecraft:sulfur_wall": "sulfur",
    "minecraft:tuff_brick_wall": "tuff_bricks",
    "minecraft:tuff_wall": "tuff",
}
FENCE_TEXTURES = {
    "minecraft:acacia_fence": "acacia_planks",
    "minecraft:bamboo_fence": "bamboo_fence",
    "minecraft:birch_fence": "birch_planks",
    "minecraft:cherry_fence": "cherry_planks",
    "minecraft:crimson_fence": "crimson_planks",
    "minecraft:dark_oak_fence": "dark_oak_planks",
    "minecraft:fence": "planks",
    "minecraft:jungle_fence": "jungle_planks",
    "minecraft:mangrove_fence": "mangrove_planks",
    "minecraft:nether_brick_fence": "nether_brick",
    "minecraft:oak_fence": "oak_planks",
    "minecraft:pale_oak_fence": "pale_oak_planks",
    "minecraft:spruce_fence": "spruce_planks",
    "minecraft:warped_fence": "warped_planks",
}
WALL_BLOCKS = frozenset(WALL_TEXTURES)
LEGACY_FENCE_BLOCK = "minecraft:fence"
FENCE_BLOCKS = frozenset(FENCE_TEXTURES) - {LEGACY_FENCE_BLOCK}
CONNECTION_BLOCKS = frozenset(WALL_BLOCKS | FENCE_BLOCKS)
WALL_DIRECTIONS = ("north", "south", "west", "east")
WALL_KEYS = frozenset({*(f"wall_connection_type_{direction}" for direction in WALL_DIRECTIONS), "wall_post_bit"})
LEGACY_WALL_TYPE_KEY = "wall_block_type"
WALL_VALUES = frozenset({"none", "short", "tall"})
_ARM_CODE = {"none": 0, "short": 1, "tall": 2}
_ARM_WEIGHT = {"north": 2, "east": 8, "south": 32, "west": 128}
LEGACY_WALL_TEXTURES = {
    "cobblestone": "flattened_cobblestone_wall",
    "mossy_cobblestone": "mossy_cobblestone_wall",
    "granite": "granite_wall",
    "diorite": "diorite_wall",
    "andesite": "andesite_wall",
    "sandstone": "sandstone_wall",
    "brick": "brick_wall",
    "stone_brick": "stone_brick_wall",
    "mossy_stone_brick": "mossy_stone_brick_wall",
    "nether_brick": "nether_brick_wall",
    "end_brick": "end_stone_brick_wall",
    "prismarine": "prismarine_wall",
    "red_sandstone": "red_sandstone_wall",
    "red_nether_brick": "red_nether_brick_wall",
}
LEGACY_FENCE_TEXTURES = {
    "oak": "oak_planks", "spruce": "spruce_planks", "birch": "birch_planks",
    "jungle": "jungle_planks", "acacia": "acacia_planks", "dark_oak": "dark_oak_planks",
}


def connection_state_error(state):
    name = state.get("name")
    if name == LEGACY_FENCE_BLOCK:
        return "UNPROVEN_LEGACY_FENCE_STATE", "旧 minecraft:fence 仅供预览，不允许派生写入。"
    if name not in CONNECTION_BLOCKS:
        return None
    values = state.get("states")
    if not isinstance(values, Mapping):
        return "UNPROVEN_CONNECTION_STATE", "墙或栅栏必须包含完整 states 对象。"
    if name in FENCE_BLOCKS:
        return None if not values else (
            "UNPROVEN_FENCE_STATE", "现代栅栏只支持空 states；连接关系由相邻方块计算。",
        )
    keys = set(values)
    if keys == WALL_KEYS | {LEGACY_WALL_TYPE_KEY} and name == "minecraft:cobblestone_wall":
        return "UNPROVEN_LEGACY_WALL_STATE", "旧复用 cobblestone_wall 仅供预览，不允许派生写入。"
    if keys != WALL_KEYS:
        return "UNPROVEN_WALL_STATE", "现代墙只支持四向连接和 wall_post_bit 五个完整状态键。"
    for direction in WALL_DIRECTIONS:
        if values[f"wall_connection_type_{direction}"] not in WALL_VALUES:
            return "UNPROVEN_WALL_ARM", "墙连接只能为 none、short 或 tall。"
    post = values["wall_post_bit"]
    if type(post) is not int or post not in (0, 1):
        return "UNPROVEN_WALL_POST", "wall_post_bit 必须为整数 0 或 1。"
    return None


def connection_variants(sample):
    """Enumerate raw-derivable states; legacy multiplexed walls remain preview-only."""
    if connection_state_error(sample) is not None:
        return []
    name = sample["name"]
    if name in FENCE_BLOCKS:
        return [dict(sample)]
    result = []
    for north in sorted(WALL_VALUES):
        for south in sorted(WALL_VALUES):
            for west in sorted(WALL_VALUES):
                for east in sorted(WALL_VALUES):
                    for post in (0, 1):
                        result.append({
                            "name": name,
                            "version": sample["version"],
                            "states": {
                                "wall_connection_type_north": north,
                                "wall_connection_type_south": south,
                                "wall_connection_type_west": west,
                                "wall_connection_type_east": east,
                                "wall_post_bit": post,
                            },
                        })
    return result


def connection_aux(state):
    error = connection_state_error(state)
    if error is not None:
        raise ValueError(error[0])
    if state["name"] in FENCE_BLOCKS:
        return 0
    values = state["states"]
    if LEGACY_WALL_TYPE_KEY in values:
        raise ValueError("legacy multiplexed wall aux is preview-only")
    return values["wall_post_bit"] + sum(
        _ARM_WEIGHT[direction] * _ARM_CODE[values[f"wall_connection_type_{direction}"]]
        for direction in WALL_DIRECTIONS
    )


def connection_shape(state):
    name = state.get("name")
    values = state.get("states")
    if name in FENCE_TEXTURES:
        if not isinstance(values, Mapping):
            return None
        legacy_fence = name == LEGACY_FENCE_BLOCK
        valid_legacy = legacy_fence and (
            not values or (set(values) == {"wood_type"} and values["wood_type"] in LEGACY_FENCE_TEXTURES)
        )
        if legacy_fence and not valid_legacy:
            return None
        if not legacy_fence and values:
            return None
        return {"kind": "fence", "connection_group": (
            "nether" if name == "minecraft:nether_brick_fence" else "wood"
        )}
    if name not in WALL_BLOCKS or not isinstance(values, Mapping):
        return None
    legacy = name == "minecraft:cobblestone_wall" and set(values) == WALL_KEYS | {LEGACY_WALL_TYPE_KEY}
    if legacy:
        if values.get(LEGACY_WALL_TYPE_KEY) not in LEGACY_WALL_TEXTURES:
            return None
    elif connection_state_error(state) is not None:
        return None
    for direction in WALL_DIRECTIONS:
        if values.get(f"wall_connection_type_{direction}") not in WALL_VALUES:
            return None
    if type(values.get("wall_post_bit")) is not int or values["wall_post_bit"] not in (0, 1):
        return None
    return {
        "kind": "wall",
        "post": bool(values["wall_post_bit"]),
        "arms": {direction: values[f"wall_connection_type_{direction}"] for direction in WALL_DIRECTIONS},
    }


def connection_material(base, states):
    name = "minecraft:" + base
    texture = WALL_TEXTURES.get(name) or FENCE_TEXTURES.get(name)
    if texture is None:
        return None
    if name == "minecraft:cobblestone_wall" and isinstance(states, Mapping) and LEGACY_WALL_TYPE_KEY in states:
        texture = LEGACY_WALL_TEXTURES.get(states[LEGACY_WALL_TYPE_KEY], texture)
    if name == LEGACY_FENCE_BLOCK and isinstance(states, Mapping) and "wood_type" in states:
        texture = LEGACY_FENCE_TEXTURES.get(states["wood_type"], texture)
    faces = {face: ([texture], 0) for face in ("up", "down", "north", "south", "east", "west")}
    return faces, connection_shape({"name": name, "states": states})
