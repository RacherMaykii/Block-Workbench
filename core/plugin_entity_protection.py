"""Conservative position-level protection for verified containers, furnaces and signs."""
from io import BytesIO

from core.bedrock_db import dimension_id, make_chunk_key, parse_chunk_key
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, NamedTag, StringTag, load_many
from core.block_editor import parse_subchunk
from core.plugin_storage import writable_storage
from core.plugin_special_entities import (
    LABELS, SENSITIVE, SPECIAL_BLOCKS, ProtectionError, bed_partner, reason,
)


CHESTS = {"minecraft:chest", "minecraft:trapped_chest"}
_WOODS = ("acacia", "birch", "spruce", "jungle", "dark_oak", "crimson", "warped",
          "cherry", "mangrove", "bamboo", "pale_oak", "oak")
_SIGNS = {"minecraft:" + ("" if wood == "oak" else wood.replace("dark_oak", "darkoak") + "_") + kind
          for wood in _WOODS for kind in ("standing_sign", "wall_sign")}
_ENTITY_BLOCKS = {
    **SPECIAL_BLOCKS,
    "chest": CHESTS,
    "sign": _SIGNS,
    "hangingsign": {"minecraft:" + wood + "_hanging_sign" for wood in _WOODS},
    "barrel": {"minecraft:barrel"},
    "flowerpot": {"minecraft:flower_pot"},
    "decoratedpot": {"minecraft:decorated_pot"},
    "sporeblossom": {"minecraft:spore_blossom"},
    "itemframe": {"minecraft:frame"},
    "glowitemframe": {"minecraft:glow_frame"},
    "banner": {"minecraft:standing_banner", "minecraft:wall_banner"},
    "chiseledbookshelf": {"minecraft:chiseled_bookshelf"},
    "cauldron": {"minecraft:cauldron", "minecraft:lava_cauldron"},
    "furnace": {"minecraft:furnace", "minecraft:lit_furnace"},
    "blastfurnace": {"minecraft:blast_furnace", "minecraft:lit_blast_furnace"},
    "smoker": {"minecraft:smoker", "minecraft:lit_smoker"},
}
_HORIZONTAL = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _parse_entities(raw, cx, cz):
    tags = load_many(raw, compressed=False, little_endian=True)
    if not tags:
        raise ValueError("empty block entity record")
    encoded = BytesIO()
    found = {}
    for tag in tags:
        if not isinstance(tag, NamedTag):
            raise ValueError("not a compound")
        tag.save_to(encoded, compressed=False, little_endian=True)
        root = tag.compound
        if any(type(root.get(axis)) is not IntTag for axis in "xyz"):
            raise ValueError("invalid coordinate")
        pos = tuple(root[axis].py_int for axis in "xyz")
        x, y, z = pos
        if (x // 16, z // 16) != (cx, cz) or pos in found or not -64 <= y <= 319:
            raise ValueError("conflicting coordinates")
        kind = root.get_string("id").py_str.lower().removeprefix("minecraft:")
        if kind not in _ENTITY_BLOCKS:
            title = SENSITIVE.get(kind)
            if title:
                raise ProtectionError(f"{title}涉及联动或特殊行为，保留区块保护")
            raise ProtectionError("未知方块实体，无法核实影响范围")
        pair = None
        fields = {key for key in root if key.lower().startswith("pair")}
        if fields:
            if (kind != "chest" or fields != {"pairx", "pairz", "pairlead"}
                    or type(root["pairx"]) is not IntTag or type(root["pairz"]) is not IntTag
                    or type(root["pairlead"]) is not ByteTag or root["pairlead"].py_int not in (0, 1)):
                raise ValueError("invalid pairing fields")
            partner = (root["pairx"].py_int, y, root["pairz"].py_int)
            if abs(partner[0] - x) + abs(partner[2] - z) != 1:
                raise ValueError("partner is not adjacent")
            pair = (partner, root["pairlead"].py_int)
        found[pos] = kind, pair
    if encoded.getvalue() != raw:
        raise ValueError("non-exact entity parse")
    return found


def _chest_facing(root):
    states = root.get("states")
    if isinstance(states, CompoundTag):
        if set(states) == {"minecraft:cardinal_direction"}:
            tag = states["minecraft:cardinal_direction"]
            if isinstance(tag, StringTag) and tag.py_str in ("north", "south", "east", "west"):
                return tag.py_str
        if set(states) == {"facing_direction"}:
            tag = states["facing_direction"]
            if isinstance(tag, IntTag) and 2 <= tag.py_int <= 5:
                return ("north", "south", "west", "east")[tag.py_int - 2]
    raise ValueError("unverified double chest orientation")


def _verify_entities(records, dim, cx, cz, decoded, entities):
    def get_chunk(a, b):
        if (a, b) not in entities:
            raw = records[make_chunk_key(a, b, dim, b"1")]
            entities[a, b] = _parse_entities(raw, a, b)
        return entities[a, b]

    local = get_chunk(cx, cz)
    for pos, (kind, pair) in local.items():
        block = _block_name(records, dim, pos, decoded)
        if block not in _ENTITY_BLOCKS[kind]:
            raise ValueError("entity and block mismatch")
        if kind == "bed":
            partner, direction, head = bed_partner(_block_root(records, dim, pos, decoded), pos)
            counterpart = get_chunk(partner[0] // 16, partner[2] // 16).get(partner)
            if counterpart != ("bed", None) or _block_name(records, dim, partner, decoded) != block:
                raise ProtectionError("床头或床尾缺失")
            other = bed_partner(_block_root(records, dim, partner, decoded), partner)
            if other != (pos, direction, 1-head):
                raise ProtectionError("床头和床尾的方向或位置不匹配")
        if kind != "chest":
            continue
        x, y, z = pos
        if pair:
            partner, lead = pair
            other = get_chunk(partner[0] // 16, partner[2] // 16).get(partner)
            if other != ("chest", (pos, 1 - lead)) or _block_name(records, dim, partner, decoded) != block:
                raise ValueError("chest partner not reciprocal")
            first = _block_root(records, dim, pos, decoded)
            second = _block_root(records, dim, partner, decoded)
            facing = _chest_facing(first)
            if facing != _chest_facing(second) or ((facing in ("east", "west")) != (x == partner[0])):
                raise ValueError("chest directions differ")
        for dx, dz in _HORIZONTAL:
            neighbor = x + dx, y, z + dz
            if pair and neighbor == pair[0]:
                continue
            if _block_name(records, dim, neighbor, decoded) in CHESTS:
                raise ValueError("unverified adjacent chest")
    return local


def entity_protection(records, dimension, box, *, explain=False):
    minimum, maximum = box
    dim = dimension_id(dimension)
    positions, locked = set(), set()
    sources, failures = [], []

    def inside(point):
        return all(minimum[i] <= point[i] < maximum[i] for i in range(3))
    entities = {}
    decoded = {}
    for key, raw in records.items():
        parsed = parse_chunk_key(key)
        if parsed is None or parsed.dimension_id != dim or parsed.suffix != b"1":
            continue
        cx, cz = parsed.cx, parsed.cz
        # Only records whose one-block halo can overlap the requested box matter.
        if (cx * 16 > maximum[0] or cx * 16 + 16 < minimum[0]
                or cz * 16 > maximum[2] or cz * 16 + 16 < minimum[2]):
            continue
        try:
            local = _verify_entities(records, dim, cx, cz, decoded, entities)
            for (x, y, z), (kind, _) in local.items():
                cells = [(x + dx, y + dy, z + dz) for dx, dy, dz in (
                    (0, 0, 0), (0, 1, 0), (0, -1, 0),
                    (1, 0, 0), (-1, 0, 0), (0, 0, 1), (0, 0, -1))]
                positions.update(cells)
                if explain and any(map(inside, cells)):
                    sources.append({"pos": [x, y, z], "kind": kind, "label": LABELS[kind]})
        except Exception as exc:
            # Diagonal chunks can touch the bounding rectangle only at a corner.
            dx = max(0, minimum[0] - (cx*16 + 15), cx*16 - (maximum[0] - 1))
            dz = max(0, minimum[2] - (cz*16 + 15), cz*16 - (maximum[2] - 1))
            if dx + dz > 1:
                continue
            if explain:
                failures.append({"chunk": [cx, cz], "reason": reason(exc)})
            # Unknown entities lock their chunk; protect adjacent border cells too.
            locked.add((cx, cz))
            for y in range(minimum[1], maximum[1]):
                for offset in range(16):
                    positions.update(((cx * 16 - 1, y, cz * 16 + offset),
                                      ((cx + 1) * 16, y, cz * 16 + offset),
                                      (cx * 16 + offset, y, cz * 16 - 1),
                                      (cx * 16 + offset, y, (cz + 1) * 16)))
    result = {
        "positions": [
            list(p) for p in sorted(positions)
            if (p[0] // 16, p[2] // 16) not in locked
            and inside(p)
        ],
        "locked_chunks": [
            list(p) for p in sorted(locked)
            if p[0] * 16 < maximum[0] and (p[0] + 1) * 16 > minimum[0]
            and p[1] * 16 < maximum[2] and (p[1] + 1) * 16 > minimum[2]
        ],
    }
    if explain:
        result["sources"] = sorted(sources, key=lambda item: item["pos"])
        result["locks"] = sorted(failures, key=lambda item: item["chunk"])
    return result


def _block_name(records, dim, pos, decoded):
    return _block_root(records, dim, pos, decoded).get_string("name").py_str


def _block_root(records, dim, pos, decoded):
    x, y, z = pos
    cy = y // 16
    if not -128 <= cy <= 127:
        raise ValueError("height out of range")
    key = make_chunk_key(x // 16, z // 16, dim, b"/" + bytes([cy & 255]))
    if key not in decoded:
        subchunk = parse_subchunk(records[key], cy)
        if not writable_storage(subchunk, cy):
            raise ValueError("unsupported storage")
        decoded[key] = subchunk
    subchunk = decoded[key]
    storage = subchunk.storages[0]
    index = (x & 15) * 256 + (z & 15) * 16 + (y & 15)
    return storage.palette[storage.indices[index]].compound
