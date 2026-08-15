from __future__ import annotations

import copy
import math
import struct
from dataclasses import dataclass
from io import BytesIO
from typing import Iterable

from core.bedrock_db import DIMENSION_IDS, dimension_id, make_chunk_key, parse_chunk_key
from core.bedrock_nbt import (
    ByteTag,
    CompoundTag,
    IntTag,
    ListTag,
    NamedTag,
    ReadContext,
    StringTag,
    load_many,
)
from core.constants import normalize_dimension


SUPPORTED_SUBCHUNK_VERSIONS = {1, 8, 9}
AIR_BLOCKS = {
    "minecraft:air",
    "minecraft:cave_air",
    "minecraft:void_air",
}


@dataclass
class BlockStorage:
    runtime_flag: int
    indices: list[int]
    palette: list[NamedTag]


@dataclass
class SubchunkData:
    version: int
    cy: int
    storages: list[BlockStorage]


@dataclass(frozen=True)
class ChestSpec:
    x: int
    y: int
    z: int
    name: str
    items: ListTag


@dataclass(frozen=True)
class ChestWorldEdits:
    updates: dict[bytes, bytes]
    changed_chunks: tuple[tuple[int, int], ...]


def _tag_bytes(tag: NamedTag) -> bytes:
    buffer = BytesIO()
    tag.save_to(buffer, compressed=False, little_endian=True)
    return buffer.getvalue()


def _block_name(tag: NamedTag) -> str:
    return tag.compound.get_string("name").py_str


def _decode_indices(payload: bytes, bits: int) -> list[int]:
    if bits <= 0:
        return [0] * 4096
    values_per_word = 32 // bits
    word_count = math.ceil(4096 / values_per_word)
    byte_count = word_count * 4
    if len(payload) < byte_count:
        raise ValueError("子区块方块索引数据不完整。")
    words = struct.unpack("<" + "I" * word_count, payload[:byte_count])
    mask = (1 << bits) - 1
    values: list[int] = []
    for word in words:
        for offset in range(values_per_word):
            values.append((word >> (offset * bits)) & mask)
            if len(values) == 4096:
                return values
    return values


def _parse_storage(data: bytes) -> tuple[BlockStorage, bytes]:
    if not data:
        raise ValueError("子区块包含空的方块存储层。")
    header = data[0]
    bits = header >> 1
    runtime_flag = header & 1
    if bits == 0:
        word_count_candidates = (0,)
    else:
        values_per_word = 32 // bits
        word_count_candidates = tuple(dict.fromkeys((math.ceil(4096 / values_per_word), 4096 // values_per_word)))
    last_error: Exception | None = None
    for word_count in word_count_candidates:
        packed_end = 1 + word_count * 4
        try:
            if len(data) < packed_end:
                continue
            if bits == 0:
                palette_len = 1
                palette_offset = packed_end
            else:
                if len(data) < packed_end + 4:
                    continue
                palette_len = struct.unpack("<I", data[packed_end : packed_end + 4])[0]
                palette_offset = packed_end + 4
            if not 1 <= palette_len <= 4096:
                continue
            context = ReadContext()
            palette = load_many(
                data[palette_offset:],
                compressed=False,
                count=palette_len,
                little_endian=True,
                read_context=context,
            )
            if len(palette) != palette_len or not all(isinstance(tag, NamedTag) for tag in palette):
                continue
            remaining = data[palette_offset + context.offset :]
            indices = _decode_indices(data[1:packed_end], bits)
            if max(indices, default=0) >= palette_len:
                continue
            return BlockStorage(runtime_flag, indices, list(palette)), remaining
        except Exception as exc:
            last_error = exc
    if last_error:
        raise ValueError("无法解析子区块方块存储层。") from last_error
    raise ValueError("无法解析子区块方块存储层。")


def parse_subchunk(data: bytes, key_cy: int) -> SubchunkData:
    if not data:
        raise ValueError("目标子区块为空。")
    version = data[0]
    if version not in SUPPORTED_SUBCHUNK_VERSIONS:
        raise ValueError(f"目标子区块版本 {version} 暂不支持安全写入。")
    if version == 1:
        storage_count, offset, cy = 1, 1, key_cy
    elif version == 8:
        if len(data) < 2:
            raise ValueError("目标子区块头部不完整。")
        storage_count, offset, cy = data[1], 2, key_cy
    else:
        if len(data) < 3:
            raise ValueError("目标子区块头部不完整。")
        storage_count, offset = data[1], 3
        cy = struct.unpack("b", data[2:3])[0]
    payload = data[offset:]
    storages: list[BlockStorage] = []
    for _ in range(storage_count):
        storage, payload = _parse_storage(payload)
        storages.append(storage)
    if payload:
        raise ValueError("目标子区块末尾含有无法识别的数据，已拒绝覆盖。")
    if not storages:
        raise ValueError("目标子区块没有方块存储层。")
    return SubchunkData(version, cy, storages)


def _bits_for_palette(size: int) -> int:
    if size <= 1:
        return 0
    required = max(1, math.ceil(math.log2(size)))
    for candidate in (1, 2, 3, 4, 5, 6, 8, 16):
        if candidate >= required:
            return candidate
    raise ValueError("子区块调色板过大。")


def _encode_storage(storage: BlockStorage) -> bytes:
    if len(storage.indices) != 4096 or not storage.palette:
        raise ValueError("无法编码不完整的方块存储层。")
    bits = _bits_for_palette(len(storage.palette))
    output = bytearray([(bits << 1) | (storage.runtime_flag & 1)])
    if bits > 0:
        values_per_word = 32 // bits
        mask = (1 << bits) - 1
        for start in range(0, 4096, values_per_word):
            word = 0
            for offset, value in enumerate(storage.indices[start : start + values_per_word]):
                if value < 0 or value >= len(storage.palette):
                    raise ValueError("方块索引超出调色板范围。")
                word |= (value & mask) << (offset * bits)
            output.extend(struct.pack("<I", word))
        output.extend(struct.pack("<I", len(storage.palette)))
    output.extend(b"".join(_tag_bytes(tag) for tag in storage.palette))
    return bytes(output)


def encode_subchunk(subchunk: SubchunkData) -> bytes:
    if subchunk.version == 1:
        header = bytes([1])
    elif subchunk.version == 8:
        header = bytes([8, len(subchunk.storages)])
    elif subchunk.version == 9:
        header = bytes([9, len(subchunk.storages)]) + struct.pack("b", subchunk.cy)
    else:
        raise ValueError(f"不支持编码子区块版本 {subchunk.version}。")
    return header + b"".join(_encode_storage(storage) for storage in subchunk.storages)


def _local_index(x: int, y: int, z: int) -> int:
    return (x & 15) * 256 + (z & 15) * 16 + (y & 15)


def _safe_get(db, key: bytes) -> bytes | None:
    try:
        return db.get(key)
    except Exception:
        return None


def _find_chest_templates(db, dim_id: int | None) -> tuple[NamedTag, NamedTag]:
    palette_template: NamedTag | None = None
    entity_template: NamedTag | None = None
    for key, value in db.iterate():
        parsed = parse_chunk_key(key)
        if parsed is None or parsed.dimension_id != dim_id:
            continue
        if palette_template is None and parsed.subchunk_y is not None:
            try:
                subchunk = parse_subchunk(value, parsed.subchunk_y)
                palette_template = next(
                    (copy.deepcopy(tag) for storage in subchunk.storages for tag in storage.palette if _block_name(tag) == "minecraft:chest"),
                    None,
                )
            except Exception:
                pass
        if entity_template is None and parsed.suffix == b"1":
            try:
                for tag in load_many(value, compressed=False, little_endian=True):
                    if not isinstance(tag, NamedTag):
                        continue
                    entity_id = tag.compound.get_string("id").py_str.lower()
                    if entity_id in {"chest", "minecraft:chest"}:
                        entity_template = copy.deepcopy(tag)
                        break
            except Exception:
                pass
        if palette_template is not None and entity_template is not None:
            return palette_template, entity_template
    missing = []
    if palette_template is None:
        missing.append("箱子方块调色板")
    if entity_template is None:
        missing.append("箱子方块实体")
    raise ValueError(f"当前维度找不到{'和'.join(missing)}模板。请先在该维度放置并关闭一个普通单箱，再重新导入。")


def _entity_coords(tag: NamedTag) -> tuple[int, int, int] | None:
    try:
        return tuple(int(tag.compound[name].py_int) for name in ("x", "y", "z"))  # type: ignore[return-value]
    except Exception:
        return None


def _make_chest_entity(template: NamedTag, spec: ChestSpec) -> NamedTag:
    tag = copy.deepcopy(template)
    root = tag.compound
    for key in ("pairlead", "pairx", "pairz", "LootTable", "LootTableSeed"):
        root.pop(key, None)
    root["id"] = StringTag("Chest")
    root["x"] = IntTag(spec.x)
    root["y"] = IntTag(spec.y)
    root["z"] = IntTag(spec.z)
    root["CustomName"] = StringTag(spec.name)
    root["Items"] = copy.deepcopy(spec.items)
    root.setdefault("isMovable", ByteTag(1))
    return tag


def build_chest_world_edits(db, dimension: str, specs: Iterable[ChestSpec]) -> ChestWorldEdits:
    specs = tuple(specs)
    if not specs:
        return ChestWorldEdits({}, ())
    positions = {(spec.x, spec.y, spec.z) for spec in specs}
    if len(positions) != len(specs):
        raise ValueError("箱子坐标发生重复。")
    normalized_dimension = normalize_dimension(dimension)
    if normalized_dimension not in DIMENSION_IDS:
        raise ValueError(f"暂不支持向自定义维度 {dimension!r} 写入箱子。")
    dim_id = dimension_id(normalized_dimension)
    palette_template, entity_template = _find_chest_templates(db, dim_id)
    subchunks: dict[bytes, SubchunkData] = {}
    entity_records: dict[bytes, list[NamedTag]] = {}
    changed_chunks: set[tuple[int, int]] = set()

    for spec in specs:
        cx, cz, cy = spec.x // 16, spec.z // 16, spec.y // 16
        if cy < -128 or cy > 127:
            raise ValueError(f"Y={spec.y} 超出可编码范围。")
        subchunk_key = make_chunk_key(cx, cz, dim_id, b"/" + struct.pack("b", cy))
        if subchunk_key not in subchunks:
            raw = _safe_get(db, subchunk_key)
            if raw is None:
                raise ValueError(f"坐标 ({spec.x}, {spec.y}, {spec.z}) 所在子区块不存在，请先在游戏中生成该区域。")
            subchunks[subchunk_key] = parse_subchunk(raw, cy)
        subchunk = subchunks[subchunk_key]
        if subchunk.cy != cy:
            raise ValueError(
                f"坐标 ({spec.x}, {spec.y}, {spec.z}) 的子区块键 Y={cy} 与记录内 Y={subchunk.cy} 不一致，已拒绝覆盖。"
            )
        storage = subchunk.storages[0]
        index = _local_index(spec.x, spec.y, spec.z)
        current_palette_index = storage.indices[index]
        current_name = _block_name(storage.palette[current_palette_index])
        if current_name not in AIR_BLOCKS:
            raise ValueError(f"目标坐标 ({spec.x}, {spec.y}, {spec.z}) 不是空气，而是 {current_name}。")

        chest_palette_index = next((i for i, tag in enumerate(storage.palette) if _block_name(tag) == "minecraft:chest"), None)
        if chest_palette_index is None:
            storage.palette.append(copy.deepcopy(palette_template))
            chest_palette_index = len(storage.palette) - 1
        storage.indices[index] = chest_palette_index

        entity_key = make_chunk_key(cx, cz, dim_id, b"1")
        if entity_key not in entity_records:
            raw_entities = _safe_get(db, entity_key) or b""
            try:
                entity_records[entity_key] = [tag for tag in load_many(raw_entities, compressed=False, little_endian=True) if isinstance(tag, NamedTag)]
            except Exception as exc:
                raise ValueError(f"区块 ({cx}, {cz}) 的方块实体记录无法安全解析。") from exc
        if any(_entity_coords(tag) == (spec.x, spec.y, spec.z) for tag in entity_records[entity_key]):
            raise ValueError(f"目标坐标 ({spec.x}, {spec.y}, {spec.z}) 已有方块实体。")
        entity_records[entity_key].append(_make_chest_entity(entity_template, spec))
        changed_chunks.add((cx, cz))

    updates = {key: encode_subchunk(value) for key, value in subchunks.items()}
    for key, tags in entity_records.items():
        updates[key] = b"".join(_tag_bytes(tag) for tag in tags)
    return ChestWorldEdits(updates, tuple(sorted(changed_chunks)))
