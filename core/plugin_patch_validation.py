"""Read-only checks against the host's frozen world before export planning."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping

from core.plugin_block_templates import load_template_catalog
from core.plugin_contract import (
    PluginHostAPIError, _canonical_state, _contains, _parse_position,
    _parse_protection, _parse_region, _region_json, _validate_state,
)
from core.plugin_entity_override import allowed_overrides, parse_override
from core.plugin_export_capabilities import allowed_after_state_keys, preview_derived_shape_states
from core.plugin_fixture_topology import fixture_errors
from core.plugin_limits import MAX_PATCH_CHANGES

if TYPE_CHECKING:
    from core.plugin_api import PluginHostAPI


def validate_patch(
    host: PluginHostAPI,
    baseline_id: str,
    region: dict[str, Any],
    changes: list[dict[str, Any]],
    protection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a declarative patch; this method never writes a save."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    try:
        baseline = host._load_baseline(baseline_id, require_integrity=True)
        box = _parse_region(region)
    except PluginHostAPIError as exc:
        return _validation_result(baseline_id, None, None, False, [_error(exc.code, str(exc))], warnings, 0)
    try:
        protected = _parse_protection(protection)
        requested = parse_override(protection)
    except ValueError as exc:
        return _validation_result(baseline_id, baseline.dimension, _region_json(box), False, [_error("INVALID_OVERRIDE", str(exc))], warnings, 0)
    except PluginHostAPIError as exc:
        return _validation_result(baseline_id, baseline.dimension, _region_json(box), False, [_error(exc.code, str(exc))], warnings, 0)
    if not isinstance(changes, list):
        return _validation_result(baseline_id, baseline.dimension, _region_json(box), False, [_error("INVALID_CHANGES", "changes 必须是列表。")], warnings, 0)
    if len(changes) > MAX_PATCH_CHANGES:
        return _validation_result(baseline_id, baseline.dimension, _region_json(box), False, [_error("TOO_MANY_CHANGES", f"changes 不能超过 {MAX_PATCH_CHANGES} 项。")], warnings, len(changes))
    try:
        preview = host._read_blocks_preview(baseline, box)
    except PluginHostAPIError as exc:
        return _validation_result(baseline_id, baseline.dimension, _region_json(box), False, [_error(exc.code, str(exc))], warnings, len(changes))
    locked = {tuple(p) for p in preview.entity_protection.get("locked_chunks", [])}
    reserved = {tuple(p) for p in preview.entity_protection.get("positions", [])}
    if requested != allowed_overrides(preview.entity_protection, requested):
        return _validation_result(baseline_id, baseline.dimension, _region_json(box), False, [_error("INVALID_OVERRIDE", "仅能授权已核验的实体或其邻位。")], warnings, 0)
    reserved.difference_update(requested)
    baseline_blocks = {position: state for position, state, _status in preview.blocks}
    inferred = {position for position, _state, status in preview.blocks if status == "creatable_air"}
    excluded = [(tuple(item["min"]), tuple(item["max"])) for item in preview.excluded_regions]
    derived_states = preview_derived_shape_states(preview.blocks, _canonical_state)
    templates = load_template_catalog(baseline.world_path)
    allowed_after_states = allowed_after_state_keys(
        preview.blocks, derived_states, _canonical_state, templates.states,
    )
    positions: set[tuple[int, int, int]] = set()
    for index, change in enumerate(changes):
        prefix = f"changes[{index}]"
        if not isinstance(change, Mapping):
            errors.append(_error("INVALID_CHANGE", f"{prefix} 必须是对象。"))
            continue
        try:
            position = _parse_position(change.get("pos"), prefix)
        except PluginHostAPIError as exc:
            errors.append(_error(exc.code, str(exc)))
            continue
        if position in positions:
            errors.append(_error("DUPLICATE_POSITION", f"{prefix} 与前一项重复。", position))
            continue
        positions.add(position)
        if not _contains(box, position):
            errors.append(_error("OUTSIDE_REGION", f"{prefix} 位于目标区域外。", position))
            continue
        if (position[0] // 16, position[2] // 16) in locked:
            errors.append(_error("BLOCK_ENTITY_CHUNK", f"{prefix} 所在区块的方块实体无法安全核实。", position))
            continue
        if position in reserved:
            errors.append(_error("BLOCK_ENTITY_PROTECTED", f"{prefix} 位于方块实体或其保护范围内。", position))
            continue
        if any(_contains(area, position) for area in protected):
            errors.append(_error("PROTECTED_POSITION", f"{prefix} 位于保护区域内。", position))
            continue
        if any(_contains(area, position) for area in excluded):
            errors.append(_error(
                "TARGET_SUBCHUNK_OMITTED",
                f"{prefix} 位于仅供预览的省略子区块，不能作为写入目标。",
                position,
            ))
            continue
        try:
            before = _validate_state(change.get("before"), f"{prefix}.before")
            after = _validate_state(change.get("after"), f"{prefix}.after")
        except PluginHostAPIError as exc:
            errors.append(_error(exc.code, str(exc), position))
            continue
        if position in inferred and not any(w["code"] == "INFERRED_AIR_TARGET" for w in warnings):
            warnings.append(_error("INFERRED_AIR_TARGET", "候选涉及已核验的省略空气层，导出时将创建对应子区块记录。"))
        actual = baseline_blocks[position]
        if _canonical_state(before) != _canonical_state(actual):
            errors.append(_error("BEFORE_MISMATCH", f"{prefix}.before 与冻结基线不一致。", position))
        if _canonical_state(after) not in allowed_after_states:
            errors.append(_error("UNSAMPLED_AFTER_STATE", f"{prefix}.after 不是可用的内置模板、实际采样或可验证派生状态。", position))
        if _canonical_state(before) == _canonical_state(after):
            warnings.append(_error("NO_OP_CHANGE", f"{prefix} 没有改变方块状态。", position))
    if not errors:
        errors.extend(fixture_errors(changes, baseline_blocks.get, box))
    return _validation_result(
        baseline_id,
        baseline.dimension,
        _region_json(box),
        not errors,
        errors,
        warnings,
        len(changes),
    )


def _error(code: str, message: str, position: tuple[int, int, int] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"code": code, "message": message}
    if position is not None:
        result["pos"] = list(position)
    return result


def _validation_result(
    baseline_id: str,
    dimension: str | None,
    region: dict[str, list[int]] | None,
    valid: bool,
    errors: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    changes_count: int,
) -> dict[str, Any]:
    return {
        "baseline_id": baseline_id,
        "dimension": dimension,
        "region": region,
        "valid": valid,
        "errors": errors,
        "warnings": warnings,
        "changes_count": changes_count,
    }
