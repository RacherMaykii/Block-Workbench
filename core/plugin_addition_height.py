"""Conservative Data3D height updates for modern addition and shape edits."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from core.bedrock_db import make_chunk_key, parse_chunk_key
from core.plugin_storage import writable_storage
from core.block_editor import parse_subchunk
from core.plugin_height_columns import ChunkColumns
from core.plugin_world_export import PluginWorldExportError


def checked_columns(records, cx, cz, subchunks, state_reader):
    key = make_chunk_key(cx, cz, None, b"+")
    data = records.get(key, b"")
    version = records.get(make_chunk_key(cx, cz, None, b","), b"")
    finalized = records.get(make_chunk_key(cx, cz, None, b"6"), b"")
    if len(data) <= 512 or not version or version[0] < 0x29 or finalized != b"\x02\0\0\0":
        _reject("新增导出需要现代已完成区块的完整 Data3D 高度及生物群系记录。")
    if make_chunk_key(cx, cz, None, b"-") in records:
        _reject("区块同时含旧版高度记录，暂不支持新增导出。")
    columns = _column_occupancy(subchunks, state_reader)
    surfaces = columns.check(data, cx, cz, "ADDITION_HEIGHT_UNSUPPORTED")
    return key, data, columns, surfaces


def prepare_height_updates(
    records: Mapping[bytes, bytes], changes: list[dict[str, Any]],
    state_reader: Callable[[Any], dict[str, Any]],
) -> dict[bytes, bytes]:
    """Prove baseline heights, overlay changes, then fully rescan affected columns."""
    grouped: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for change in changes:
        x, y, z = change["pos"]
        if not -64 <= y <= 319:
            _reject("高度更新仅支持主世界 -64 至 319 的有效高度。")
        grouped.setdefault((x // 16, z // 16), []).append(change)
    subchunks: dict[tuple[int, int], list[tuple[int, bytes]]] = {key: [] for key in grouped}
    for key, value in records.items():
        parsed = parse_chunk_key(key)
        if parsed and parsed.dimension_id is None and parsed.subchunk_y is not None:
            coords = parsed.cx, parsed.cz
            if coords in subchunks:
                subchunks[coords].append((parsed.subchunk_y, value))
    updates = {}
    for (cx, cz), selected in grouped.items():
        key, data, columns, surfaces = checked_columns(records, cx, cz, subchunks[cx, cz], state_reader)
        # The original cover remains physically occupied. Only discount it in
        # the height calculation, and only while its support and cover stay intact.
        touched = {}
        for change in selected:
            x, y, z = change["pos"]
            i = (z & 15) * 16 + (x & 15)
            # Height-only callers provide a position for a proposed addition.
            touched.setdefault(i, {})[y] = change.get("after", {"name": "minecraft:__occupied__"})
        output = bytearray(data)
        for i, edits in touched.items():
            column = columns.occupied[i]
            surface = surfaces[i]
            top = max(column, default=-65)
            if surface < top and not any(surface <= y <= top for y in edits):
                column = {y: state for y, state in column.items() if y <= surface}
            for y, state in edits.items():
                if state["name"] == "minecraft:air":
                    column.pop(y, None)
                else:
                    column[y] = state
            height = max(column, default=-65) + 65
            output[i * 2:i * 2 + 2] = height.to_bytes(2, "little")
        if bytes(output) != data:
            updates[key] = bytes(output)
    return updates


def _column_occupancy(subchunks, state_reader):
    occupied = ChunkColumns()
    for cy, raw in subchunks:
        try:
            subchunk = parse_subchunk(raw, cy)
            if not writable_storage(subchunk, cy) or not -4 <= cy <= 19:
                _reject("高度核验仅支持坐标一致的 v9 且附加层全为空气的区块。")
            occupied.add(subchunk, state_reader)
        except PluginWorldExportError:
            raise
        except Exception as exc:
            raise PluginWorldExportError("ADDITION_HEIGHT_UNSUPPORTED", "无法独立核验目标区块高度。") from exc
    return occupied


def _reject(message):
    raise PluginWorldExportError("ADDITION_HEIGHT_UNSUPPORTED", message)
