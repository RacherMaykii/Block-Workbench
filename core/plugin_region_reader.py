"""Shared strict and preview-only Bedrock region decoding."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.bedrock_db import dimension_id, make_chunk_key, parse_chunk_key
from core.block_editor import parse_subchunk
from core.leveldb_backend import open_leveldb
from core.plugin_entity_protection import entity_protection
from core.plugin_storage import air_layer
from core.plugin_addition_height import checked_columns
from core.plugin_omitted_creation import proven_air_layers
from core.plugin_world_export import PluginWorldExportError


StateReader = Callable[[Any], dict[str, Any]]
Box = tuple[tuple[int, int, int], tuple[int, int, int]]
_AIR_NAMES = frozenset({"minecraft:air", "minecraft:cave_air", "minecraft:void_air"})


class PluginRegionReadError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RegionReadResult:
    blocks: list[tuple[tuple[int, int, int], dict[str, Any], str | None]]
    excluded_regions: list[dict[str, Any]]
    diagnostics: dict[str, Any]
    entity_protection: dict[str, Any] = field(default_factory=dict)
    preflight: dict[str, Any] = field(default_factory=dict)


def read_region_copy(
    world_copy: Path,
    dimension: str,
    box: Box,
    state_reader: StateReader,
    *,
    allow_omitted_layers: bool,
    preflight: bool = False,
) -> RegionReadResult:
    dim_id = dimension_id(dimension)
    chunk_records: dict[tuple[int, int], dict[int, bytes]] = {}
    chunk_metadata: dict[tuple[int, int], dict[bytes, bytes]] = {}
    entity_records = {}
    known_chunks: set[tuple[int, int]] = set()
    try:
        db = open_leveldb(world_copy / "db", create_if_missing=False)
    except Exception as exc:
        raise PluginRegionReadError("BASELINE_DB_OPEN_FAILED", "无法打开冻结基线的数据库。") from exc
    try:
        try:
            for key, value in db.iterate():
                parsed = parse_chunk_key(key)
                if parsed is None or parsed.dimension_id != dim_id:
                    continue
                coords = (parsed.cx, parsed.cz)
                if parsed.subchunk_y is not None or parsed.suffix in (b"1", b"+", b",", b"-", b"6"):
                    entity_records[key] = value
                known_chunks.add(coords)
                if parsed.subchunk_y is None:
                    chunk_metadata.setdefault(coords, {})[parsed.suffix] = value
                else:
                    chunk_records.setdefault(coords, {})[parsed.subchunk_y] = value
        except Exception as exc:
            raise PluginRegionReadError("BASELINE_DB_READ_FAILED", "读取冻结基线的区块记录失败。") from exc
    finally:
        try:
            db.close()
        except Exception:
            pass

    minimum, maximum = box
    requested_chunks = {
        (cx, cz)
        for cx in range(minimum[0] // 16, (maximum[0] - 1) // 16 + 1)
        for cz in range(minimum[2] // 16, (maximum[2] - 1) // 16 + 1)
    }
    missing_chunks = sorted(requested_chunks - known_chunks)
    if missing_chunks:
        cx, cz = missing_chunks[0]
        raise PluginRegionReadError("MISSING_CHUNK", f"区块 ({cx}, {cz}) 没有记录，不能把未生成区块当作空气。")

    decoded: dict[tuple[int, int, int], Any | None] = {}
    omitted: set[tuple[int, int, int]] = set()
    creatable_air: dict[tuple[int, int, int], dict[str, Any]] = {}
    sampled_air: dict[str, Any] | None = None
    ignored_air_storage_layers = 0
    subchunks_with_ignored_air_storage = 0
    issues, preserved, source_errors = [], [], {}
    proof_errors = {}
    for cx, cz in sorted(requested_chunks):
        proof = None
        for cy in range(minimum[1] // 16, (maximum[1] - 1) // 16 + 1):
            key = (cx, cz, cy)
            encoded = chunk_records.get((cx, cz), {}).get(cy)
            if encoded is None:
                if allow_omitted_layers and dimension == "minecraft:overworld" and proof is None:
                    try:
                        tag, _, layers = proven_air_layers(entity_records, cx, cz, state_reader)
                        proof = (state_reader(tag), layers)
                    except PluginWorldExportError as exc:
                        proof_errors[cx, cz] = str(exc)
                        proof = (None, set())
                if proof and cy in proof[1]:
                    creatable_air[key] = proof[0]
                elif not allow_omitted_layers or not _known_modern_omitted_air(
                    dimension, cy, chunk_records.get((cx, cz), {}), chunk_metadata.get((cx, cz), {})
                ):
                    raise PluginRegionReadError(
                        "MISSING_SUBCHUNK",
                        f"子区块 ({cx}, {cy}, {cz}) 缺失，且没有满足预览占位所需的现代已完成区块证据。",
                    )
                decoded[key] = None
                omitted.add(key)
                continue
            try:
                subchunk = parse_subchunk(encoded, cy)
            except Exception as exc:
                raise PluginRegionReadError("UNSUPPORTED_SUBCHUNK", f"子区块 ({cx}, {cy}, {cz}) 无法安全读取。") from exc
            if subchunk.cy != cy:
                raise PluginRegionReadError(
                    "SUBCHUNK_COORDINATE_MISMATCH", f"子区块 ({cx}, {cy}, {cz}) 的记录坐标不一致。"
                )
            if len(subchunk.storages) != 1:
                extras = subchunk.storages[1:]
                if not allow_omitted_layers:
                    raise PluginRegionReadError(
                        "EXTRA_STORAGE_LAYER", f"子区块 ({cx}, {cy}, {cz}) 含有额外存储层，严格读取拒绝合成结果。"
                    )
                if not all(air_layer(storage) for storage in extras):
                    raise PluginRegionReadError(
                        "EXTRA_STORAGE_LAYER",
                        f"子区块 ({cx}, {cy}, {cz}) 的附加存储层含有实际非空气方块或无法核实的状态，请避开该子区块。",
                    )
                preserved.append([cx, cy, cz])
                ignored_air_storage_layers += len(extras)
                subchunks_with_ignored_air_storage += 1
            decoded[key] = subchunk
            if sampled_air is None:
                for tag in subchunk.storages[0].palette:
                    try:
                        state = state_reader(tag)
                    except Exception:
                        continue
                    if state["name"] in _AIR_NAMES:
                        sampled_air = state
                        break

        if preflight and dimension == "minecraft:overworld" and not (proof and proof[0]):
            try:
                checked_columns(entity_records, cx, cz, chunk_records.get((cx, cz), {}).items(), state_reader)
            except PluginWorldExportError as exc:
                issues.append({"chunk": [cx, cz], "code": exc.code, "reason": str(exc)})
    if preflight:
        from core.plugin_preflight import source_restriction
        cache = {}
    placeholder_state = dict(sampled_air or {"name": "minecraft:air", "states": {}, "version": 1})
    blocks: list[tuple[tuple[int, int, int], dict[str, Any], str | None]] = []
    for x in range(minimum[0], maximum[0]):
        for y in range(minimum[1], maximum[1]):
            for z in range(minimum[2], maximum[2]):
                cx, cy, cz = x // 16, y // 16, z // 16
                subchunk = decoded[(cx, cz, cy)]
                if subchunk is None:
                    air = creatable_air.get((cx, cz, cy))
                    blocks.append(((x, y, z), air if air is not None else placeholder_state,
                                   "creatable_air" if air is not None else "omitted_layer"))
                    continue
                storage = subchunk.storages[0]
                index = (x & 15) * 256 + (z & 15) * 16 + (y & 15)
                try:
                    tag = storage.palette[storage.indices[index]]
                    state = state_reader(tag)
                except Exception as exc:
                    raise PluginRegionReadError(
                        "INVALID_PALETTE_STATE", f"子区块 ({cx}, {cy}, {cz}) 的方块状态无法转换。"
                    ) from exc
                if preflight and state["name"] != "minecraft:air":
                    slot = id(tag)
                    if slot not in cache:
                        cache[slot] = source_restriction(state, tag.compound)
                    if cache[slot]:
                        source_errors[(x, y, z)] = cache[slot]
                blocks.append(((x, y, z), state, None))

    excluded = []
    for item in sorted(omitted - creatable_air.keys()):
        area = _omitted_box(item, box)
        if item[:2] in proof_errors:
            area["reason"] = proof_errors[item[:2]]
        excluded.append(area)
    placeholders = sum(1 for _, _, status in blocks if status is not None)
    diagnostics = {
        "complete": not omitted,
        "decoded_blocks": len(blocks) - placeholders,
        "placeholder_blocks": placeholders,
        "omitted_subchunks": len(omitted),
        "creatable_subchunks": len(creatable_air),
        "creation_air_source": "same_chunk_palette",
        "ignored_air_storage_layers": ignored_air_storage_layers,
        "subchunks_with_ignored_air_storage": subchunks_with_ignored_air_storage,
        "placeholder_state_source": "sampled_palette" if sampled_air is not None else "fallback_minecraft_air_v1",
    }
    protection = entity_protection(entity_records, dimension, box, explain=True)
    details = {"restricted_chunks": issues, "preserved_extra_layers": preserved,
               "source_errors": source_errors} if preflight else {}
    return RegionReadResult(blocks, excluded, diagnostics, protection, details)


def _known_modern_omitted_air(
    dimension: str,
    missing_cy: int,
    subchunks: dict[int, bytes],
    metadata: dict[bytes, bytes],
) -> bool:
    if dimension != "minecraft:overworld" or not subchunks:
        return False
    data_3d = metadata.get(b"+")
    version = metadata.get(b",")
    finalized = metadata.get(b"6")
    modern = bool(
        data_3d is not None
        and len(data_3d) >= 512
        and version
        and version[0] >= 0x29
        and finalized is not None
        and len(finalized) >= 4
        and int.from_bytes(finalized[:4], "little", signed=True) == 2
        and all(value[:1] == b"\x09" for value in subchunks.values())
    )
    if not modern or data_3d is None:
        return False
    heights = [int.from_bytes(data_3d[offset : offset + 2], "little") for offset in range(0, 512, 2)]
    return max(heights) < missing_cy * 16 + 65


def _omitted_box(item: tuple[int, int, int], box: Box) -> dict[str, Any]:
    cx, cz, cy = item
    low = [max(box[0][0], cx * 16), max(box[0][1], cy * 16), max(box[0][2], cz * 16)]
    high = [min(box[1][0], (cx + 1) * 16), min(box[1][1], (cy + 1) * 16), min(box[1][2], (cz + 1) * 16)]
    return {
        "min": low,
        "max": high,
        "code": "OMITTED_SUBCHUNK",
        "reason": "现代已完成区块省略了该子区块记录；仅为预览提供空气占位，禁止作为写入目标。",
    }
