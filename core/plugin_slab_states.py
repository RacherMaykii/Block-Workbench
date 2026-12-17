from __future__ import annotations

from typing import Any, Mapping

from core.plugin_shape_catalog import WRITABLE_SLABS


SLAB_BLOCKS = WRITABLE_SLABS
SLAB_ADDITION_BLOCKS = SLAB_BLOCKS
SLAB_HALF_KEY = "minecraft:vertical_half"
SLAB_HALVES = frozenset({"top", "bottom"})


def slab_state_error(state: Mapping[str, Any]) -> tuple[str, str] | None:
    """Return a fail-closed validation error for a supported half-slab state."""
    name = state.get("name")
    if name not in SLAB_BLOCKS:
        return None
    states = state.get("states")
    if not isinstance(states, Mapping) or set(states) != {SLAB_HALF_KEY}:
        return (
            "UNPROVEN_SLAB_STATE",
            f"{name} 仅支持只含 {SLAB_HALF_KEY} 的现代半砖状态。",
        )
    if states.get(SLAB_HALF_KEY) not in SLAB_HALVES:
        return (
            "UNPROVEN_SLAB_HALF",
            f"{name} 的 {SLAB_HALF_KEY} 必须精确为 top 或 bottom。",
        )
    return None


def contains_supported_slab(changes: Any) -> bool:
    if not isinstance(changes, list):
        return False
    return any(
        isinstance(change, Mapping)
        and isinstance(change.get("after"), Mapping)
        and change["after"].get("name") in SLAB_BLOCKS
        for change in changes
    )
