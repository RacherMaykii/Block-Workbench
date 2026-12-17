"""Explicit classic pane/bar schemas, textures and runtime connection shapes."""
from __future__ import annotations

from collections.abc import Mapping


_COLORS = (
    "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
    "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black",
)

# Pinned official blocks.json face keys, limited to the classic pane/bar family.
# Legacy multiplexed stained_glass_pane and copper bars are intentionally absent.
PANE_TEXTURES: dict[str, tuple[str, str]] = {
    "minecraft:glass_pane": ("glass", "glass_pane_top"),
    **{
        f"minecraft:{color}_stained_glass_pane": (
            f"{color}_stained_glass", f"{color}_stained_glass_pane_top",
        )
        for color in _COLORS
    },
    "minecraft:iron_bars": ("iron_bars", "iron_bars_edge"),
}
IRON_BARS = frozenset({"minecraft:iron_bars"})
GLASS_PANES = frozenset(PANE_TEXTURES) - IRON_BARS
PANE_BLOCKS = frozenset(PANE_TEXTURES)


def pane_state_error(state):
    """Validate the proven modern empty-state pane schema."""
    if state.get("name") not in PANE_BLOCKS:
        return None
    values = state.get("states")
    if not isinstance(values, Mapping) or values:
        return (
            "UNPROVEN_PANE_STATE",
            "玻璃板或铁栏杆只支持空 states；连接关系由相邻方块计算。",
        )
    return None


def pane_variants(sample):
    """Panes store no directional state, so only the exact sample is derivable."""
    if pane_state_error(sample) is not None:
        return []
    return [{
        "name": sample["name"],
        "version": sample["version"],
        "states": {},
    }]


def pane_aux(state):
    error = pane_state_error(state)
    if error is not None:
        raise ValueError(error[0])
    return 0


def pane_shape(state):
    if state.get("name") not in PANE_BLOCKS or pane_state_error(state) is not None:
        return None
    return {
        "kind": "pane",
        "connection_group": "iron" if state["name"] in IRON_BARS else "glass",
    }


def pane_material(base, states):
    """Return official static face keys plus the runtime pane shape descriptor."""
    name = "minecraft:" + base
    textures = PANE_TEXTURES.get(name)
    if textures is None:
        return None
    face, edge = textures
    # The runtime mesh chooses narrow end caps itself. Standard horizontal
    # faces carry the pane artwork; horizontal caps use the edge strip.
    faces = {
        side: ([edge if side in {"up", "down"} else face], 0)
        for side in ("up", "down", "north", "south", "east", "west")
    }
    return faces, pane_shape({"name": name, "states": states})
