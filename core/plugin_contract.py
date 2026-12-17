"""Host errors, half-open regions and canonical Bedrock state conversion."""
from __future__ import annotations

import json
import math
from typing import Any, Mapping

from core.bedrock_nbt import ByteTag, DoubleTag, FloatTag, IntTag, LongTag, NamedTag, ShortTag, StringTag
from core.plugin_limits import MAX_REGION_AXIS, MAX_REGION_BLOCKS


_STATE_KEYS = frozenset({"name", "states", "version"})
_NBT_NUMERIC_TYPES = (ByteTag, ShortTag, IntTag, LongTag, FloatTag, DoubleTag)


class PluginHostAPIError(RuntimeError):
    """An expected, user-actionable rejection from the host API."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _parse_region(region: Any) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    if not isinstance(region, Mapping) or set(region) != {"min", "max"}:
        raise PluginHostAPIError("INVALID_REGION", "region 必须只包含 min 和 max。")
    minimum = _parse_position(region["min"], "region.min")
    maximum = _parse_position(region["max"], "region.max")
    lengths = tuple(upper - lower for lower, upper in zip(minimum, maximum))
    if any(length <= 0 for length in lengths):
        raise PluginHostAPIError("INVALID_REGION", "region 必须是非空半开区间。")
    if any(length > MAX_REGION_AXIS for length in lengths):
        raise PluginHostAPIError("REGION_TOO_LARGE", f"region 任一轴不能超过 {MAX_REGION_AXIS} 个方块。")
    volume = math.prod(lengths)
    if volume > MAX_REGION_BLOCKS:
        raise PluginHostAPIError("REGION_TOO_LARGE", f"region 总体积不能超过 {MAX_REGION_BLOCKS} 个方块。")
    return minimum, maximum


def _parse_protection(value: Any) -> list[tuple[tuple[int, int, int], tuple[int, int, int]]]:
    if value is None:
        return []
    if isinstance(value, Mapping) and set(value) == {"min", "max"}:
        return [_parse_region(value)]
    if isinstance(value, Mapping) and set(value) in ({"regions"}, {"regions", "override_positions"}) and isinstance(value["regions"], list):
        return [_parse_region(item) for item in value["regions"]]
    raise PluginHostAPIError("INVALID_PROTECTION", "protection 必须是 region 或 {regions: [region, ...]}。")


def _parse_position(value: Any, label: str) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3 or not all(_is_int(item) for item in value):
        raise PluginHostAPIError("INVALID_POSITION", f"{label} 必须是三个整数 [x, y, z]。")
    return int(value[0]), int(value[1]), int(value[2])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _region_json(box: tuple[tuple[int, int, int], tuple[int, int, int]]) -> dict[str, list[int]]:
    return {"min": list(box[0]), "max": list(box[1])}


def _contains(box: tuple[tuple[int, int, int], tuple[int, int, int]], position: tuple[int, int, int]) -> bool:
    return all(lower <= value < upper for value, lower, upper in zip(position, box[0], box[1]))


def _state_from_palette(tag: NamedTag) -> dict[str, Any]:
    if not isinstance(tag, NamedTag):
        raise ValueError("调色板项不是 NBT compound。")
    root = tag.compound
    name = root.get("name")
    version = root.get("version")
    states = root.get("states")
    if not isinstance(name, StringTag) or not isinstance(version, _NBT_NUMERIC_TYPES) or not isinstance(states, dict):
        raise ValueError("调色板项缺少完整 name/states/version。")
    result_states: dict[str, Any] = {}
    for key, value in states.items():
        result_states[str(key)] = _state_scalar_from_nbt(value)
    return _validate_state({"name": name.py_str, "states": result_states, "version": int(version.py_int)}, "palette")


def _state_scalar_from_nbt(value: Any) -> str | int | float:
    if isinstance(value, StringTag):
        return value.py_str
    if isinstance(value, _NBT_NUMERIC_TYPES):
        return float(value.py_float) if isinstance(value, (FloatTag, DoubleTag)) else int(value.py_int)
    raise ValueError("方块 states 含有非标量 NBT 类型。")


def _validate_state(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != _STATE_KEYS:
        raise PluginHostAPIError("INVALID_STATE", f"{label} 必须包含完整的 name、states 和 version。")
    name = value.get("name")
    version = value.get("version")
    states = value.get("states")
    if not isinstance(name, str) or not name.startswith("minecraft:") or not name[10:]:
        raise PluginHostAPIError("INVALID_STATE", f"{label}.name 必须是 minecraft 命名空间方块名。")
    if not _is_int(version) or int(version) < 0:
        raise PluginHostAPIError("INVALID_STATE", f"{label}.version 必须是非负整数。")
    if not isinstance(states, Mapping):
        raise PluginHostAPIError("INVALID_STATE", f"{label}.states 必须是对象。")
    result_states: dict[str, Any] = {}
    if any(not isinstance(key, str) or not key for key in states):
        raise PluginHostAPIError("INVALID_STATE", f"{label}.states 的键必须是非空字符串。")
    for key in sorted(states):
        item = states[key]
        if not isinstance(item, (str, int, float)) or isinstance(item, bool) or (isinstance(item, float) and not math.isfinite(item)):
            raise PluginHostAPIError("INVALID_STATE", f"{label}.states 只能包含字符串键和 JSON 数字或字符串标量。")
        result_states[key] = item
    return {"name": name, "states": result_states, "version": int(version)}


def _canonical_state(state: dict[str, Any]) -> str:
    return json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
