"""Independent decoded readback checks for experimental addition exports."""

from __future__ import annotations

from typing import Any, Mapping

from core.plugin_storage import writable_storage, unchanged_storage
from core.block_editor import parse_subchunk
from core.plugin_world_export import PluginWorldExportError, _tag_bytes


def verify_addition_records(
    before: Mapping[bytes, bytes], after: Mapping[bytes, bytes], plans: list[Any], height_updates: Mapping[bytes, bytes],
    state_reader: Any, state_key: Any,
) -> None:
    created = {plan.key for plan in plans if plan.created}
    existing = {plan.key for plan in plans if not plan.created}
    if set(after) != set(before) | created:
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入增删了未声明的逻辑数据库记录。")
    changed = {key for key in before if before[key] != after[key]}
    if changed != existing | set(height_updates):
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入修改了未声明记录或漏写目标记录。")
    for key, value in height_updates.items():
        if after.get(key) != value:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出后的 Data3D 高度记录与预期字节不一致。")
    for plan in plans:
        new = parse_subchunk(after[plan.key], plan.cy)
        if not writable_storage(new, plan.cy):
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标子区块结构发生变化。")
        new_storage = new.storages[0]
        if len(new_storage.indices) != 4096:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标子区块索引数量发生变化。")
        targets = {target.local_index: target for target in plan.targets}
        if plan.created:
            if len(new.storages) != 1:
                raise PluginWorldExportError("EXPORT_READBACK_FAILED", "新建子区块含未声明的附加层。")
            _verify_created(new_storage, plan, targets, state_reader, state_key)
        else:
            old = parse_subchunk(before[plan.key], plan.cy)
            if not unchanged_storage(before[plan.key], after[plan.key], old, new):
                raise PluginWorldExportError("EXPORT_READBACK_FAILED", "子区块头、存储标记或附加层字节发生变化。")
            _verify_existing(old.storages[0], new_storage, targets, state_reader, state_key)


def _verify_existing(old: Any, new: Any, targets: Mapping[int, Any], state_reader: Any, state_key: Any) -> None:
    if len(old.indices) != 4096:
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标子区块索引数量发生变化。")
    old_tags = [_tag_bytes(tag) for tag in old.palette]
    new_tags = [_tag_bytes(tag) for tag in new.palette]
    if new_tags[:len(old_tags)] != old_tags:
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入改变了原调色板前缀标签。")
    for index, (old_index, new_index) in enumerate(zip(old.indices, new.indices)):
        if index not in targets and old_index != new_index:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出写入改变了未声明方块索引。")
        if index in targets:
            _verify_target(new.palette[new_index], targets[index], state_reader, state_key)


def _verify_created(storage: Any, plan: Any, targets: Mapping[int, Any], state_reader: Any, state_key: Any) -> None:
    air_raw = _tag_bytes(plan.air_tag)
    if storage.runtime_flag != plan.runtime_flag or not storage.palette or _tag_bytes(storage.palette[0]) != air_raw:
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "新建子区块没有保留已证明的 air 模板或 runtime flag。")
    allowed_raw = {air_raw} | {_tag_bytes(target.after_tag) for target in targets.values()}
    if any(_tag_bytes(tag) not in allowed_raw for tag in storage.palette):
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "新建子区块调色板含有未声明 NBT 标签。")
    for index, palette_index in enumerate(storage.indices):
        tag = storage.palette[palette_index]
        if index not in targets and _tag_bytes(tag) != air_raw:
            raise PluginWorldExportError("EXPORT_READBACK_FAILED", "新建子区块的非目标方块不是精确 air 模板。")
        if index in targets:
            _verify_target(tag, targets[index], state_reader, state_key)


def _verify_target(tag: Any, target: Any, state_reader: Any, state_key: Any) -> None:
    if state_key(state_reader(tag)) != target.expected_after or _tag_bytes(tag) != _tag_bytes(target.after_tag):
        raise PluginWorldExportError("EXPORT_READBACK_FAILED", "导出目标方块读回状态或 NBT 编码不一致。")
