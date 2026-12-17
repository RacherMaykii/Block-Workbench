"""Proof and template recovery for creating modern omitted air subchunks."""

from __future__ import annotations

import copy
from typing import Any, Callable, Mapping

from core.bedrock_db import make_chunk_key
from core.plugin_storage import writable_storage
from core.block_editor import parse_subchunk
from core.plugin_height_columns import ChunkColumns
from core.plugin_entity_protection import _verify_entities
from core.plugin_world_export import PluginWorldExportError, _tag_bytes


def creation_air_tag(
    records: Mapping[bytes, bytes], cx: int, cy: int, cz: int,
    state_reader: Callable[[Any], dict[str, Any]],
) -> Any:
    """Return a proven local air palette tag for one omitted modern subchunk.

    Both preview and export verify local heights and any entity partners
    across chunk boundaries. Per-position protection is enforced separately.
    """
    return creation_air_template(records, cx, cy, cz, state_reader)[0]


def creation_air_template(
    records: Mapping[bytes, bytes], cx: int, cy: int, cz: int,
    state_reader: Callable[[Any], dict[str, Any]],
) -> tuple[Any, int, dict[str, str]]:
    """Return a local air tag, storage flag, and stable source diagnostic."""
    if not -4 <= cy <= 19:
        _reject("省略空气层创建仅支持主世界有效子区块高度。")
    target_key = make_chunk_key(cx, cz, None, b"/" + bytes([cy & 0xFF]))
    if target_key in records:
        _reject("目标子区块已存在，不能作为省略空气层创建。")
    tag, flag, layers = proven_air_layers(records, cx, cz, state_reader)
    if cy not in layers:
        _reject("省略层低于已核验地面或缺少下方区块证据。")
    return copy.deepcopy(tag), flag, {"source": "same_chunk_palette"}


def proven_air_layers(records, cx, cz, state_reader):
    """Return the unique local template and all independently proven missing layers."""
    if make_chunk_key(cx, cz, None, b"1") in records:
        try:
            _verify_entities(records, None, cx, cz, {}, {})
        except Exception as exc:
            raise PluginWorldExportError("BLOCK_ENTITY_CHUNK", "区块实体或配对关系无法核实。") from exc
    data = records.get(make_chunk_key(cx, cz, None, b"+"), b"")
    version = records.get(make_chunk_key(cx, cz, None, b","), b"")
    finalized = records.get(make_chunk_key(cx, cz, None, b"6"), b"")
    if len(data) <= 512 or not version or version[0] < 0x29 or finalized != b"\x02\0\0\0":
        _reject("目标区块没有现代已完成 Data3D 高度和生物群系记录。")
    if make_chunk_key(cx, cz, None, b"-") in records:
        _reject("目标区块同时含旧版高度记录，不能创建省略空气层。")
    subchunks = _decode_chunk_subchunks(records, cx, cz)
    if not subchunks:
        _reject("目标区块没有可独立核验的既有子区块。")
    columns = ChunkColumns()
    try:
        for subchunk in subchunks:
            columns.add(subchunk, state_reader)
    except Exception as exc:
        raise PluginWorldExportError("OMITTED_CREATION_UNSUPPORTED", "目标区块方块状态无法独立核验。") from exc
    surfaces = columns.check(data, cx, cz, "OMITTED_CREATION_UNSUPPORTED")
    # Sparse high writes can leave intervening layers unrecorded. For these
    # require a decoded floor in every column and a verified upper surface.
    # Never infer a gap below the terrain from a height map alone.
    highest = max(max(column, default=-65) for column in columns.occupied)
    floor = max(min(column, default=320) for column in columns.occupied)
    lowest_surface, highest_surface = min(surfaces), max(surfaces)
    present = {sub.cy for sub in subchunks}
    layers = {
        cy for cy in range(-4, 20) if cy not in present and (
            cy * 16 > highest or (
                max(floor, lowest_surface) < cy * 16 and highest_surface >= (cy + 1) * 16
            )
        )
    }
    if len(columns.flags) != 1:
        _reject("目标区块的 v9 主层 storage runtime flag 不一致。")
    runtime_flag = next(iter(columns.flags))
    air_tags = columns.air_tags
    if not air_tags:
        _reject("目标区块没有完整的 minecraft:air 调色板模板。")
    encoded = {_tag_bytes(tag) for tag in air_tags}
    if len(encoded) != 1:
        _reject("目标区块的实际 minecraft:air 模板存在 NBT 编码歧义。")
    return air_tags[0], runtime_flag, layers


def _decode_chunk_subchunks(records: Mapping[bytes, bytes], cx: int, cz: int) -> list[Any]:
    result = []
    # Probe the full signed key space, including invalid Y values, without
    # scanning the entire world for each missing layer.
    prefix = make_chunk_key(cx, cz, None, b"/")
    for cy in range(-128, 128):
        raw = records.get(prefix + bytes([cy & 255]))
        if raw is None:
            continue
        try:
            subchunk = parse_subchunk(raw, cy)
        except Exception as exc:
            raise PluginWorldExportError("OMITTED_CREATION_UNSUPPORTED", "目标区块子区块无法安全解码。") from exc
        if not writable_storage(subchunk, cy) or not -4 <= subchunk.cy <= 19:
            _reject("目标区块仅支持坐标一致的 v9 且附加层全为空气的子区块。")
        result.append(subchunk)
    return result


def _reject(message: str) -> None:
    raise PluginWorldExportError("OMITTED_CREATION_UNSUPPORTED", message)
