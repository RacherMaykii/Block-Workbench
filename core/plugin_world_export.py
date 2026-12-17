"""Conservative Bedrock patching for isolated plugin export copies."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Callable, Mapping

from core.bedrock_db import dimension_id, make_chunk_key, parse_chunk_key
from core.plugin_entity_protection import entity_protection, _block_name
from core.plugin_fixture_states import PLANTS
from core.plugin_storage import writable_storage, encode_primary, unchanged_storage
from core.block_editor import parse_subchunk
from core.leveldb_backend import open_leveldb
from core.plugin_cube_states import cube_raw_state_error, cube_state_error


G0_SOLID_CUBES = frozenset({"minecraft:stone", "minecraft:dirt", "minecraft:cobblestone"})
StateReader = Callable[[Any], dict[str, Any]]
StateKey = Callable[[dict[str, Any]], str]


class PluginWorldExportError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class _Target:
    position: tuple[int, int, int]
    local_index: int
    palette_index: int
    expected_after: str


@dataclass(frozen=True)
class _Plan:
    key: bytes
    cy: int
    targets: tuple[_Target, ...]


def assess_g0_patch(
    world: Path,
    dimension: str,
    changes: list[dict[str, Any]],
    state_reader: StateReader,
    state_key: StateKey,
) -> dict[str, Any]:
    records = _read_records(world)
    errors, plans = _plan(records, dimension, changes, state_reader, state_key)
    return {
        "eligible": not errors,
        "code": "ELIGIBLE" if not errors else "EXPORT_PATCH_INELIGIBLE",
        "errors": errors,
        "policy": {
            "id": "g0-existing-palette-opaque-substitution/v1",
            "allowed_blocks": sorted(G0_SOLID_CUBES),
            "air_addition_or_removal": False,
            "subchunk_version": 9,
            "writable_storage_layers": [0], "extra_layers": "preserve_exact_air_only",
            "block_entity_chunks": "verified-containers-signs-furnaces-and-neighbours",
        },
        "change_count": len(changes),
        "affected_subchunks": [_subchunk_json(plan.key, plan.cy) for plan in plans],
    }


def apply_g0_patch(
    world: Path,
    dimension: str,
    changes: list[dict[str, Any]],
    state_reader: StateReader,
    state_key: StateKey,
) -> dict[str, Any]:
    before = _read_records(world)
    errors, plans = _plan(before, dimension, changes, state_reader, state_key)
    if errors:
        raise PluginWorldExportError("EXPORT_PATCH_INELIGIBLE", errors[0]["message"])
    updates: dict[bytes, bytes] = {}
    for plan in plans:
        subchunk = parse_subchunk(before[plan.key], plan.cy)
        for target in plan.targets:
            subchunk.storages[0].indices[target.local_index] = target.palette_index
        updates[plan.key] = encode_primary(subchunk, before[plan.key])
    db = _open_db(world)
    try:
        db.put_batch(updates)
    except Exception as exc:
        raise PluginWorldExportError("EXPORT_DB_WRITE_FAILED", "无法原子写入隔离导出副本。") from exc
    finally:
        _close_db(db)
    after = _read_records(world)
    _verify_records(before, after, plans, state_reader, state_key)
    return {
        "logical_records_before": len(before),
        "logical_records_after": len(after),
        "changed_keys": sorted(plan.key.hex() for plan in plans),
        "only_declared_subchunk_keys_changed": True,
        "palette_tags_unchanged": True,
        "other_indices_unchanged": True,
        "independent_reopen_readback": True,
    }


def non_database_manifest(world: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for item in sorted(world.rglob("*")):
        if item.is_symlink() or item.is_junction():
            raise PluginWorldExportError("UNSAFE_WORLD_LAYOUT", "导出副本中不能包含符号链接或目录联接。")
        if not item.is_file() or item.relative_to(world).parts[0] == "db":
            continue
        digest = hashlib.sha256(item.read_bytes()).hexdigest()
        files.append({"path": item.relative_to(world).as_posix(), "bytes": item.stat().st_size, "sha256": digest})
    return files


def _read_records(world: Path) -> dict[bytes, bytes]:
    db = _open_db(world)
    try:
        return {key: value for key, value in db.iterate()}
    except Exception as exc:
        raise PluginWorldExportError("EXPORT_DB_READ_FAILED", "无法读取隔离导出副本。") from exc
    finally:
        _close_db(db)


def _open_db(world: Path):
    try:
        return open_leveldb(world / "db", create_if_missing=False)
    except Exception as exc:
        raise PluginWorldExportError("EXPORT_DB_OPEN_FAILED", "无法打开隔离导出副本数据库。") from exc


def _close_db(db: Any) -> None:
    try:
        db.close()
    except Exception:
        pass


def _plan(
    records: Mapping[bytes, bytes],
    dimension: str,
    changes: list[dict[str, Any]],
    state_reader: StateReader,
    state_key: StateKey,
) -> tuple[list[dict[str, Any]], list[_Plan]]:
    if dimension != "minecraft:overworld":
        return [_error("EXPORT_DIMENSION_UNSUPPORTED", "G0 导出仅支持主世界。")], []
    if not changes:
        return [_error("EMPTY_PATCH", "导出至少需要一项实际方块变更。")], []
    dim_id = dimension_id(dimension)
    points = [tuple(change["pos"]) for change in changes]
    box = (tuple(min(p[i] for p in points) for i in range(3)),
           tuple(max(p[i] for p in points) + 1 for i in range(3)))
    protection = entity_protection(records, dimension, box)
    locked = {tuple(p) for p in protection["locked_chunks"]}
    protected = {tuple(p) for p in protection["positions"]}
    grouped: dict[bytes, list[dict[str, Any]]] = {}
    coordinates: dict[bytes, int] = {}
    for change in changes:
        position = tuple(change["pos"])
        x, y, z = position
        cx, cy, cz = x // 16, y // 16, z // 16
        key = make_chunk_key(cx, cz, dim_id, b"/" + bytes([cy & 0xFF]))
        grouped.setdefault(key, []).append(change)
        coordinates[key] = cy
    errors: list[dict[str, Any]] = []
    plans: list[_Plan] = []
    neighbor_cache = {}
    for key, selected in sorted(grouped.items()):
        cy = coordinates[key]
        parsed = parse_chunk_key(key)
        assert parsed is not None
        if (parsed.cx, parsed.cz) in locked or any(tuple(change["pos"]) in protected for change in selected):
            errors.append(_error("BLOCK_ENTITY_CHUNK", "目标位置受方块实体保护，或区块内存在无法核实的实体记录。"))
            continue
        raw = records.get(key)
        if raw is None:
            errors.append(_error("MISSING_SUBCHUNK", "目标子区块记录不存在。"))
            continue
        try:
            subchunk = parse_subchunk(raw, cy)
        except Exception:
            errors.append(_error("UNSUPPORTED_SUBCHUNK", "目标子区块无法安全解码。"))
            continue
        if not writable_storage(subchunk, cy):
            errors.append(_error("UNSUPPORTED_SUBCHUNK_SHAPE", "G0 导出仅支持坐标一致的 v9 且附加层全为空气的子区块。"))
            continue
        storage = subchunk.storages[0]
        try:
            palette_keys = [state_key(state_reader(tag)) for tag in storage.palette]
        except Exception:
            errors.append(_error("INVALID_PALETTE_STATE", "目标子区块调色板状态不完整。"))
            continue
        targets: list[_Target] = []
        for change in selected:
            position = tuple(change["pos"])
            before, after = change["before"], change["after"]
            if before["name"] not in G0_SOLID_CUBES or after["name"] not in G0_SOLID_CUBES:
                errors.append(_error("UNPROVEN_BLOCK_TRANSITION", "G0 导出仅允许 stone/dirt/cobblestone 之间的占用方块替换。", position))
                continue
            state_error = cube_state_error(before) or cube_state_error(after)
            if state_error is not None:
                errors.append(_error(*state_error, position))
                continue
            before_key, after_key = state_key(before), state_key(after)
            if before_key == after_key:
                errors.append(_error("NO_OP_CHANGE", "导出变更不能是无操作。", position))
                continue
            index = _local_index(*position)
            if palette_keys[storage.indices[index]] != before_key:
                errors.append(_error("BEFORE_MISMATCH", "导出前状态与目标子区块不一致。", position))
                continue
            raw_error = cube_raw_state_error(storage.palette[storage.indices[index]].compound)
            if raw_error is not None:
                errors.append(_error(*raw_error, position))
                continue
            try:
                palette_index = palette_keys.index(after_key)
            except ValueError:
                errors.append(_error("AFTER_STATE_NOT_IN_TARGET_PALETTE", "目标状态不在同一子区块的现有调色板中。", position))
                continue
            raw_error = cube_raw_state_error(storage.palette[palette_index].compound)
            if raw_error is not None:
                errors.append(_error(*raw_error, position))
                continue
            if before["name"] == "minecraft:dirt":
                x, y, z = position
                above_key = make_chunk_key(x // 16, z // 16, dim_id, b"/" + bytes([((y + 1) // 16) & 255]))
                if above_key in records:
                    try:
                        above = _block_name(records, dim_id, (x, y + 1, z), neighbor_cache)
                    except Exception:
                        errors.append(_error("PLANT_CONTEXT_UNKNOWN", "无法核实泥土上方的方块。", position))
                        continue
                    if above in PLANTS:
                        errors.append(_error("PLANT_SOIL_REQUIRED", "替换泥土会破坏上方花草的支撑。", position))
                        continue
            targets.append(_Target(position, index, palette_index, after_key))
        if targets:
            plans.append(_Plan(key, cy, tuple(targets)))
    return errors, plans


def _verify_records(before: Mapping[bytes, bytes], after: Mapping[bytes, bytes], plans: list[_Plan], state_reader: StateReader, state_key: StateKey) -> None:
    if set(before) != set(after):
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入增删了逻辑数据库记录。")
    expected = {plan.key for plan in plans}
    changed = {key for key in before if before[key] != after[key]}
    if changed != expected:
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入修改了未声明记录或漏写目标记录。")
    for plan in plans:
        old = parse_subchunk(before[plan.key], plan.cy)
        new = parse_subchunk(after[plan.key], plan.cy)
        if old.version != 9 or new.version != 9 or old.cy != plan.cy or new.cy != plan.cy:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标子区块结构发生变化。")
        if not unchanged_storage(before[plan.key], after[plan.key], old, new):
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标子区块存储层结构或附加层字节发生变化。")
        old_storage, new_storage = old.storages[0], new.storages[0]
        if len(old_storage.indices) != 4096 or len(new_storage.indices) != 4096:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标子区块索引数量发生变化。")
        if [_tag_bytes(tag) for tag in old_storage.palette] != [_tag_bytes(tag) for tag in new_storage.palette]:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入改变了调色板标签。")
        targets = {item.local_index: item for item in plan.targets}
        for index, (old_index, new_index) in enumerate(zip(old_storage.indices, new_storage.indices)):
            if index not in targets and old_index != new_index:
                raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入改变了未声明方块索引。")
            if index in targets and state_key(state_reader(new_storage.palette[new_index])) != targets[index].expected_after:
                raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标方块读回状态不一致。")


def _local_index(x: int, y: int, z: int) -> int:
    return (x & 15) * 256 + (z & 15) * 16 + (y & 15)


def _tag_bytes(tag: Any) -> bytes:
    buffer = BytesIO()
    tag.save_to(buffer, compressed=False, little_endian=True)
    return buffer.getvalue()


def _subchunk_json(key: bytes, cy: int) -> dict[str, Any]:
    parsed = parse_chunk_key(key)
    assert parsed is not None
    return {"chunk": [parsed.cx, parsed.cz], "subchunk_y": cy, "key_hex": key.hex()}


def _error(code: str, message: str, position: tuple[int, int, int] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "message": message}
    if position is not None:
        result["pos"] = list(position)
    return result
