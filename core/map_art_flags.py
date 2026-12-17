from __future__ import annotations

from typing import Any

from core.bedrock_nbt import ByteTag, CompoundTag

LOCK_TAG_NAME = b"\x09\x00mapLocked"
LOCATOR_TAG = "map_display_players"
NBT_BYTE_TAG = 1
NBT_COMPOUND_END = b"\x00"


def _lock_value_offset(record: bytes) -> int | None:
    """Return the offset of the mapLocked value byte, or None when it is absent."""
    start = record.find(LOCK_TAG_NAME)
    while start > 0:
        if record[start - 1] == NBT_BYTE_TAG:
            return start + len(LOCK_TAG_NAME)
        start = record.find(LOCK_TAG_NAME, start + 1)
    return None


def apply_map_lock(record: bytes, locked: bool | None) -> bytes:
    """Patch only the ``mapLocked`` tag of an existing map record.

    ``None`` leaves the record untouched, so callers that do not care about the
    lock state keep the byte-for-byte behaviour of a plain color replacement.
    Everything else in the record is preserved exactly as it was.
    """
    if locked is None:
        return record
    flag = b"\x01" if locked else b"\x00"
    offset = _lock_value_offset(record)
    if offset is not None:
        return record[:offset] + flag + record[offset + 1 :]
    if LOCK_TAG_NAME in record:
        raise ValueError("该地图画的 mapLocked 字段不是字节类型，暂不能修改锁定状态。")
    if not record or record[-1:] != NBT_COMPOUND_END:
        raise ValueError("地图记录不是完整的 NBT 数据，无法写入锁定状态。")
    return record[:-1] + bytes([NBT_BYTE_TAG]) + LOCK_TAG_NAME + flag + record[-1:]


def item_locator_enabled(item_raw: Any) -> bool:
    """Whether the filled map item currently shows player markers."""
    tag = item_raw.get("tag") if hasattr(item_raw, "get") else None
    value = tag.get(LOCATOR_TAG) if hasattr(tag, "get") else None
    return bool(getattr(value, "py_int", 0))


def set_item_locator(item_raw: Any, locator: bool) -> None:
    """Write the item-level locator flag used by Bedrock filled maps."""
    if not hasattr(item_raw, "get"):
        raise ValueError("物品数据不是有效的 NBT 复合标签。")
    tag = item_raw.get("tag")
    if not isinstance(tag, CompoundTag):
        tag = CompoundTag()
        item_raw["tag"] = tag
    tag[LOCATOR_TAG] = ByteTag(1 if locator else 0)
