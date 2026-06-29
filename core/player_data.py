from __future__ import annotations

import copy
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from time import perf_counter
from typing import Any

from core import diagnostics
from core.bedrock_nbt import ByteTag, CompoundTag, ListTag, LongTag, ShortTag, StringTag, load, utf8_decoder, utf8_escape_decoder

from .leveldb_backend import open_leveldb


LOCAL_PLAYER_KEY = b"~local_player"


@dataclass
class InventoryItem:
    source: str
    slot: int
    name: str
    count: int
    damage: int
    raw: Any

    @property
    def is_map(self) -> bool:
        return "map" in self.name.lower()


@dataclass
class PlayerEntry:
    key: bytes
    key_text: str
    is_local: bool
    parsed: bool
    root: Any | None
    named_tag: Any | None
    raw_value: bytes
    inventory: list[InventoryItem]
    error: str = ""


def player_key_text(key: bytes) -> str:
    try:
        return key.decode("utf-8")
    except UnicodeDecodeError:
        return key.hex()


def is_player_key(key: bytes) -> bool:
    return key == LOCAL_PLAYER_KEY or key.startswith(b"player_")


def _decode_player(value: bytes):
    errors = []
    for decoder in (utf8_decoder, utf8_escape_decoder):
        try:
            return load(value, compressed=False, little_endian=True, string_decoder=decoder)
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    raise ValueError("; ".join(errors))


def _tag_int(tag, default: int = 0) -> int:
    return int(tag.py_int) if tag is not None and hasattr(tag, "py_int") else default


def _tag_str(tag, default: str = "") -> str:
    return tag.py_str if tag is not None and hasattr(tag, "py_str") else default


def _is_filled_map_item(item: Any) -> bool:
    return hasattr(item, "get") and _tag_str(item.get("Name")) == "minecraft:filled_map"


def _inventory_from_root(root) -> list[InventoryItem]:
    inventory: list[InventoryItem] = []
    for source in ("Inventory", "EnderChestInventory", "Armor", "Offhand"):
        items = root.get(source)
        if not items:
            continue
        for item in items:
            name = _tag_str(item.get("Name"))
            count = _tag_int(item.get("Count"))
            if not name and count == 0:
                continue
            inventory.append(
                InventoryItem(
                    source=source,
                    slot=_tag_int(item.get("Slot"), len(inventory)),
                    name=name or "<empty>",
                    count=count,
                    damage=_tag_int(item.get("Damage")),
                    raw=item,
                )
            )
    return inventory


def _scan_players_plain(world_path: Path) -> list[PlayerEntry]:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        players: list[PlayerEntry] = []
        for key, value in db.iterate():
            if not is_player_key(key):
                continue
            key_text = player_key_text(key)
            try:
                named_tag = _decode_player(value)
                root = named_tag.compound
                players.append(
                    PlayerEntry(
                        key=key,
                        key_text=key_text,
                        is_local=key == LOCAL_PLAYER_KEY,
                        parsed=True,
                        root=root,
                        named_tag=named_tag,
                        raw_value=value,
                        inventory=_inventory_from_root(root),
                    )
                )
            except Exception as exc:
                players.append(
                    PlayerEntry(
                        key=key,
                        key_text=key_text,
                        is_local=key == LOCAL_PLAYER_KEY,
                        parsed=False,
                        root=None,
                        named_tag=None,
                        raw_value=value,
                        inventory=[],
                        error=str(exc),
                    )
                )
        players.sort(key=lambda player: (not player.is_local, player.key_text.lower()))
        return players
    finally:
        db.close()


def _delete_player_plain(world_path: Path, key: bytes) -> None:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        db.delete(key)
    finally:
        db.close()


def _save_player_plain(world_path: Path, player: PlayerEntry) -> None:
    if not player.parsed or player.named_tag is None:
        raise ValueError("该玩家记录无法解析，不能保存。")
    _assert_player_roundtrip_safe(player)
    buffer = BytesIO()
    player.named_tag.save_to(buffer, compressed=False, little_endian=True)
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        db.put(player.key, buffer.getvalue())
    finally:
        db.close()


def _assert_player_roundtrip_safe(player: PlayerEntry) -> None:
    if not player.raw_value:
        return
    original_named_tag = _decode_player(player.raw_value)
    buffer = BytesIO()
    original_named_tag.save_to(buffer, compressed=False, little_endian=True)
    if buffer.getvalue() != player.raw_value:
        raise ValueError("Player record is not losslessly writable with the current NBT codec; refusing to overwrite it.")


def _read_player_plain(world_path: Path, key: bytes) -> PlayerEntry:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        value = db.get(key)
    finally:
        db.close()
    named_tag = _decode_player(value)
    root = named_tag.compound
    return PlayerEntry(
        key=key,
        key_text=player_key_text(key),
        is_local=key == LOCAL_PLAYER_KEY,
        parsed=True,
        root=root,
        named_tag=named_tag,
        raw_value=value,
        inventory=_inventory_from_root(root),
    )


def restore_player_from_raw(player: PlayerEntry) -> PlayerEntry:
    named_tag = _decode_player(player.raw_value)
    root = named_tag.compound
    return PlayerEntry(
        key=player.key,
        key_text=player.key_text,
        is_local=player.is_local,
        parsed=True,
        root=root,
        named_tag=named_tag,
        raw_value=player.raw_value,
        inventory=_inventory_from_root(root),
    )


def clear_inventory_item(item: InventoryItem) -> None:
    item.raw["Count"] = ByteTag(0)
    item.raw["Damage"] = ShortTag(0)
    item.raw["Name"] = StringTag("")
    item.count = 0
    item.damage = 0
    item.name = "<empty>"


def _clone_filled_map_template(inventory: ListTag) -> CompoundTag | None:
    for item in inventory:
        if _is_filled_map_item(item):
            cloned = copy.deepcopy(item)
            if isinstance(cloned, CompoundTag):
                return cloned
    return None


def _new_filled_map_item(map_id: int) -> CompoundTag:
    return CompoundTag(
        {
            "Count": ByteTag(1),
            "Damage": ShortTag(0),
            "Name": StringTag("minecraft:filled_map"),
            "Slot": ByteTag(0),
            "WasPickedUp": ByteTag(0),
            "tag": CompoundTag({"map_uuid": LongTag(map_id)}),
        }
    )


def _set_filled_map_item_fields(raw_item: CompoundTag, slot: int, map_id: int) -> None:
    raw_item["Count"] = ByteTag(1)
    raw_item["Damage"] = ShortTag(0)
    raw_item["Name"] = StringTag("minecraft:filled_map")
    raw_item["Slot"] = ByteTag(slot)
    raw_item.setdefault("WasPickedUp", ByteTag(0))
    tag = raw_item.get("tag")
    if not isinstance(tag, CompoundTag):
        tag = CompoundTag()
        raw_item["tag"] = tag
    tag["map_uuid"] = LongTag(map_id)


def _find_free_inventory_slot(inventory: ListTag) -> int:
    used_slots = {
        _tag_int(item.get("Slot"))
        for item in inventory
        if hasattr(item, "get") and _tag_int(item.get("Count")) > 0 and _tag_str(item.get("Name"))
    }
    return next((candidate for candidate in range(36) if candidate not in used_slots), len(used_slots))


def _add_filled_map_to_inventory_plain(player: PlayerEntry, map_id: int) -> InventoryItem:
    if not player.parsed or player.root is None:
        raise ValueError("该玩家记录无法解析，不能添加物品。")
    inventory = player.root.get("Inventory")
    if inventory is None:
        inventory = ListTag(element_type=10)
        player.root["Inventory"] = inventory
    if not isinstance(inventory, ListTag):
        raise ValueError("Unsupported Inventory tag format.")
    slot = _find_free_inventory_slot(inventory)
    raw_item = _clone_filled_map_template(inventory) or _new_filled_map_item(map_id)
    _set_filled_map_item_fields(raw_item, slot, map_id)
    replaced_empty_slot = False
    for index, existing in enumerate(inventory):
        if not hasattr(existing, "get"):
            continue
        if _tag_int(existing.get("Slot")) == slot and (_tag_int(existing.get("Count")) <= 0 or not _tag_str(existing.get("Name"))):
            inventory[index] = raw_item
            replaced_empty_slot = True
            break
    if not replaced_empty_slot:
        inventory.append(raw_item)
    item = InventoryItem("Inventory", slot, "minecraft:filled_map", 1, 0, raw_item)
    player.inventory = _inventory_from_root(player.root)
    return item


def _add_filled_map_to_player_plain(world_path: Path, player_key: bytes, map_id: int) -> tuple[PlayerEntry, InventoryItem]:
    player = _read_player_plain(world_path, player_key)
    item = _add_filled_map_to_inventory_plain(player, map_id)
    _save_player_plain(world_path, player)
    return player, item


def _clear_players_plain(world_path: Path) -> int:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        keys = [key for key, _ in db.iterate() if is_player_key(key)]
        for key in keys:
            db.delete(key)
        return len(keys)
    finally:
        db.close()


def _player_id_hash(key: bytes) -> str:
    return diagnostics.hash_bytes(key)


def scan_players(world_path: Path) -> list[PlayerEntry]:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start("player_scan", {"world_path": world_path}, "player")
    counters: dict[str, Any] = {
        "players_total": 0,
        "local_player_found": False,
        "remote_players_found": 0,
        "players_decoded": 0,
        "players_failed": 0,
        "inventories_decoded": 0,
        "inventories_failed": 0,
        "unsupported_player_records": 0,
        "china_edition_local_player_detected": False,
    }
    try:
        stage_started = perf_counter()
        players = _scan_players_plain(world_path)
        diagnostics.log_operation_stage(operation_id, "player_key_scan_time", perf_counter() - stage_started, {"records": len(players)}, "player")
        for player in players:
            counters["players_total"] += 1
            if player.is_local:
                counters["local_player_found"] = True
                if not player.parsed:
                    counters["china_edition_local_player_detected"] = True
                    diagnostics.log_structured(
                        "WARN",
                        "player",
                        "local_player_decode",
                        "local_player_decode_failed",
                        {
                            "local_player_found": True,
                            "local_player_decode_failed": True,
                            "reason": player.error,
                            "fallback": "raw_read_only",
                            "ui_state": "not_editable",
                        },
                        operation_id,
                    )
            else:
                counters["remote_players_found"] += 1
            if player.parsed:
                counters["players_decoded"] += 1
                counters["inventories_decoded"] += 1
            else:
                counters["players_failed"] += 1
                counters["inventories_failed"] += 1
                counters["unsupported_player_records"] += 1
        diagnostics.log_operation_stage(operation_id, "local_player_read_time", 0.0, {"found": counters["local_player_found"]}, "player")
        diagnostics.log_operation_stage(operation_id, "player_nbt_decode_time", 0.0, {"decoded": counters["players_decoded"]}, "player")
        diagnostics.log_operation_stage(operation_id, "inventory_decode_time", 0.0, {"decoded": counters["inventories_decoded"]}, "player")
        diagnostics.log_operation_stage(operation_id, "ender_chest_decode_time", 0.0, {"included": True}, "player")
        diagnostics.log_operation_summary(operation_id, True, perf_counter() - started, counters, module="player")
        return players
    except Exception as exc:
        diagnostics.log_exception(operation_id, "player", "scan", exc, {"world_path": world_path})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, counters, errors=[str(exc)], module="player")
        raise


def delete_player(world_path: Path, key: bytes) -> None:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "player_inventory_edit",
        {"world_path": world_path, "player_id_hash": _player_id_hash(key), "edit_type": "delete_player"},
        "player",
    )
    try:
        _delete_player_plain(world_path, key)
        diagnostics.log_operation_summary(operation_id, True, perf_counter() - started, {"batch_put_count": 1}, module="player")
    except Exception as exc:
        diagnostics.log_exception(operation_id, "player", "delete_player", exc, {"player_id_hash": _player_id_hash(key)})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="player")
        raise


def save_player(world_path: Path, player: PlayerEntry) -> None:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "player_inventory_edit",
        {
            "world_path": world_path,
            "player_id_hash": _player_id_hash(player.key),
            "display_name_safe": player.key_text if len(player.key_text) < 64 else "<long>",
            "edit_type": "save_player",
            "inventory_items_count": len(player.inventory),
        },
        "player",
    )
    try:
        _save_player_plain(world_path, player)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "player_id_hash": _player_id_hash(player.key),
                "inventory_dirty": True,
                "write_target": "temp_world",
                "batch_put_count": 1,
            },
            module="player",
        )
    except Exception as exc:
        diagnostics.log_exception(operation_id, "player", "save_player", exc, {"player_id_hash": _player_id_hash(player.key)})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="player")
        raise


def add_filled_map_to_inventory(player: PlayerEntry, map_id: int) -> InventoryItem:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "map_art_insert_item",
        {
            "target_type": "local_player" if player.is_local else "player",
            "target_player_id_hash": _player_id_hash(player.key),
            "slot_count_requested": 1,
            "map_id": map_id,
        },
        "player",
    )
    try:
        item = _add_filled_map_to_inventory_plain(player, map_id)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "target_type": "local_player" if player.is_local else "player",
                "target_player_id_hash": _player_id_hash(player.key),
                "slot_count_requested": 1,
                "slot_count_inserted": 1,
                "item_nbt_created": True,
                "inventory_write_success": False,
                "unsupported_inventory_format": False,
                "affected_slots": [item.slot],
            },
            module="player",
        )
        return item
    except Exception as exc:
        diagnostics.log_exception(operation_id, "player", "map_art_insert_item", exc, {"unsupported_inventory_format": True})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="player")
        raise


def add_filled_map_to_player(world_path: Path, player_key: bytes, map_id: int) -> PlayerEntry:
    started = perf_counter()
    target_is_local = player_key == LOCAL_PLAYER_KEY
    operation_id = diagnostics.log_operation_start(
        "map_art_insert_item",
        {
            "world_path": world_path,
            "target_type": "local_player" if target_is_local else "player",
            "target_player_id_hash": _player_id_hash(player_key),
            "slot_count_requested": 1,
            "map_id": map_id,
            "write_strategy": "reload_player_then_patch_inventory",
        },
        "player",
    )
    try:
        player, item = _add_filled_map_to_player_plain(world_path, player_key, map_id)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "target_type": "local_player" if target_is_local else "player",
                "target_player_id_hash": _player_id_hash(player_key),
                "slot_count_requested": 1,
                "slot_count_inserted": 1,
                "item_nbt_created": True,
                "inventory_write_success": True,
                "unsupported_inventory_format": False,
                "affected_slots": [item.slot],
                "inventory_items_count": len(player.inventory),
                "batch_put_count": 1,
            },
            module="player",
        )
        return player
    except Exception as exc:
        diagnostics.log_exception(operation_id, "player", "map_art_insert_item", exc, {"unsupported_inventory_format": True})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="player")
        raise


def clear_players(world_path: Path) -> int:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start("player_inventory_edit", {"world_path": world_path, "edit_type": "clear_players"}, "player")
    try:
        count = _clear_players_plain(world_path)
        diagnostics.log_operation_summary(operation_id, True, perf_counter() - started, {"deleted": count, "batch_put_count": count}, module="player")
        return count
    except Exception as exc:
        diagnostics.log_exception(operation_id, "player", "clear_players", exc, {"world_path": world_path})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="player")
        raise


def tag_display_value(tag: Any) -> str:
    if hasattr(tag, "py_str"):
        return str(tag.py_str)
    if hasattr(tag, "py_int"):
        return str(tag.py_int)
    if hasattr(tag, "py_float"):
        return str(tag.py_float)
    if hasattr(tag, "__len__") and not isinstance(tag, (str, bytes)):
        try:
            return f"{len(tag)} entries"
        except Exception:
            pass
    return str(tag)


def _walk_item_values(value: Any):
    if hasattr(value, "items"):
        for key, child in value.items():
            yield str(key), child
            yield from _walk_item_values(child)
    elif hasattr(value, "__iter__") and not isinstance(value, (str, bytes)):
        try:
            for child in value:
                yield from _walk_item_values(child)
        except Exception:
            return


def map_key_candidates(item: InventoryItem) -> list[bytes]:
    candidates: list[str] = []
    if item.damage:
        candidates.append(f"map_{item.damage}")
    for key, value in _walk_item_values(item.raw):
        if "map" not in key.lower():
            continue
        if hasattr(value, "py_int"):
            candidates.append(f"map_{int(value.py_int)}")
        elif hasattr(value, "py_str") and value.py_str:
            text = value.py_str
            candidates.append(text if text.startswith("map_") else f"map_{text}")
    unique = []
    for candidate in candidates:
        encoded = candidate.encode("utf-8")
        if encoded not in unique:
            unique.append(encoded)
    return unique
