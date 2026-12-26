"""Read only whitelisted sign and frame fields from selected Bedrock chunks."""
import math
import struct

from core import bedrock_nbt as nbt
from core.bedrock_db import make_chunk_key
from core.block_editor import _local_index, parse_subchunk
from core.mcp_contract import page
from core.plugin_block_samples import _in_bounds, _raw_subchunk


FACES = ("down", "up", "north", "south", "west", "east")
SIGNS = {"sign", "hangingsign"}
FRAMES = {"itemframe", "glowitemframe"}
MAX_TEXT = 512


def _string(tag):
    if not isinstance(tag, nbt.StringTag):
        return ""
    return tag.py_str.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="replace")


def _sign(root):
    def side(key):
        value = root.get(key)
        if isinstance(value, nbt.CompoundTag):
            value = value.get("Text")
        return _string(value)

    front, back = side("FrontText"), side("BackText")
    if "FrontText" not in root:
        front = _string(root.get("Text"))
        if "Text" not in root:
            front = "\n".join(_string(root.get(f"Text{i}")) for i in range(1, 5)).rstrip("\n")
    return dict(front_text=front[:MAX_TEXT], back_text=back[:MAX_TEXT],
                text_truncated=max(len(front), len(back)) > MAX_TEXT)


def _frame(root):
    item = root.get("Item")
    if not isinstance(item, nbt.CompoundTag):
        item = {}
    name = _string(item.get("Name"))
    tag = item.get("tag")
    mid = source = None
    if name in ("minecraft:filled_map", "filled_map") or (
            not name and getattr(item.get("id"), "value", None) == 358):
        # map_name_index is a display counter, not the LevelDB key.
        for fields, key in ((tag,"map_uuid"), (item,"map_uuid"), (tag,"map_id"), (item,"map_id"),
                            (item,"Damage")):
            if isinstance(fields, dict) and key in fields:
                value = fields[key]
                if isinstance(value, (nbt.LongTag, nbt.IntTag, nbt.ShortTag)) and (
                        key != "Damage" or value.py_int != 0):
                    mid, source = str(value.py_int), key
                break
    rotation = root.get("ItemRotation")
    degrees = None
    if isinstance(rotation, (nbt.FloatTag, nbt.DoubleTag)) and math.isfinite(rotation.py_float):
        degrees = rotation.py_float
    elif isinstance(rotation, nbt.ByteTag) and 0 <= rotation.py_int < 8:
        degrees = rotation.py_int * 45
    return dict(item_name=name[:128] or None, map_id=mid, map_id_source=source,
                rotation_degrees=degrees, facing_direction=None, facing=None)


def _orient(db, dim, rows):
    # Facing belongs to the primary block. Water in another layer is irrelevant
    # here, unlike the general-purpose sampling used for editing.
    groups = {}
    for row in rows:
        x, y, z = row["pos"]
        groups.setdefault((x // 16, y // 16, z // 16), []).append(row)
    for (cx, cy, cz), group in groups.items():
        raw = _raw_subchunk(db, dim, cx, cy, cz)
        if not raw:
            continue
        try:
            chunk = parse_subchunk(raw, cy)
        except (ValueError, struct.error, RecursionError, ZeroDivisionError):
            continue
        if chunk.cy != cy:
            continue
        primary = chunk.storages[0]
        for row in group:
            index = primary.indices[_local_index(*row["pos"])]
            if not 0 <= index < len(primary.palette):
                continue
            block = primary.palette[index].compound
            if _string(block.get("name")) not in ("minecraft:frame", "minecraft:glow_frame"):
                continue
            states = block.get("states")
            face = states.get("facing_direction") if isinstance(states, dict) else None
            if isinstance(face, (nbt.IntTag, nbt.ByteTag)) and 0 <= face.py_int < len(FACES):
                row.update(facing_direction=face.py_int, facing=FACES[face.py_int])


def scan(db, dim, chunks, name):
    signs = name == "read_signs"
    kinds = SIGNS if signs else FRAMES
    rows = []
    bad_chunks = skipped = 0
    for cx, cz in sorted(chunks):
        try:
            raw = db.get(make_chunk_key(cx, cz, dim, b"1"))
        except KeyError:
            continue
        try:
            tags = nbt.load_many(raw)
        except (ValueError, struct.error, RecursionError):
            bad_chunks += 1
            continue
        local = []
        for tag in tags:
            if not isinstance(tag, nbt.NamedTag):
                skipped += 1
                continue
            root = tag.compound
            kind = _string(root.get("id")).lower().removeprefix("minecraft:").replace("_", "")
            if kind not in kinds:
                continue
            if not all(isinstance(root.get(axis), nbt.IntTag) for axis in "xyz"):
                skipped += 1
                continue
            x, y, z = (root[axis].py_int for axis in "xyz")
            if (x // 16, z // 16) != (cx, cz) or not _in_bounds(x, y, z):
                skipped += 1
                continue
            data = _sign(root) if signs else _frame(root)
            local.append(dict(pos=[x,y,z], kind=kind, **data))
        if not signs:
            _orient(db, dim, local)
        rows.extend(sorted(local, key=lambda row: row["pos"]))
    return rows, {"chunks_scanned":len(chunks), "malformed_chunks":bad_chunks, "skipped_records":skipped}


def results(scan_result, args):
    rows, stats = scan_result
    if args.get("maps_only"):
        rows = [row for row in rows if row["map_id"] is not None]
    return dict(page(rows, args), **stats)
