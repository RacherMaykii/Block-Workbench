from __future__ import annotations

from typing import Any, Mapping

from core.plugin_shape_catalog import WRITABLE_STAIRS


STAIR_BLOCKS = WRITABLE_STAIRS
STAIR_ADDITION_BLOCKS = STAIR_BLOCKS
STAIR_DIRECTION_KEY = "weirdo_direction"
STAIR_UPSIDE_DOWN_KEY = "upside_down_bit"
STAIR_DIRECTIONS = {0: "east", 1: "west", 2: "south", 3: "north"}


def stair_state_error(state: Mapping[str, Any]) -> tuple[str, str] | None:
    """Return a fail-closed validation error for a supported straight stair."""
    name = state.get("name")
    if name not in STAIR_BLOCKS:
        return None
    states = state.get("states")
    required = {STAIR_DIRECTION_KEY, STAIR_UPSIDE_DOWN_KEY}
    if not isinstance(states, Mapping) or set(states) != required:
        return (
            "UNPROVEN_STAIR_STATE",
            f"{name} 仅支持只含 {sorted(required)} 的直楼梯状态。",
        )
    direction = states.get(STAIR_DIRECTION_KEY)
    upside_down = states.get(STAIR_UPSIDE_DOWN_KEY)
    if type(direction) is not int or direction not in STAIR_DIRECTIONS:
        return (
            "UNPROVEN_STAIR_DIRECTION",
            f"{name} 的 {STAIR_DIRECTION_KEY} 必须精确为 0、1、2 或 3。",
        )
    if type(upside_down) is not int or upside_down not in {0, 1}:
        return (
            "UNPROVEN_STAIR_HALF",
            f"{name} 的 {STAIR_UPSIDE_DOWN_KEY} 必须精确为 0 或 1。",
        )
    return None


def stair_shape(state: Mapping[str, Any]) -> dict[str, str] | None:
    if state.get("name") not in STAIR_BLOCKS or stair_state_error(state) is not None:
        return None
    states = state["states"]
    return {
        "kind": "stairs",
        "half": "top" if states[STAIR_UPSIDE_DOWN_KEY] else "bottom",
        "facing": STAIR_DIRECTIONS[states[STAIR_DIRECTION_KEY]],
    }


def contains_supported_stair(changes: Any) -> bool:
    if not isinstance(changes, list):
        return False
    return any(
        isinstance(change, Mapping)
        and isinstance(change.get("after"), Mapping)
        and change["after"].get("name") in STAIR_BLOCKS
        for change in changes
    )
