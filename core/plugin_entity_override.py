"""Explicit, per-position exceptions for verified Bedrock block entities."""
from collections import defaultdict

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import load_many
from core.plugin_cube_states import CUBE_BLOCKS, cube_state_error
from core.plugin_entity_protection import _block_root, _verify_entities, bed_partner
from core.plugin_world_export import PluginWorldExportError, _tag_bytes


def parse_override(protection):
    if not isinstance(protection, dict) or "override_positions" not in protection:
        return frozenset()
    values = protection["override_positions"]
    if not isinstance(values, list) or not values or len(values) > 8192:
        raise ValueError("强制覆写必须逐格指定坐标，最多 8192 格。")
    if any(not isinstance(p, list) or len(p) != 3 or any(type(v) is not int for v in p)
           for p in values):
        raise ValueError("强制覆写坐标必须是三个整数。")
    result = frozenset(map(tuple, values))
    if len(result) != len(values):
        raise ValueError("强制覆写坐标重复。")
    return result


def allowed_overrides(protection, requested):
    """Unverified chunks and their border have priority even over overlapping sources."""
    if not requested:
        return set()
    positions = set(map(tuple, protection["positions"]))
    allowed = set()
    for source in protection.get("sources", []):
        x, y, z = source["pos"]
        allowed.update(((x, y, z), (x+1, y, z), (x-1, y, z), (x, y+1, z),
                        (x, y-1, z), (x, y, z+1), (x, y, z-1)))
    allowed.intersection_update(positions, requested)
    for lock in protection.get("locks", []):
        cx, cz = lock["chunk"]
        for x, y, z in tuple(allowed):
            dx = max(cx*16-x, 0, x-cx*16-15)
            dz = max(cz*16-z, 0, z-cz*16-15)
            if dx+dz <= 1:
                allowed.discard((x, y, z))
    return allowed


def prepare_override(records, protection, changes, requested):
    """Recompute from frozen DB. A removed entity must have its own explicit change."""
    targets = {tuple(c["pos"]): c["after"] for c in changes}
    chosen = allowed_overrides(protection, requested) & targets.keys()
    sources = {tuple(item["pos"]): item for item in protection["sources"]}
    removed = chosen & sources.keys()
    decoded, entities, groups = {}, {}, {}
    for pos in sorted(removed):
        x, y, z = pos
        chunk = x//16, z//16
        if chunk not in groups:
            groups[chunk] = _verify_entities(records, None, *chunk, decoded, entities)
        kind, pair = groups[chunk][pos]
        partner = pair[0] if pair else None
        if kind == "bed":
            partner = bed_partner(_block_root(records, None, pos, decoded), pos)[0]
        if partner and partner not in removed:
            raise ValueError(f"{pos} 必须同时授权并替换配对方块 {partner}。")
        after = targets[pos]
        if after["name"] == "minecraft:air" and after.get("states") == {}:
            continue
        if after["name"] not in CUBE_BLOCKS or cube_state_error(after):
            raise ValueError(f"{pos} 的方块实体仅可清空或替换为支持的普通完整方块。")
    return chosen, removed


def entity_updates(records, removed):
    """Only strip exact, pre-verified records. Never rewrite unrelated payloads."""
    groups = defaultdict(set)
    for pos in removed:
        x, _, z = pos
        groups[make_chunk_key(x//16, z//16, None, b"1")].add(pos)
    result = {}
    for key, targets in groups.items():
        raw = records[key]
        kept, offset = [], 0
        for tag in load_many(raw, compressed=False, little_endian=True):
            pos = tuple(tag.compound[k].py_int for k in "xyz")
            end = offset + len(_tag_bytes(tag))
            if pos in targets:
                targets.remove(pos)
            else:
                kept.append(raw[offset:end])
            offset = end
        if targets or offset != len(raw):
            raise PluginWorldExportError("ENTITY_OVERRIDE_MISMATCH", "方块实体记录变化，已取消覆写。")
        result[key] = b"".join(kept) or None
    return result
