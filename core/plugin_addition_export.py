"""Strict Bedrock additions and region-derived shape edits for isolated exports."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from core.bedrock_db import dimension_id, make_chunk_key, parse_chunk_key
from core.plugin_fixture_states import FIXTURES, fixture_raw_error
from core.plugin_limits import MAX_PATCH_CHANGES
from core.plugin_entity_override import prepare_override, entity_updates
from core.plugin_addition_samples import _sample_after_tags
from core.plugin_entity_protection import entity_protection
from core.plugin_storage import writable_storage, encode_primary
from core.block_editor import BlockStorage, SubchunkData, parse_subchunk
from core.plugin_addition_height import prepare_height_updates
from core.plugin_addition_policy import _policy
from core.plugin_block_templates import load_template_catalog
from core.plugin_addition_verify import verify_addition_records
from core.plugin_omitted_creation import creation_air_template
from core.plugin_slab_states import SLAB_ADDITION_BLOCKS, contains_supported_slab
from core.plugin_shape_transforms import (
    RegionBox,
    SUPPORTED_SHAPE_BLOCKS,
    build_shape_tag_catalog,
    is_supported_shape,
    resolve_after_tag,
    uses_shape_policy,
)
from core.plugin_stair_states import STAIR_ADDITION_BLOCKS, contains_supported_stair
from core.plugin_gate_states import GATE_BLOCKS, gate_raw_state_error
from core.plugin_cube_states import CUBE_BLOCKS
from core.plugin_connection_topology import connection_topology_errors
from core.plugin_transition import cube_before_raw_error, resolve_cube_after_tag, transition_error, uses_cube_transition
from core.plugin_world_export import (
    G0_SOLID_CUBES,
    PluginWorldExportError,
    _close_db,
    _open_db,
    _read_records,
    _tag_bytes,
)


ADDITION_BLOCKS = frozenset({
    *G0_SOLID_CUBES,
    "minecraft:smooth_stone",
    "minecraft:stripped_oak_wood",
    "minecraft:white_concrete",
    "minecraft:light_blue_stained_glass",
    "minecraft:black_terracotta",
    "minecraft:sea_lantern",
    *SUPPORTED_SHAPE_BLOCKS,
    *CUBE_BLOCKS,
})
StateReader = Callable[[Any], dict[str, Any]]
StateKey = Callable[[dict[str, Any]], str]


@dataclass(frozen=True)
class _Target:
    position: tuple[int, int, int]
    local_index: int
    expected_after: str
    after_tag: Any
    from_template: bool = False


@dataclass(frozen=True)
class _Plan:
    key: bytes
    cy: int
    targets: tuple[_Target, ...]
    created: bool = False
    air_tag: Any | None = None
    runtime_flag: int = 1


def assess_addition_patch(
    world: Any,
    dimension: str,
    changes: list[dict[str, Any]],
    state_reader: StateReader,
    state_key: StateKey,
    region_box: RegionBox | None = None, overrides=frozenset(),
) -> dict[str, Any]:
    """Assess additions and region-derived shape edits without modifying the copy."""
    records = _read_records(world)
    templates = load_template_catalog(world)
    errors, plans = _plan(records, dimension, changes, state_reader, state_key, region_box, templates.tags, overrides)
    height_updates: dict[bytes, bytes] = {}
    if not errors:
        try:
            height_updates = prepare_height_updates(records, changes, state_reader)
        except PluginWorldExportError as exc:
            errors.append(_error(exc.code, str(exc)))
    return {
        "eligible": not errors,
        "code": "ELIGIBLE" if not errors else "EXPORT_PATCH_INELIGIBLE",
        "errors": errors,
        "policy": _policy(
            any(plan.created for plan in plans),
            contains_supported_slab(changes),
            contains_supported_stair(changes),
            uses_shape_policy(changes),
            uses_cube_transition(changes),
            sum(target.from_template for plan in plans for target in plan.targets),
            ADDITION_BLOCKS,
        ),
        "template_info": templates.info,
        "change_count": len(changes) if isinstance(changes, list) else 0,
        "affected_subchunks": [_subchunk_json(plan.key, plan.cy) for plan in plans],
        "height_update_keys": sorted(key.hex() for key in height_updates),
        "created_subchunk_keys": sorted(plan.key.hex() for plan in plans if plan.created),
    }


def apply_addition_patch(
    world: Any,
    dimension: str,
    changes: list[dict[str, Any]],
    state_reader: StateReader,
    state_key: StateKey,
    region_box: RegionBox | None = None, overrides=frozenset(),
) -> dict[str, Any]:
    """Apply and independently verify additions and sampled shape edits."""
    before = _read_records(world)
    templates = load_template_catalog(world)
    removed = set()
    errors, plans = _plan(before, dimension, changes, state_reader, state_key, region_box, templates.tags, overrides, removed)
    if errors:
        raise PluginWorldExportError("EXPORT_PATCH_INELIGIBLE", errors[0]["message"])
    height_updates = prepare_height_updates(before, changes, state_reader)
    updates = dict(height_updates)
    for plan in plans:
        subchunk = _plan_subchunk(before, plan)
        storage = subchunk.storages[0]
        palette_indices = _append_targets(storage.palette, plan.targets, state_reader, state_key)
        for target in plan.targets:
            storage.indices[target.local_index] = palette_indices[target.expected_after]
        updates[plan.key] = encode_primary(subchunk, before.get(plan.key))
    entities = entity_updates(before, removed)
    updates.update(entities)
    db = _open_db(world)
    try:
        db.put_batch(updates)
    except Exception as exc:
        raise PluginWorldExportError("EXPORT_DB_WRITE_FAILED", "无法原子写入隔离导出副本。") from exc
    finally:
        _close_db(db)
    after = _read_records(world)
    expected = before.copy() if entities else before
    for key, value in entities.items():
        if value is None:
            expected.pop(key)
        else:
            expected[key] = value
    verify_addition_records(expected, after, plans, height_updates, state_reader, state_key)
    return {
        "logical_records_before": len(before),
        "logical_records_after": len(after),
        "changed_keys": sorted(key.hex() for key in updates),
        "only_declared_subchunk_and_height_keys_changed": not entities,
        "removed_block_entities": [list(p) for p in sorted(removed)],
        "old_palette_prefix_tags_unchanged": True,
        "other_indices_unchanged": True,
        "height_updates_exact": True,
        "created_subchunk_keys": sorted(plan.key.hex() for plan in plans if plan.created),
        "independent_reopen_readback": True,
        "game_validation_required": True,
    }


def _plan(
    records: Mapping[bytes, bytes], dimension: str, changes: Any,
    state_reader: StateReader, state_key: StateKey, region_box: RegionBox | None = None,
    template_tags: Mapping[str, Any] | None = None, overrides=frozenset(), removed=None,
) -> tuple[list[dict[str, Any]], list[_Plan]]:
    template_tags = template_tags or {}
    if dimension != "minecraft:overworld":
        return [_error("EXPORT_DIMENSION_UNSUPPORTED", "G1 新增导出仅支持主世界。")], []
    if not isinstance(changes, list) or not changes:
        return [_error("EMPTY_PATCH", "新增导出至少需要一项实际方块变更。")], []
    if len(changes) > MAX_PATCH_CHANGES:
        return [_error("TOO_MANY_CHANGES", f"新增导出最多支持 {MAX_PATCH_CHANGES} 个方块。")], []
    errors, grouped = _group_changes(changes)
    if errors:
        return errors, []
    sources, ambiguous = _sample_after_tags(
        records, state_reader, state_key, template_tags, {change["after"]["name"] for change in changes},
    )
    shape_catalog = build_shape_tag_catalog(
        records, dimension, region_box, state_reader, state_key, _tag_bytes,
    )
    shape_policy = uses_shape_policy(changes)
    points = [tuple(change["pos"]) for change in changes]
    box = (tuple(min(p[i] for p in points) for i in range(3)),
           tuple(max(p[i] for p in points) + 1 for i in range(3)))
    protection = entity_protection(records, dimension, box, explain=bool(overrides))
    locked = {tuple(p) for p in protection["locked_chunks"]}
    protected = {tuple(p) for p in protection["positions"]}
    erased = set()
    if overrides:
        try:
            chosen, erased = prepare_override(records, protection, changes, overrides)
        except ValueError as exc:
            return [_error("INVALID_OVERRIDE", str(exc))], []
        if chosen != set(overrides):
            return [_error("INVALID_OVERRIDE", "授权与实际修改的受保护位置不一致。")], []
        protected.difference_update(chosen)
        if removed is not None:
            removed.update(erased)
    plans: list[_Plan] = []
    dim_id = dimension_id(dimension)
    for (cx, cy, cz), selected in sorted(grouped.items()):
        key = make_chunk_key(cx, cz, dim_id, b"/" + bytes([cy & 0xFF]))
        if (cx, cz) in locked or any(tuple(change["pos"]) in protected for change in selected):
            errors.append(_error("BLOCK_ENTITY_CHUNK", "目标位置受方块实体保护，或区块内存在无法核实的实体记录。"))
            continue
        raw = records.get(key)
        created, air_tag, runtime_flag = False, None, 1
        if raw is None:
            try:
                air_tag, runtime_flag, _diagnostic = creation_air_template(records, cx, cy, cz, state_reader)
                subchunk = SubchunkData(9, cy, [BlockStorage(runtime_flag, [0] * 4096, [copy.deepcopy(air_tag)])])
                created = True
            except PluginWorldExportError as exc:
                errors.append(_error(exc.code, str(exc)))
                continue
        else:
            try:
                subchunk = parse_subchunk(raw, cy)
            except Exception:
                errors.append(_error("UNSUPPORTED_SUBCHUNK", "目标子区块无法安全解码。"))
                continue
            if not writable_storage(subchunk, cy):
                errors.append(_error("UNSUPPORTED_SUBCHUNK_SHAPE", "新增导出仅支持坐标一致的 v9 且附加层全为空气的子区块。"))
                continue
        storage = subchunk.storages[0]
        try:
            palette_keys = {i: state_key(state_reader(storage.palette[i])) for i in set(storage.indices)}
        except Exception:
            errors.append(_error("INVALID_PALETTE_STATE", "目标子区块调色板状态不完整。"))
            continue
        targets: list[_Target] = []
        for change in selected:
            position = tuple(change["pos"])
            before, after = change["before"], change["after"]
            rule_error = None if position in erased else transition_error(before, after, shape_policy, ADDITION_BLOCKS)
            if rule_error is not None:
                errors.append(_error(*rule_error, position))
                continue
            try:
                before_key, after_key = state_key(before), state_key(after)
            except Exception:
                errors.append(_error("INVALID_STATE", "新增导出的 before/after 状态不完整。", position))
                continue
            index = _local_index(*position)
            try:
                current_key = palette_keys[storage.indices[index]]
            except (IndexError, TypeError):
                errors.append(_error("INVALID_SUBCHUNK_INDICES", "目标子区块索引无法安全读取。", position))
                continue
            if current_key != before_key:
                errors.append(_error("BEFORE_MISMATCH", "导出前状态与目标子区块不一致。", position))
                continue
            if is_supported_shape(before) and after["name"] in CUBE_BLOCKS and before_key not in shape_catalog.derived:
                errors.append(_error("UNVERIFIED_SHAPE_SOURCE", "原形状样本无法无歧义地核实。", position))
                continue
            if before["name"] in FIXTURES:
                raw_error = fixture_raw_error(storage.palette[storage.indices[index]].compound, before)
                if raw_error:
                    errors.append(_error(*raw_error, position))
                    continue
            if before['name'] in GATE_BLOCKS:
                raw_error = gate_raw_state_error(storage.palette[storage.indices[index]].compound)
                if raw_error is not None:
                    errors.append(_error(*raw_error, position))
                    continue
            raw_error = cube_before_raw_error(before, storage.palette[storage.indices[index]].compound)
            if raw_error is not None:
                errors.append(_error(*raw_error, position))
                continue
            if before_key == after_key:
                errors.append(_error("NO_OP_CHANGE", "形状编辑必须实际改变目标方块状态。", position))
                continue
            source, source_error = resolve_cube_after_tag(
                after, after_key, template_tags, sources, ambiguous,
            )
            if source is None and source_error is None:
                source, source_error = resolve_after_tag(
                    after, after_key, sources, ambiguous, shape_catalog, template_tags,
                )
            if source_error is not None:
                errors.append(_error(*source_error, position))
                continue
            if source is None:
                errors.append(_error("AFTER_STATE_NOT_SAMPLED", "目标 after 状态未在世界实际使用的调色板中采样。", position))
                continue
            if after["name"] in FIXTURES:
                raw_error = fixture_raw_error(source.compound, after)
                if raw_error:
                    errors.append(_error(*raw_error, position))
                    continue
            targets.append(_Target(position, index, after_key, copy.deepcopy(source),
                                   source is template_tags.get(after_key)))
        if targets:
            plans.append(_Plan(key, cy, tuple(targets), created, air_tag, runtime_flag))
    if not errors:
        errors.extend(connection_topology_errors(records, changes, state_reader, region_box))
    return errors, plans


def _plan_subchunk(records: Mapping[bytes, bytes], plan: _Plan) -> SubchunkData:
    if plan.created:
        assert plan.air_tag is not None
        return SubchunkData(9, plan.cy, [BlockStorage(plan.runtime_flag, [0] * 4096, [copy.deepcopy(plan.air_tag)])])
    return parse_subchunk(records[plan.key], plan.cy)


def _group_changes(changes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[tuple[int, int, int], list[dict[str, Any]]]]:
    errors: list[dict[str, Any]] = []
    grouped: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    positions: set[tuple[int, int, int]] = set()
    for number, change in enumerate(changes):
        if not isinstance(change, Mapping):
            errors.append(_error("INVALID_CHANGE", f"changes[{number}] 必须是对象。"))
            continue
        pos = change.get("pos")
        if not isinstance(pos, (list, tuple)) or len(pos) != 3 or not all(type(value) is int for value in pos):
            errors.append(_error("INVALID_POSITION", f"changes[{number}].pos 必须是三个整数。"))
            continue
        position = tuple(pos)
        if position in positions:
            errors.append(_error("DUPLICATE_POSITION", "新增导出坐标不能重复。", position))
            continue
        positions.add(position)
        if not _complete_state(change.get("before")) or not _complete_state(change.get("after")):
            errors.append(_error("INVALID_STATE", "新增导出必须包含完整的 before 和 after 状态。", position))
            continue
        x, y, z = position
        if not -64 <= y <= 319:
            errors.append(_error("POSITION_OUT_OF_RANGE", "新增导出只支持主世界 -64 至 319 的高度。", position))
            continue
        grouped.setdefault((x // 16, y // 16, z // 16), []).append(change)
    return errors, grouped


def _complete_state(value: Any) -> bool:
    if not isinstance(value, Mapping) or set(value) != {"name", "states", "version"}:
        return False
    if not isinstance(value["name"], str) or not value["name"].startswith("minecraft:"):
        return False
    if type(value["version"]) is not int or value["version"] < 0 or not isinstance(value["states"], Mapping):
        return False
    return all(
        isinstance(key, str) and key and isinstance(item, (str, int, float)) and not isinstance(item, bool)
        for key, item in value["states"].items()
    )


def _append_targets(palette: list[Any], targets: tuple[_Target, ...], state_reader: StateReader, state_key: StateKey) -> dict[str, int]:
    existing: dict[str, int] = {}
    for target in targets:
        if target.expected_after in existing:
            continue
        wanted = _tag_bytes(target.after_tag)
        match = next((
            index for index, tag in enumerate(palette)
            if _tag_bytes(tag) == wanted and state_key(state_reader(tag)) == target.expected_after
        ), None)
        if match is None:
            palette.append(copy.deepcopy(target.after_tag))
            match = len(palette) - 1
        existing[target.expected_after] = match
    return existing


def _local_index(x: int, y: int, z: int) -> int:
    return (x & 15) * 256 + (z & 15) * 16 + (y & 15)


def _subchunk_json(key: bytes, cy: int) -> dict[str, Any]:
    parsed = parse_chunk_key(key)
    assert parsed is not None
    return {"chunk": [parsed.cx, parsed.cz], "subchunk_y": cy, "key_hex": key.hex()}


def _error(code: str, message: str, position: tuple[int, int, int] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "message": message}
    if position is not None:
        result["pos"] = list(position)
    return result
