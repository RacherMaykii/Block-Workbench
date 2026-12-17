"""Pinned door and furnishing states, including verified legacy aux layouts."""
from collections.abc import Mapping
from itertools import product

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ShortTag, StringTag
from core.plugin_cube_states import COLORS, PLANK_SPECIES, FACES

CARDINAL = "minecraft:cardinal_direction"
DIRECTIONS = ("south", "west", "north", "east")
DOORS = frozenset("minecraft:" + ("wooden" if wood == "oak" else wood) + "_door"
                  for wood in (*PLANK_SPECIES, "iron"))
CARPETS = frozenset("minecraft:" + color + "_carpet" for color in COLORS)
LANTERNS = frozenset(("minecraft:lantern", "minecraft:soul_lantern"))
LADDER = "minecraft:ladder"
CHAINS = frozenset(("minecraft:chain", "minecraft:iron_chain"))
PLANTS = frozenset("minecraft:" + name for name in (
    "dandelion", "poppy", "blue_orchid", "allium", "azure_bluet", "red_tulip", "orange_tulip",
    "white_tulip", "pink_tulip", "oxeye_daisy", "cornflower", "lily_of_the_valley",
    "torchflower", "short_grass", "fern",
))
SOILS = frozenset("minecraft:" + name for name in (
    "grass_block", "dirt", "coarse_dirt", "dirt_with_roots", "podzol", "moss_block",
))
TORCHES = frozenset(("minecraft:torch", "minecraft:soul_torch"))
MOSS_CARPET = "minecraft:moss_carpet"
GARDEN = PLANTS | TORCHES | {MOSS_CARPET}
FIXTURES = GARDEN | DOORS | CARPETS | LANTERNS | {LADDER} | CHAINS
LADDER_FACE = {2: "north", 3: "south", 4: "west", 5: "east"}
DOOR_BITS = ("open_bit", "upper_block_bit", "door_hinge_bit")


def _fields(name, values):
    if name in TORCHES:
        return {"torch_facing_direction": ("top",)}
    if name in DOORS:
        directions = {CARDINAL: DIRECTIONS} if CARDINAL in values else {"direction": range(4)}
        return {**directions, **{k: (0, 1) for k in DOOR_BITS}}
    if name == LADDER:
        return {"facing_direction": tuple(LADDER_FACE)}
    if name in CHAINS:
        return {"pillar_axis": ("y", "x", "z")}
    if name in LANTERNS:
        return {"hanging": (0, 1)}
    return {}


def fixture_error(state):
    name, values = state.get("name"), state.get("states")
    if not isinstance(name, str) or name not in FIXTURES or not isinstance(values, Mapping):
        return "INVALID_FIXTURE", "门或装饰方块状态缺失。"
    if name in TORCHES and values.get("torch_facing_direction") != "top":
        return "TORCH_DIRECTION_UNSUPPORTED", "仅支持落地火把，torch_facing_direction 必须为 top。"
    fields = _fields(name, values)
    if set(values) != set(fields) or any(
        type(values[k]) is not type(options[0]) or values[k] not in options for k, options in fields.items()
    ):
        return "INVALID_FIXTURE_STATE", "门或装饰方块状态不合法。梯子只支持水平朝向 2～5。"
    return None


def fixture_variants(state):
    fields = _fields(state["name"], state["states"])
    return [{**state, "states": dict(zip(fields, options))} for options in product(*fields.values())]


def fixture_aux(state):
    v = state["states"]
    if state["name"] in DOORS:
        direction = DIRECTIONS.index(v[CARDINAL]) if CARDINAL in v else v["direction"]
        return direction + 4 * v["open_bit"] + 8 * v["upper_block_bit"] + 16 * v["door_hinge_bit"]
    if state["name"] in CHAINS:
        return ("y", "x", "z").index(v["pillar_axis"])
    return v.get("facing_direction", v.get("hanging", 0))


def fixture_raw_error(root, state):
    error = fixture_error(state)
    if error:
        return error
    if (set(root) - {"name", "version", "states", "val"} or not isinstance(root.get("name"), StringTag)
            or not isinstance(root.get("version"), IntTag) or not isinstance(root.get("states"), CompoundTag)):
        return "INVALID_FIXTURE_NBT", "门或装饰方块原始标签不符合已核实格式。"
    if state["name"] in GARDEN and "val" in root:
        return "INVALID_FIXTURE_AUX", "绿植及火把暂不支持旧式 val 标签。"
    for key, tag in root["states"].items():
        kind = StringTag if key in (CARDINAL, "pillar_axis", "torch_facing_direction") else (
            IntTag if key in ("direction", "facing_direction") else ByteTag)
        if type(tag) is not kind:
            return "INVALID_FIXTURE_NBT", "门或装饰方块状态标签类型不正确。"
    if "val" in root and (type(root["val"]) is not ShortTag or root["val"].py_int != fixture_aux(state)):
        return "INVALID_FIXTURE_AUX", "门或装饰方块的 val 与状态不符。"
    return None


def door_texture(base, upper):
    wood = base.removesuffix("_door")
    if wood in ("crimson", "warped"):
        return "huge_fungus/" + base + ("_top" if upper else "_lower")
    if wood in ("cherry", "mangrove", "bamboo", "pale_oak"):
        return base + ("_top" if upper else "_bottom")
    return "door_" + ("wood" if wood == "wooden" else wood) + ("_upper" if upper else "_lower")


def fixture_material(base, values):
    name = "minecraft:" + base
    if fixture_error({"name": name, "states": values}):
        return None
    key = base
    if name in DOORS:
        upper = values["upper_block_bit"]
        key = door_texture(base, upper)
        index = DIRECTIONS.index(values[CARDINAL]) if CARDINAL in values else values["direction"]
        # Bedrock door directions differ by one quarter turn from the visible facing.
        facing = ("east", "south", "west", "north")[index]
        shape = {"kind": "door", "facing": facing, "open": bool(values["open_bit"]),
                 "right": bool(values["door_hinge_bit"]), "half": "top" if upper else "bottom"}
    elif name == LADDER:
        shape = {"kind": "ladder", "facing": LADDER_FACE[values["facing_direction"]]}
    elif name in PLANTS:
        key = base + "_carried" if base in ("short_grass", "fern") else base
        shape = {"kind": "plant"}
    elif name in TORCHES:
        key = "torch_on" if base == "torch" else base
        shape = {"kind": "torch"}
    elif name == MOSS_CARPET:
        key = "moss_block"
        shape = {"kind": "carpet"}
    elif name in CARPETS:
        key = "wool_colored_" + base.removesuffix("_carpet").replace("light_gray", "silver")
        shape = {"kind": "carpet"}
    elif name in CHAINS:
        key = "chain1"
        shape = {"kind": "chain", "axis": values["pillar_axis"]}
    else:
        shape = {"kind": "lantern", "hanging": bool(values["hanging"])}
    return {face: ([key], 0) for face in FACES}, shape
