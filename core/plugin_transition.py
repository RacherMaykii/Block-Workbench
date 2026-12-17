"""Classify safe cube/shape transitions without widening arbitrary state writes."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.plugin_cube_states import CUBE_BLOCKS, cube_raw_state_error, cube_state_error
from core.plugin_shape_transforms import is_supported_shape, shape_transition_error, shape_state_error
from core.plugin_gate_states import GATE_BLOCKS

AIR = frozenset({"minecraft:air"})


def is_supported_cube(state: Any) -> bool:
    return isinstance(state, Mapping) and state.get("name") in CUBE_BLOCKS


def _is_canonical_air(state: Any) -> bool:
    return (
        isinstance(state, Mapping)
        and set(state) == {"name", "states", "version"}
        and state.get("name") == "minecraft:air"
        and state.get("states") == {}
        and type(state.get("version")) is int
    )


def uses_cube_transition(changes: Any) -> bool:
    if not isinstance(changes, list):
        return False
    return any(
        isinstance(change, Mapping)
        and (is_supported_cube(change.get("before")) or
             (is_supported_shape(change.get("before")) and is_supported_cube(change.get("after"))))
        for change in changes
    )


def transition_error(
    before: Mapping[str, Any], after: Mapping[str, Any], shape_policy: bool,
    addition_blocks: frozenset[str],
) -> tuple[str, str] | None:
    """Return an explicit policy error; never infer a cube from its renderer."""
    before_cube, after_cube = is_supported_cube(before), is_supported_cube(after)
    if not before_cube and not after_cube:
        return shape_transition_error(before, after, shape_policy, addition_blocks)
    for state in (before, after):
        if is_supported_cube(state):
            error = cube_state_error(state)
            if error is not None:
                return error
    if is_supported_shape(before) or is_supported_shape(after):
        shape = before if is_supported_shape(before) else after
        error = shape_state_error(shape)
        if error:
            return error
        if shape["name"] in GATE_BLOCKS and shape["states"]["in_wall_bit"]:
            return "GATE_IN_WALL_UNSUPPORTED", "嵌墙栅栏门仍仅可预览。"
        if not shape_policy or shape["name"] not in addition_blocks:
            return "CUBE_SHAPE_TRANSITION_UNSUPPORTED", "该形状未开放双向替换。"
        return None
    named_air = (before.get("name") in AIR, after.get("name") in AIR)
    if any(named_air) and not all(
        _is_canonical_air(state) for state, named in zip((before, after), named_air) if named
    ):
        return ("AIR_STATE_SCHEMA_UNSUPPORTED", "空气转换只接受空 states 的 minecraft:air 完整状态。")
    before_air, after_air = _is_canonical_air(before), _is_canonical_air(after)
    if before_cube and (after_cube or after_air):
        return None
    if after_cube and (before_cube or before_air):
        return None
    return ("CUBE_TRANSITION_UNSUPPORTED",
            "完整方块仅支持与空气、白名单完整方块或已支持形状之间的转换。")


def cube_before_raw_error(before: Mapping[str, Any], root: Any) -> tuple[str, str] | None:
    return cube_raw_state_error(root) if is_supported_cube(before) else None


def resolve_cube_after_tag(
    after: Mapping[str, Any], after_key: str, template_tags: Mapping[str, Any],
    sampled: Mapping[str, Any], sampled_ambiguous: set[str],
) -> tuple[Any | None, tuple[str, str] | None]:
    """Use an exact template, or a safe exact sample for an unsupported profile."""
    if not is_supported_cube(after):
        return None, None
    if after_key in sampled_ambiguous:
        return None, ("AMBIGUOUS_SAMPLED_CUBE_NBT",
                      "同一完整方块状态有多种实际 NBT 编码，不能用模板绕过歧义。")
    tag = sampled.get(after_key)
    if tag is not None:
        error = cube_raw_state_error(tag.compound)
        return (tag, None) if error is None else (None, error)
    tag = template_tags.get(after_key)
    if tag is not None:
        return tag, None
    return None, ("CUBE_TEMPLATE_UNAVAILABLE",
                  "当前游戏版本没有该完整方块状态的规范模板，选区也没有精确样本。")
