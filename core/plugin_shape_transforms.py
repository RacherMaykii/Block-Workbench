"""Region-bound derivation helpers for conservative slab and stair edits."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping

from core.bedrock_db import dimension_id, make_chunk_key, parse_chunk_key
from core.bedrock_nbt import ByteTag, IntTag, LongTag, ShortTag
from core.plugin_storage import writable_storage
from core.block_editor import parse_subchunk
from core.plugin_fixture_states import FIXTURES, fixture_aux, fixture_error, fixture_variants, fixture_raw_error
from core.plugin_slab_states import SLAB_BLOCKS, SLAB_HALF_KEY, SLAB_HALVES, slab_state_error
from core.plugin_trapdoor_states import (
    TRAPDOOR_BLOCKS, trapdoor_aux, trapdoor_state_error, trapdoor_variants,
)
from core.plugin_connection_states import (
    CONNECTION_BLOCKS, connection_aux, connection_state_error, connection_variants,
)
from core.plugin_pane_states import PANE_BLOCKS, GLASS_PANES, pane_aux, pane_state_error, pane_variants
from core.plugin_gate_states import GATE_BLOCKS, gate_aux, gate_state_error, gate_variants, gate_raw_state_error
from core.plugin_stair_states import (
    STAIR_BLOCKS,
    STAIR_DIRECTION_KEY,
    STAIR_DIRECTIONS,
    STAIR_UPSIDE_DOWN_KEY,
    stair_state_error,
)


SUPPORTED_SHAPE_BLOCKS = frozenset(SLAB_BLOCKS | STAIR_BLOCKS | TRAPDOOR_BLOCKS | CONNECTION_BLOCKS | PANE_BLOCKS | GATE_BLOCKS | FIXTURES)
_AUX_TAGS = (ByteTag, ShortTag, IntTag, LongTag)
_ROOT_KEYS = frozenset({"name", "states", "version", "val"})
RegionBox = tuple[tuple[int, int, int], tuple[int, int, int]]


@dataclass(frozen=True)
class ShapeTagCatalog:
    derived: dict[str, Any]
    derived_ambiguous: frozenset[str]
    sampled: dict[str, Any]
    sampled_ambiguous: frozenset[str]
    derived_states: tuple[dict[str, Any], ...]


def shape_state_error(state: Mapping[str, Any]) -> tuple[str, str] | None:
    if state.get("name") in FIXTURES:
        return fixture_error(state)
    if state.get("name") in GATE_BLOCKS:
        return gate_state_error(state)
    if state.get("name") in PANE_BLOCKS:
        return pane_state_error(state)
    if state.get("name") in CONNECTION_BLOCKS:
        return connection_state_error(state)
    if state.get("name") in TRAPDOOR_BLOCKS:
        return trapdoor_state_error(state)
    if state.get("name") in SLAB_BLOCKS:
        return slab_state_error(state)
    if state.get("name") in STAIR_BLOCKS:
        return stair_state_error(state)
    return None


def is_supported_shape(state: Any) -> bool:
    return isinstance(state, Mapping) and state.get("name") in SUPPORTED_SHAPE_BLOCKS


def uses_shape_policy(changes: Any) -> bool:
    if not isinstance(changes, list):
        return False
    return any(
        isinstance(change, Mapping)
        and (is_supported_shape(change.get("before")) or is_supported_shape(change.get("after")))
        for change in changes
    )


def shape_transition_error(
    before: Mapping[str, Any], after: Mapping[str, Any], shape_policy: bool,
    addition_blocks: frozenset[str],
) -> tuple[str, str] | None:
    before_shape, after_shape = is_supported_shape(before), is_supported_shape(after)
    names = {before.get("name"), after.get("name")}
    if names & GATE_BLOCKS and not names <= GATE_BLOCKS | {"minecraft:air"}:
        return "GATE_SHAPE_TRANSITION_UNSUPPORTED", "栅栏门可与空气、受支持完整方块或栅栏门互换，不支持其他形状转换。"
    for state in (before, after):
        if state.get('name') in GATE_BLOCKS:
            error = gate_state_error(state)
            if error is not None:
                return error
            if state['states']['in_wall_bit'] == 1:
                return "GATE_IN_WALL_UNSUPPORTED", "嵌墙栅栏门可预览，但墙体联动写入尚未核实。"
    if names & PANE_BLOCKS and "minecraft:air" not in names:
        same_group = names <= GLASS_PANES or names == {"minecraft:iron_bars"}
        if not same_group:
            return "PANE_GROUP_TRANSITION_UNSUPPORTED", "玻璃板和铁栏杆可与空气、受支持完整方块或同组材质互换，不支持跨组转换。"
    if shape_policy and before.get("name") != "minecraft:air" and not before_shape:
        return "UNSUPPORTED_MIXED_EXPORT_POLICY", "形状编辑不能与已有普通方块替换混合提交。"
    if not shape_policy and before.get("name") != "minecraft:air":
        return "BEFORE_NOT_AIR", "新增导出只能从 minecraft:air 新增方块。"
    if before_shape:
        error = shape_state_error(before)
        if error is not None:
            return error
        if after.get("name") != "minecraft:air" and not after_shape:
            return "SHAPE_CUBE_TRANSITION_UNSUPPORTED", "受支持形状不能直接变为普通方块。"
    if after.get("name") == "minecraft:air":
        if not before_shape:
            return "AIR_REMOVAL_UNSUPPORTED", "仅允许删除受支持的形状方块。"
        return None
    if after.get("name") not in addition_blocks:
        return "UNPROVEN_BLOCK_TRANSITION", "导出后的方块不在白名单中。"
    error = shape_state_error(after)
    if error is not None:
        return error
    if after_shape and before.get("name") != "minecraft:air" and not before_shape:
        return "SHAPE_CUBE_TRANSITION_UNSUPPORTED", "普通方块不能直接变为受支持形状。"
    return None


def resolve_after_tag(
    after: Mapping[str, Any], after_key: str, sampled: Mapping[str, Any],
    sampled_ambiguous: set[str], catalog: ShapeTagCatalog,
    templates: Mapping[str, Any] | None = None,
) -> tuple[Any | None, tuple[str, str] | None]:
    templates = templates or {}
    if is_supported_shape(after):
        if after_key in catalog.derived_ambiguous or after_key in catalog.sampled_ambiguous:
            return None, ("AMBIGUOUS_DERIVED_AFTER_NBT", "区域样本可派生出多种 after NBT 编码，已拒绝猜测。")
        source = catalog.derived.get(after_key)
        if after["name"] in FIXTURES and source is None and after_key in catalog.sampled:
            return None, ("INVALID_FIXTURE_NBT", "已有同状态的装饰方块原始标签无法核实。")
        if source is None:
            source = templates.get(after_key)
        return (source, None) if source is not None else (
            None, ("REGION_SHAPE_TEMPLATE_NOT_SAMPLED", "当前游戏版本没有该状态的内置模板，选区也没有可用的精确样本。"),
        )
    if after.get("name") == "minecraft:air":
        if after_key in catalog.sampled_ambiguous:
            return None, ("AMBIGUOUS_SAMPLED_AIR_NBT", "区域内 air 样本存在多种 NBT 编码，已拒绝删除。")
        source = catalog.sampled.get(after_key)
        return (source, None) if source is not None else (
            None, ("REGION_AIR_STATE_NOT_SAMPLED", "删除形状需要区域内实际使用的精确 air NBT 样本。"),
        )
    if after_key in sampled_ambiguous:
        return None, ("AMBIGUOUS_SAMPLED_AFTER_STATE", "同一 after state_key 对应多种实际 NBT 编码，新增导出拒绝猜测。")
    source = sampled.get(after_key)
    return (source if source is not None else templates.get(after_key)), None


def derived_shape_states_from_blocks(
    blocks: Iterable[tuple[tuple[int, int, int], dict[str, Any], str | None]],
    state_key: Callable[[dict[str, Any]], str],
) -> list[dict[str, Any]]:
    """Derive JSON variants only from concrete, status-free region samples."""
    result: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for _position, state, status in blocks:
        if status is not None or not is_supported_shape(state) or shape_state_error(state) is not None:
            continue
        sample_key = state_key(state)
        if sample_key in seen:
            continue
        seen.add(sample_key)
        for derived in _state_variants(state):
            result[state_key(derived)] = derived
    return [result[key] for key in sorted(result)]


def build_shape_tag_catalog(
    records: Mapping[bytes, bytes],
    dimension: str,
    box: RegionBox | None,
    state_reader: Callable[[Any], dict[str, Any]],
    state_key: Callable[[dict[str, Any]], str],
    tag_bytes: Callable[[Any], bytes],
) -> ShapeTagCatalog:
    """Create exact and derived raw-NBT catalogs from actually used region cells."""
    tags = _used_region_tags(records, dimension, box, tag_bytes)
    sampled_candidates: dict[str, dict[bytes, Any]] = {}
    derived_candidates: dict[str, dict[bytes, tuple[Any, dict[str, Any]]]] = {}
    for tag in tags:
        try:
            state = state_reader(tag)
            canonical = state_key(state)
            sampled_candidates.setdefault(canonical, {})[tag_bytes(tag)] = tag
        except Exception:
            continue
        if not is_supported_shape(state) or shape_state_error(state) is not None:
            continue
        for desired in _state_variants(state):
            try:
                derived_tag = _derive_tag(tag, desired, state_reader, state_key)
                raw = tag_bytes(derived_tag)
                derived_candidates.setdefault(state_key(desired), {})[raw] = (derived_tag, desired)
            except Exception:
                continue
    sampled, sampled_ambiguous = _collapse(sampled_candidates)
    derived: dict[str, Any] = {}
    states: dict[str, dict[str, Any]] = {}
    derived_ambiguous: set[str] = set()
    for canonical, candidates in derived_candidates.items():
        if len(candidates) != 1:
            derived_ambiguous.add(canonical)
            continue
        tag, state = next(iter(candidates.values()))
        derived[canonical] = tag
        states[canonical] = state
    return ShapeTagCatalog(
        derived,
        frozenset(derived_ambiguous),
        sampled,
        frozenset(sampled_ambiguous),
        tuple(states[key] for key in sorted(states)),
    )


def _collapse(candidates: Mapping[str, dict[bytes, Any]]) -> tuple[dict[str, Any], set[str]]:
    resolved: dict[str, Any] = {}
    ambiguous: set[str] = set()
    for canonical, raw_items in candidates.items():
        if len(raw_items) == 1:
            resolved[canonical] = next(iter(raw_items.values()))
        else:
            ambiguous.add(canonical)
    return resolved, ambiguous


def _state_variants(sample: Mapping[str, Any]) -> list[dict[str, Any]]:
    name, version = sample["name"], sample["version"]
    if name in FIXTURES:
        return fixture_variants(sample)
    if name in GATE_BLOCKS:
        return gate_variants(sample)
    if name in PANE_BLOCKS:
        return pane_variants(sample)
    if name in CONNECTION_BLOCKS:
        return connection_variants(sample)
    if name in TRAPDOOR_BLOCKS:
        return trapdoor_variants(sample)
    if name in SLAB_BLOCKS:
        return [
            {"name": name, "states": {SLAB_HALF_KEY: half}, "version": version}
            for half in sorted(SLAB_HALVES)
        ]
    if name in STAIR_BLOCKS:
        return [
            {
                "name": name,
                "states": {STAIR_UPSIDE_DOWN_KEY: half, STAIR_DIRECTION_KEY: direction},
                "version": version,
            }
            for half in (0, 1) for direction in sorted(STAIR_DIRECTIONS)
        ]
    return []


def _derive_tag(
    template: Any,
    desired: dict[str, Any],
    state_reader: Callable[[Any], dict[str, Any]],
    state_key: Callable[[dict[str, Any]], str],
) -> Any:
    derived = copy.deepcopy(template)
    root = derived.compound
    if desired["name"] in FIXTURES and fixture_raw_error(root, state_reader(template)):
        raise ValueError("invalid decoration sample")
    if desired['name'] in GATE_BLOCKS:
        raw_error = gate_raw_state_error(root)
        if raw_error:
            raise ValueError(str(raw_error))
    states = root["states"]
    if not {"name", "states", "version"} <= set(root) or set(root) - _ROOT_KEYS:
        raise ValueError("shape template contains an unknown root tag")
    if root["name"].py_str != desired["name"] or int(root["version"].py_int) != desired["version"]:
        raise ValueError("shape template identity mismatch")
    if set(states) != set(desired["states"]):
        raise ValueError("shape template state keys mismatch")
    for key, value in desired["states"].items():
        states[key] = type(states[key])(value)
    _derive_aux(root, state_reader(template), desired)
    if state_key(state_reader(derived)) != state_key(desired):
        raise ValueError("derived NBT did not round-trip to the requested state")
    return derived


def _derive_aux(root: Mapping[str, Any], sample: Mapping[str, Any], desired: Mapping[str, Any]) -> None:
    value = root.get("val")
    if value is None:
        return
    if not isinstance(value, _AUX_TAGS):
        raise ValueError("shape template val is not an integral NBT tag")
    if sample["name"] in FIXTURES:
        root["val"] = type(value)(fixture_aux(desired))
        return
    if sample["name"] in GATE_BLOCKS:
        if value.py_int != gate_aux(sample):
            raise ValueError("gate template val contradicts its states")
        root["val"] = type(value)(gate_aux(desired))
        return
    if sample["name"] in PANE_BLOCKS:
        if value.py_int != pane_aux(sample):
            raise ValueError("pane template val contradicts its states")
        root["val"] = type(value)(pane_aux(desired))
        return
    if sample["name"] in CONNECTION_BLOCKS:
        if value.py_int != connection_aux(sample):
            raise ValueError("connection template val contradicts its states")
        root["val"] = type(value)(connection_aux(desired))
        return
    if sample["name"] in TRAPDOOR_BLOCKS:
        if value.py_int != trapdoor_aux(sample):
            raise ValueError("trapdoor template val contradicts its states")
        root["val"] = type(value)(trapdoor_aux(desired))
        return
    if sample["name"] in STAIR_BLOCKS:
        sample_aux = _stair_aux(sample)
        if value.py_int != sample_aux:
            raise ValueError("stair template val contradicts its states")
        root["val"] = type(value)(_stair_aux(desired))
        return
    if sample["name"] in SLAB_BLOCKS:
        sample_aux = _slab_aux(sample)
        if value.py_int != sample_aux:
            raise ValueError("slab template val contradicts its states")
        root["val"] = type(value)(_slab_aux(desired))
        return
    raise ValueError("unsupported shape val derivation")


def _stair_aux(state: Mapping[str, Any]) -> int:
    states = state["states"]
    return states[STAIR_DIRECTION_KEY] + 4 * states[STAIR_UPSIDE_DOWN_KEY]


def _slab_aux(state: Mapping[str, Any]) -> int:
    return 1 if state["states"][SLAB_HALF_KEY] == "top" else 0


def _used_region_tags(
    records: Mapping[bytes, bytes], dimension: str, box: RegionBox | None,
    tag_bytes: Callable[[Any], bytes],
) -> list[Any]:
    if box is None:
        return _all_used_primary_tags(records, dimension, tag_bytes)
    minimum, maximum = box
    dim_id = dimension_id(dimension)
    cache: dict[tuple[int, int, int], Any | None] = {}
    found: dict[bytes, Any] = {}
    for x in range(minimum[0], maximum[0]):
        for z in range(minimum[2], maximum[2]):
            for y in range(minimum[1], maximum[1]):
                coords = (x // 16, y // 16, z // 16)
                if coords not in cache:
                    cx, cy, cz = coords
                    key = make_chunk_key(cx, cz, dim_id, b"/" + bytes([cy & 0xFF]))
                    raw = records.get(key)
                    try:
                        subchunk = parse_subchunk(raw, cy) if raw is not None else None
                        cache[coords] = subchunk if (
                            subchunk is not None
                            and writable_storage(subchunk, cy)
                        ) else None
                    except Exception:
                        cache[coords] = None
                subchunk = cache[coords]
                if subchunk is None or not subchunk.storages:
                    continue
                index = (x & 15) * 256 + (z & 15) * 16 + (y & 15)
                storage = subchunk.storages[0]
                try:
                    tag = storage.palette[storage.indices[index]]
                    found[tag_bytes(tag)] = tag
                except (IndexError, TypeError):
                    continue
    return list(found.values())


def _all_used_primary_tags(
    records: Mapping[bytes, bytes], dimension: str, tag_bytes: Callable[[Any], bytes],
) -> list[Any]:
    dim_id = dimension_id(dimension)
    found: dict[bytes, Any] = {}
    for key, raw in records.items():
        try:
            parsed = parse_chunk_key(key)
            if parsed is None or parsed.dimension_id != dim_id or parsed.subchunk_y is None:
                continue
            subchunk = parse_subchunk(raw, parsed.subchunk_y)
            if not writable_storage(subchunk, parsed.subchunk_y):
                continue
            storage = subchunk.storages[0]
            for index in set(storage.indices):
                tag = storage.palette[index]
                found[tag_bytes(tag)] = tag
        except Exception:
            continue
    return list(found.values())
