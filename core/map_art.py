from __future__ import annotations

import struct
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

from core import diagnostics
from core.bedrock_nbt import (
    ByteArrayTag,
    ByteTag,
    CompoundTag,
    IntTag,
    ListTag,
    LongTag,
    NamedTag,
    ShortTag,
    load,
)
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from .leveldb_backend import open_leveldb
from .map_art_flags import apply_map_lock


MAP_SIZE = 128
THUMBNAIL_SIZE = 64
RGBA_COLOR_BYTES = MAP_SIZE * MAP_SIZE * 4
INDEX_COLOR_BYTES = MAP_SIZE * MAP_SIZE
COLORS_TAG_PATTERN = b"\x07\x06\x00colors"


@dataclass(frozen=True)
class MapArtEntry:
    key: bytes
    key_text: str
    image: QImage
    color_length: int


@dataclass(frozen=True)
class MapArtCleanupPlan:
    mode: str
    candidates: list[MapArtEntry]
    total_maps: int
    blank_maps: int
    referenced_maps: int
    referenced_blank_maps: int
    checked_records: int
    parsed_records: int


def _map_key_text(key: bytes) -> str:
    try:
        return key.decode("utf-8")
    except UnicodeDecodeError:
        return key.hex()


def _map_id_from_key(key: bytes) -> int | None:
    try:
        return int(key.decode("utf-8").removeprefix("map_"))
    except Exception:
        return None


def _find_colors(value: bytes) -> tuple[int, int]:
    index = value.find(COLORS_TAG_PATTERN)
    if index < 0:
        raise ValueError("This map record does not contain a colors byte array.")
    length_offset = index + len(COLORS_TAG_PATTERN)
    if length_offset + 4 > len(value):
        raise ValueError("The colors byte array length is truncated.")
    length = struct.unpack("<i", value[length_offset : length_offset + 4])[0]
    data_offset = length_offset + 4
    if length < 0 or data_offset + length > len(value):
        raise ValueError("The colors byte array points outside the map record.")
    return data_offset, length


def _image_from_colors(colors: bytes) -> QImage:
    if len(colors) == RGBA_COLOR_BYTES:
        return QImage(colors, MAP_SIZE, MAP_SIZE, QImage.Format.Format_RGBA8888).copy()
    if len(colors) == INDEX_COLOR_BYTES:
        image = QImage(MAP_SIZE, MAP_SIZE, QImage.Format.Format_RGBA8888)
        for y in range(MAP_SIZE):
            for x in range(MAP_SIZE):
                value = colors[y * MAP_SIZE + x]
                image.setPixelColor(x, y, QColor(value, value, value, 255))
        return image
    raise ValueError(f"Unsupported map colors length: {len(colors)}")


def _thumbnail(image: QImage) -> QImage:
    return image.scaled(
        THUMBNAIL_SIZE,
        THUMBNAIL_SIZE,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.FastTransformation,
    )


def _is_empty_colors(colors: bytes) -> bool:
    return not colors or all(value == 0 for value in colors)


def image_to_rgba_colors(path: Path) -> tuple[QImage, bytes]:
    source = QImage(str(path))
    if source.isNull():
        raise ValueError("无法读取选择的图像。")
    source = source.convertToFormat(QImage.Format.Format_RGBA8888)
    scaled = source.scaled(
        MAP_SIZE,
        MAP_SIZE,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    x = max(0, (scaled.width() - MAP_SIZE) // 2)
    y = max(0, (scaled.height() - MAP_SIZE) // 2)
    image = scaled.copy(x, y, MAP_SIZE, MAP_SIZE).convertToFormat(QImage.Format.Format_RGBA8888)
    colors = bytearray()
    for py in range(MAP_SIZE):
        for px in range(MAP_SIZE):
            color = image.pixelColor(px, py)
            colors.extend((color.red(), color.green(), color.blue(), color.alpha()))
    return image, bytes(colors)


def _scan_map_art_plain(
    world_path: Path,
    progress: Callable[[int, str], None] | None = None,
    include_empty: bool = False,
) -> list[MapArtEntry]:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        map_records = [(key, value) for key, value in db.iterate() if key.startswith(b"map_")]
        total = len(map_records)
        entries: list[MapArtEntry] = []
        for index, (key, value) in enumerate(map_records, start=1):
            try:
                offset, length = _find_colors(value)
                colors = value[offset : offset + length]
                if not include_empty and _is_empty_colors(colors):
                    continue
                image = _image_from_colors(colors)
                entries.append(MapArtEntry(key, _map_key_text(key), _thumbnail(image), length))
            except Exception:
                pass
            if progress and (index == 1 or index % 20 == 0 or index == total):
                progress(int(index / max(1, total) * 100), f"正在读取地图画 {index}/{total}")
        return entries
    finally:
        db.close()


def scan_map_art(
    world_path: Path,
    progress: Callable[[int, str], None] | None = None,
    include_empty: bool = False,
) -> list[MapArtEntry]:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "map_art_scan",
        {
            "world_path": world_path,
            "search_scope": "db",
            "include_locked_maps": True,
            "include_empty_maps": include_empty,
            "include_item_references": False,
        },
        "map_art",
    )
    counters: dict[str, Any] = {
        "maps_total": 0,
        "maps_decoded": 0,
        "maps_failed": 0,
        "maps_empty": 0,
        "maps_locked": 0,
        "maps_with_item_reference": 0,
        "item_references_total": 0,
        "max_map_id": None,
        "duplicate_map_ids": 0,
        "unknown_map_records": 0,
    }
    try:
        stage_started = perf_counter()
        db = open_leveldb(world_path / "db", create_if_missing=False)
        try:
            map_keys = [key for key, _value in db.iterate() if key.startswith(b"map_")]
        finally:
            db.close()
        seen_ids: set[int] = set()
        for key in map_keys:
            map_id = _map_id_from_key(key)
            if map_id is None:
                counters["unknown_map_records"] += 1
            else:
                if map_id in seen_ids:
                    counters["duplicate_map_ids"] += 1
                seen_ids.add(map_id)
                current_max = counters["max_map_id"]
                counters["max_map_id"] = map_id if current_max is None else max(int(current_max), map_id)
        counters["maps_total"] = len(map_keys)
        diagnostics.log_operation_stage(
            operation_id,
            "map_key_scan_time",
            perf_counter() - stage_started,
            {"records": len(map_keys)},
            "map_art",
        )
        stage_started = perf_counter()
        entries = _scan_map_art_plain(world_path, progress, include_empty)
        counters["maps_decoded"] = len(entries)
        counters["maps_empty"] = max(0, counters["maps_total"] - len(entries)) if not include_empty else 0
        diagnostics.log_operation_stage(
            operation_id,
            "map_nbt_decode_time",
            perf_counter() - stage_started,
            {"decoded_entries": len(entries)},
            "map_art",
        )
        diagnostics.log_operation_stage(operation_id, "map_color_decode_time", 0.0, {"included_in": "map_nbt_decode_time"}, "map_art")
        diagnostics.log_operation_stage(operation_id, "map_preview_build_time", 0.0, {"included_in": "map_nbt_decode_time"}, "map_art")
        diagnostics.log_operation_stage(operation_id, "map_item_reference_scan_time", 0.0, {"status": "not_scanned"}, "map_art")
        diagnostics.log_operation_summary(operation_id, True, perf_counter() - started, counters, module="map_art")
        return entries
    except Exception as exc:
        counters["maps_failed"] = max(1, int(counters.get("maps_failed", 0)))
        diagnostics.log_exception(operation_id, "map_art", "scan", exc, {"world_path": world_path})
        diagnostics.log_operation_summary(
            operation_id,
            False,
            perf_counter() - started,
            counters,
            errors=[str(exc)],
            module="map_art",
        )
        raise


def build_map_art_cleanup_plan(
    world_path: Path,
    mode: str,
    progress: Callable[[int, str], None] | None = None,
) -> MapArtCleanupPlan:
    if mode != "blank_all":
        raise ValueError("Unsupported map cleanup mode.")

    if progress:
        progress(0, "正在读取地图画")
    db = open_leveldb(world_path / "db", create_if_missing=False)
    all_entries: list[MapArtEntry] = []
    blank_keys: set[bytes] = set()
    try:
        map_records = [(key, value) for key, value in db.iterate() if key.startswith(b"map_")]
        total = len(map_records)
        for index, (key, value) in enumerate(map_records, start=1):
            try:
                offset, length = _find_colors(value)
                colors = value[offset : offset + length]
                image = _image_from_colors(colors)
                entry = MapArtEntry(key, _map_key_text(key), _thumbnail(image), length)
                all_entries.append(entry)
                if _is_empty_colors(colors):
                    blank_keys.add(key)
            except Exception:
                pass
            if progress and (index == 1 or index % 50 == 0 or index == total):
                progress(int(index / max(1, total) * 100), f"正在检测空白地图 {index}/{total}")
    finally:
        db.close()

    candidates = [entry for entry in all_entries if entry.key in blank_keys]

    if progress:
        progress(100, f"检测完成，找到 {len(candidates)} 张空白地图")
    return MapArtCleanupPlan(
        mode=mode,
        candidates=candidates,
        total_maps=len(all_entries),
        blank_maps=len(blank_keys),
        referenced_maps=-1,
        referenced_blank_maps=-1,
        checked_records=len(all_entries),
        parsed_records=len(all_entries),
    )


def _load_map_art_image_plain(world_path: Path, key: bytes) -> tuple[QImage, int]:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        value = db.get(key)
        offset, length = _find_colors(value)
        return _image_from_colors(value[offset : offset + length]), length
    finally:
        db.close()


def _replace_map_art_plain(world_path: Path, key: bytes, rgba_colors: bytes, lock_map: bool | None = None) -> None:
    if len(rgba_colors) != RGBA_COLOR_BYTES:
        raise ValueError("Replacement image must be 128x128 RGBA data.")
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        value = db.get(key)
        offset, length = _find_colors(value)
        if length != RGBA_COLOR_BYTES:
            raise ValueError("当前地图画不是 RGBA 格式，暂不能安全替换。")
        patched = apply_map_lock(value[:offset] + rgba_colors + value[offset + length :], lock_map)
        db.put(key, patched)
    finally:
        db.close()


def _delete_map_art_records_plain(world_path: Path, keys: list[bytes], compact: bool = False) -> int:
    if not keys:
        return 0
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        deleted = 0
        for key in keys:
            try:
                db.delete(key)
                deleted += 1
            except Exception:
                pass
        return deleted
    finally:
        db.close()


def _create_map_art_plain(world_path: Path, rgba_colors: bytes) -> tuple[int, bytes]:
    if len(rgba_colors) != RGBA_COLOR_BYTES:
        raise ValueError("Map image must be 128x128 RGBA data.")
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        template = _load_map_template(db)
        map_id = _next_map_id(db)
        root = template.compound
        root["colors"] = ByteArrayTag(bytearray(rgba_colors))
        root["mapId"] = LongTag(map_id)
        root["height"] = ShortTag(MAP_SIZE)
        root["width"] = ShortTag(MAP_SIZE)
        root.setdefault("decorations", ListTag())
        root.setdefault("dimension", ByteTag(0))
        root.setdefault("fullyExplored", ByteTag(0))
        root.setdefault("mapLocked", ByteTag(0))
        root.setdefault("parentMapId", LongTag(-1))
        root.setdefault("scale", ByteTag(4))
        root.setdefault("unlimitedTracking", ByteTag(0))
        root.setdefault("xCenter", IntTag(0))
        root.setdefault("zCenter", IntTag(0))
        buffer = BytesIO()
        template.save_to(buffer, compressed=False, little_endian=True)
        key = f"map_{map_id}".encode("utf-8")
        db.put(key, buffer.getvalue())
        return map_id, key
    finally:
        db.close()


def load_map_art_image(world_path: Path, key: bytes) -> tuple[QImage, int]:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "map_art_read",
        {"world_path": world_path, "map_id": _map_id_from_key(key), "key_hash": diagnostics.hash_bytes(key)},
        "map_art",
    )
    try:
        image, length = _load_map_art_image_plain(world_path, key)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {"map_id": _map_id_from_key(key), "color_length": length},
            module="map_art",
        )
        return image, length
    except Exception as exc:
        diagnostics.log_exception(operation_id, "map_art", "read", exc, {"map_id": _map_id_from_key(key), "key_hash": diagnostics.hash_bytes(key)})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="map_art")
        raise


def replace_map_art(world_path: Path, key: bytes, rgba_colors: bytes, lock_map: bool | None = None) -> None:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "map_art_replace",
        {
            "world_path": world_path,
            "target_map_id": _map_id_from_key(key),
            "key_hash": diagnostics.hash_bytes(key),
            "source_image_size": len(rgba_colors),
            "resized_size": [MAP_SIZE, MAP_SIZE],
            "dither_enabled": False,
            "minecraft_palette_version": "rgba_direct",
        },
        "map_art",
    )
    try:
        _replace_map_art_plain(world_path, key, rgba_colors, lock_map)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "target_map_id": _map_id_from_key(key),
                "colors_converted": MAP_SIZE * MAP_SIZE,
                "batch_put_count": 1,
                "preview_updated": True,
            },
            module="map_art",
        )
    except Exception as exc:
        diagnostics.log_exception(operation_id, "map_art", "map_art_replace_failed", exc, {"target_map_id": _map_id_from_key(key)})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="map_art")
        raise


def delete_map_art_records(world_path: Path, keys: list[bytes], compact: bool = False) -> int:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "map_art_delete",
        {"world_path": world_path, "selected_map_ids_count": len(keys), "compact": compact},
        "map_art",
    )
    try:
        deleted = _delete_map_art_records_plain(world_path, keys, compact)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {"selected_map_ids_count": len(keys), "deleted": deleted, "batch_put_count": deleted},
            module="map_art",
        )
        return deleted
    except Exception as exc:
        diagnostics.log_exception(operation_id, "map_art", "delete", exc, {"selected_map_ids_count": len(keys)})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="map_art")
        raise


def create_map_art(world_path: Path, rgba_colors: bytes) -> tuple[int, bytes]:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "map_art_create",
        {
            "world_path": world_path,
            "input_image_size": len(rgba_colors),
            "split_width_maps": 1,
            "split_height_maps": 1,
            "placed_into_inventory": False,
        },
        "map_art",
    )
    try:
        map_id, key = _create_map_art_plain(world_path, rgba_colors)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "maps_created": 1,
                "new_map_ids": [map_id],
                "max_map_id_before": max(-1, map_id - 1),
                "max_map_id_after": map_id,
                "placed_into_inventory": False,
                "batch_put_count": 1,
            },
            module="map_art",
        )
        return map_id, key
    except Exception as exc:
        diagnostics.log_exception(operation_id, "map_art", "create", exc, {"world_path": world_path})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="map_art")
        raise


def _load_map_template(db) -> NamedTag:
    for key, value in db.iterate():
        if not key.startswith(b"map_"):
            continue
        try:
            tag = load(value, compressed=False, little_endian=True)
            if "colors" in tag.compound and "mapId" in tag.compound:
                return tag
        except Exception:
            continue
    return NamedTag(
        CompoundTag(
            {
                "colors": ByteArrayTag(bytearray(RGBA_COLOR_BYTES)),
                "decorations": ListTag(),
                "dimension": ByteTag(0),
                "fullyExplored": ByteTag(0),
                "height": ShortTag(MAP_SIZE),
                "mapId": LongTag(0),
                "mapLocked": ByteTag(0),
                "parentMapId": LongTag(-1),
                "scale": ByteTag(4),
                "unlimitedTracking": ByteTag(0),
                "width": ShortTag(MAP_SIZE),
                "xCenter": IntTag(0),
                "zCenter": IntTag(0),
            }
        )
    )


def _next_map_id(db) -> int:
    ids: list[int] = []
    for key, _ in db.iterate():
        if not key.startswith(b"map_"):
            continue
        try:
            ids.append(int(key[4:].decode("utf-8")))
        except ValueError:
            continue
    if not ids:
        return 0
    return max(ids) + 1
