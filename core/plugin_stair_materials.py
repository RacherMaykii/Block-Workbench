"""Catalog-backed vanilla stair materials and conservative legacy shape metadata."""

from collections.abc import Mapping

from core.plugin_shape_catalog import shape_spec


FACES = ("up", "down", "north", "south", "east", "west")
DIRECTIONS = ("east", "west", "south", "north")


def stair_material(base, states):
    spec = shape_spec(f"minecraft:{base}")
    if spec is None or spec.kind != "stairs":
        return None
    keys = spec.face_keys
    return {face: ([keys[face]], 0) for face in FACES}, stair_shape(states)


def stair_shape(states):
    if not isinstance(states, Mapping) or set(states) != {"upside_down_bit", "weirdo_direction"}:
        return None
    direction, inverted = states["weirdo_direction"], states["upside_down_bit"]
    if type(direction) is not int or direction not in range(4):
        return None
    if type(inverted) not in (int, bool) or inverted not in (0, 1):
        return None
    return {"kind": "stairs", "half": "top" if inverted else "bottom", "facing": DIRECTIONS[direction]}
