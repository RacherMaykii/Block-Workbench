"""Catalog-backed vanilla slab materials and conservative shape metadata."""

from collections.abc import Mapping

from core.plugin_shape_catalog import shape_spec


_FACES = ("up", "down", "north", "south", "east", "west")


def slab_material(base, states):
    spec = shape_spec(f"minecraft:{base}")
    if spec is None or spec.kind not in {"slab", "double_slab"}:
        return None
    keys = spec.face_keys
    return {face: ([keys[face]], 0) for face in _FACES}, slab_shape(base, states)


def slab_shape(base, states):
    spec = shape_spec(f"minecraft:{base}")
    if spec is None or spec.kind not in {"slab", "double_slab"}:
        return None
    if not isinstance(states, Mapping) or set(states) - {"minecraft:vertical_half", "top_slot_bit"}:
        return None
    modern = states.get("minecraft:vertical_half")
    legacy = states.get("top_slot_bit")
    if "minecraft:vertical_half" in states and modern not in ("top", "bottom"):
        return None
    if "top_slot_bit" in states and (type(legacy) not in (bool, int) or legacy not in (0, 1)):
        return None
    legacy_half = ("top" if legacy else "bottom") if legacy is not None else None
    if modern is not None and legacy_half is not None and modern != legacy_half:
        return None
    if spec.kind == "double_slab":
        return {"kind": "cube", "half": "double"}
    half = modern or legacy_half
    return {"kind": "slab", "half": half} if half else None
