"""Explicit fence-gate schemas, raw aux mapping, materials and preview shapes."""
from __future__ import annotations

from collections.abc import Mapping

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, LongTag, ShortTag, StringTag


# Pinned official blocks.json IDs intersected with bundled terrain textures.
# poplar_fence_gate is excluded because its declared poplar_planks texture is absent.
GATE_TEXTURES = {
    "minecraft:acacia_fence_gate": "wood_acacia",
    "minecraft:bamboo_fence_gate": "bamboo_fence_gate",
    "minecraft:birch_fence_gate": "wood_birch",
    "minecraft:cherry_fence_gate": "cherry_planks",
    "minecraft:crimson_fence_gate": "crimson_planks",
    "minecraft:dark_oak_fence_gate": "wood_big_oak",
    "minecraft:fence_gate": "wood_oak",
    "minecraft:jungle_fence_gate": "wood_jungle",
    "minecraft:mangrove_fence_gate": "mangrove_planks",
    "minecraft:pale_oak_fence_gate": "pale_oak_planks",
    "minecraft:spruce_fence_gate": "wood_spruce",
    "minecraft:warped_fence_gate": "warped_planks",
}
GATE_BLOCKS = frozenset(GATE_TEXTURES)
CARDINAL_KEY = "minecraft:cardinal_direction"
LEGACY_DIRECTION_KEY = "direction"
GATE_BITS = frozenset({"in_wall_bit", "open_bit"})
MODERN_GATE_KEYS = GATE_BITS | {CARDINAL_KEY}
LEGACY_GATE_KEYS = GATE_BITS | {LEGACY_DIRECTION_KEY}
GATE_FACINGS = ("south", "west", "north", "east")
_FACING_AUX = {facing: value for value, facing in enumerate(GATE_FACINGS)}


def gate_state_error(state):
    if state.get("name") not in GATE_BLOCKS:
        return None
    values = state.get("states")
    if not isinstance(values, Mapping):
        return "UNPROVEN_GATE_STATE", "栅栏门必须包含完整 states 对象。"
    keys = set(values)
    if keys == MODERN_GATE_KEYS:
        facing = values[CARDINAL_KEY]
        if not isinstance(facing, str) or facing not in _FACING_AUX:
            return "UNPROVEN_GATE_DIRECTION", "现代栅栏门 cardinal_direction 必须为四个标准水平方向。"
    elif keys == LEGACY_GATE_KEYS:
        direction = values[LEGACY_DIRECTION_KEY]
        if type(direction) is not int or direction not in range(4):
            return "UNPROVEN_GATE_DIRECTION", "旧式栅栏门 direction 必须为整数 0、1、2 或 3。"
    else:
        return "UNPROVEN_GATE_STATE", "栅栏门只支持互斥的现代 cardinal 或旧式 direction 三键状态。"
    for key in GATE_BITS:
        if type(values[key]) is not int or values[key] not in (0, 1):
            return "UNPROVEN_GATE_BIT", f"栅栏门 {key} 必须为整数 0 或 1。"
    return None


def gate_facing(state):
    error = gate_state_error(state)
    if error is not None:
        raise ValueError(error[0])
    values = state["states"]
    return values[CARDINAL_KEY] if CARDINAL_KEY in values else GATE_FACINGS[values[LEGACY_DIRECTION_KEY]]


def gate_variants(sample):
    """Enumerate writable non-wall states while preserving the sampled schema."""
    if gate_state_error(sample) is not None:
        return []
    name, version, values = sample["name"], sample["version"], sample["states"]
    modern = CARDINAL_KEY in values
    result = []
    for direction in range(4):
        for opened in (0, 1):
            states = {"open_bit": opened, "in_wall_bit": 0}
            states[CARDINAL_KEY if modern else LEGACY_DIRECTION_KEY] = (
                GATE_FACINGS[direction] if modern else direction
            )
            result.append({"name": name, "version": version, "states": states})
    return result


def gate_raw_state_error(root):
    """Validate the exact NBT tag classes observed for both sampled schemas."""
    if not isinstance(root, CompoundTag):
        return "UNPROVEN_GATE_NBT", "栅栏门根标签必须为 CompoundTag。"
    name, version, states = root.get("name"), root.get("version"), root.get("states")
    if not isinstance(name, StringTag) or name.py_str not in GATE_BLOCKS:
        return None if isinstance(name, StringTag) else (
            "UNPROVEN_GATE_NBT", "栅栏门 name 必须为 StringTag。",
        )
    if not isinstance(version, IntTag) or not isinstance(states, CompoundTag):
        return "UNPROVEN_GATE_NBT", "栅栏门 version/states 必须为 IntTag/CompoundTag。"
    if set(root) - {"name", "states", "version", "val"}:
        return "UNPROVEN_GATE_NBT", "栅栏门根标签含未核实字段，拒绝派生或写入。"
    keys = set(states)
    if keys == MODERN_GATE_KEYS:
        if not isinstance(states[CARDINAL_KEY], StringTag):
            return "UNPROVEN_GATE_NBT", "现代栅栏门 cardinal_direction 必须为 StringTag。"
    elif keys == LEGACY_GATE_KEYS:
        if not isinstance(states[LEGACY_DIRECTION_KEY], IntTag):
            return "UNPROVEN_GATE_NBT", "旧式栅栏门 direction 必须为 IntTag。"
    else:
        return "UNPROVEN_GATE_NBT", "栅栏门 NBT 状态键不符合现代或旧式完整 schema。"
    if any(not isinstance(states[key], ByteTag) for key in GATE_BITS):
        return "UNPROVEN_GATE_NBT", "栅栏门 open_bit/in_wall_bit 必须为 ByteTag。"
    state = {
        "name": name.py_str, "version": version.py_int,
        "states": {key: (value.py_str if isinstance(value, StringTag) else value.py_int)
                   for key, value in states.items()},
    }
    error = gate_state_error(state)
    if error is not None:
        return error
    value = root.get("val")
    if value is not None:
        if not isinstance(value, (ByteTag, ShortTag, IntTag, LongTag)):
            return "UNPROVEN_GATE_NBT", "栅栏门 val 必须为整数 NBT 标签。"
        if value.py_int != gate_aux(state):
            return "UNPROVEN_GATE_AUX", "栅栏门 val 与方向、开合和 in_wall 状态不一致。"
    return None


def gate_aux(state):
    error = gate_state_error(state)
    if error is not None:
        raise ValueError(error[0])
    values = state["states"]
    direction = _FACING_AUX[values[CARDINAL_KEY]] if CARDINAL_KEY in values else values[LEGACY_DIRECTION_KEY]
    return direction + 4 * values["open_bit"] + 8 * values["in_wall_bit"]


def gate_shape(state):
    if state.get("name") not in GATE_BLOCKS or gate_state_error(state) is not None:
        return None
    values = state["states"]
    return {
        "kind": "gate",
        "facing": gate_facing(state),
        "open": bool(values["open_bit"]),
        "in_wall": bool(values["in_wall_bit"]),
        "connection_group": "gate",
    }


def gate_material(base, states):
    name = "minecraft:" + base
    texture = GATE_TEXTURES.get(name)
    if texture is None:
        return None
    faces = {face: ([texture], 0) for face in ("up", "down", "north", "south", "east", "west")}
    return faces, gate_shape({"name": name, "states": states})
