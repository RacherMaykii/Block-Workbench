from __future__ import annotations

import json
import string
import struct
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

from core import diagnostics
from core.bedrock_nbt import load, utf8_decoder, utf8_escape_decoder

from .leveldb_backend import open_leveldb
from .player_data import is_player_key


CATEGORY_LABELS = {
    "all": "全部",
    "map_art": "地图画",
    "player": "玩家",
    "ticking_area": "常加载区域",
    "village": "村庄数据",
    "scoreboard": "计分板",
    "portal_cache": "传送门缓存",
    "mobevents": "mobevents",
    "biome_data": "BiomeData",
    "autonomous_entities": "AutonomousEntities",
    "dimension": "维度数据",
    "chunk": "区块数据",
    "other": "其他",
}


@dataclass(frozen=True)
class DbRecord:
    key: bytes
    key_text: str
    category: str
    size: int
    value: bytes
    nbt: Any | None
    error: str

    @property
    def category_label(self) -> str:
        return CATEGORY_LABELS.get(self.category, self.category)

    @property
    def parse_status(self) -> str:
        return "NBT" if self.nbt is not None else "原始"


def _scan_db_records_plain(world_path: Path, category: str | None = None, limit: int | None = None) -> list[DbRecord]:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        records: list[DbRecord] = []
        for key, value in db.iterate():
            record_category = classify_key(key)
            if category and category != "all" and record_category != category:
                continue
            nbt, error = (None, "")
            if record_category != "chunk" and len(value) <= 1024 * 1024:
                nbt, error = try_parse_nbt(value)
            records.append(DbRecord(key, key_text(key), record_category, len(value), value, nbt, error))
            if limit and len(records) >= limit:
                break
        return records
    finally:
        db.close()


def scan_db_records(world_path: Path, category: str | None = None, limit: int | None = None) -> list[DbRecord]:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "world_db_scan",
        {"world_path": world_path, "category": category or "all", "limit": limit},
        "world_tools",
    )
    try:
        records = _scan_db_records_plain(world_path, category, limit)
        counters: dict[str, Any] = {"records": len(records)}
        for record in records:
            counters[record.category] = int(counters.get(record.category, 0)) + 1
        diagnostics.log_operation_summary(operation_id, True, perf_counter() - started, counters, module="world_tools")
        return records
    except Exception as exc:
        diagnostics.log_exception(operation_id, "world_tools", "scan_db_records", exc, {"category": category})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="world_tools")
        raise


def _storage_health_report_plain(world_path: Path) -> dict[str, int]:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        stats = {
            "total_records": 0,
            "total_bytes": 0,
            "map_art": 0,
            "player": 0,
            "ticking_area": 0,
            "village": 0,
            "scoreboard": 0,
            "portal_cache": 0,
            "nbt_records": 0,
            "raw_records": 0,
        }
        for key, value in db.iterate():
            stats["total_records"] += 1
            stats["total_bytes"] += len(value)
            category = classify_key(key)
            if category in stats:
                stats[category] += 1
            if category != "chunk" and len(value) <= 1024 * 1024:
                nbt, _ = try_parse_nbt(value)
                if nbt is None:
                    stats["raw_records"] += 1
                else:
                    stats["nbt_records"] += 1
        return stats
    finally:
        db.close()


def storage_health_report(world_path: Path) -> dict[str, int]:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start("world_health_check", {"world_path": world_path}, "world_tools")
    try:
        stats = _storage_health_report_plain(world_path)
        report_dir = diagnostics.DIAGNOSTIC_DIR if hasattr(diagnostics, "DIAGNOSTIC_DIR") else None
        diagnostics.log_operation_summary(operation_id, True, perf_counter() - started, stats, module="world_tools")
        try:
            from .constants import DIAGNOSTIC_DIR

            DIAGNOSTIC_DIR.mkdir(parents=True, exist_ok=True)
            (DIAGNOSTIC_DIR / "world_health_report.json").write_text(
                json.dumps({"operation_id": operation_id, "stats": stats}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
        return stats
    except Exception as exc:
        diagnostics.log_exception(operation_id, "world_tools", "world_health_check", exc, {"world_path": world_path})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="world_tools")
        raise


def delete_records(world_path: Path, keys: list[bytes]) -> int:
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


def put_record(world_path: Path, key: bytes, value: bytes, old_key: bytes | None = None) -> None:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        db.put(key, value)
        if old_key and old_key != key:
            try:
                db.delete(old_key)
            except Exception:
                pass
    finally:
        db.close()


def export_records_json(path: Path, records: list[DbRecord]) -> None:
    data = [
        {
            "key": record.key_text,
            "category": record.category_label,
            "size": record.size,
            "parse_status": record.parse_status,
            "error": record.error,
        }
        for record in records
    ]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def record_summary(record: DbRecord, limit: int = 5) -> str:
    if record.nbt is None:
        return hex_preview(record.value, 48).replace("\n", " | ")
    root = getattr(record.nbt, "compound", None)
    if root is None or not hasattr(root, "items"):
        return record.parse_status
    parts = []
    for index, (key, value) in enumerate(root.items()):
        if index >= limit:
            parts.append("...")
            break
        parts.append(f"{key}={_tag_short_value(value)}")
    return "; ".join(parts)


def _tag_short_value(value: Any) -> str:
    if hasattr(value, "py_str"):
        return str(value.py_str)
    if hasattr(value, "py_int"):
        return str(value.py_int)
    if hasattr(value, "py_float"):
        return str(value.py_float)
    try:
        return f"{len(value)} entries"
    except Exception:
        return type(value).__name__


def classify_key(key: bytes) -> str:
    lower = key.lower()
    text = _printable_text(key)
    if _parse_chunk_key(key) is not None:
        return "chunk"
    if key.startswith(b"map_"):
        return "map_art"
    if is_player_key(key):
        return "player"
    if lower.startswith(b"tickingarea"):
        return "ticking_area"
    if lower.startswith(b"village") or lower.startswith(b"mvillages"):
        return "village"
    if lower.startswith(b"scoreboard"):
        return "scoreboard"
    if lower.startswith(b"portals"):
        return "portal_cache"
    if lower.startswith(b"mobevents"):
        return "mobevents"
    if lower.startswith(b"biomedata"):
        return "biome_data"
    if lower.startswith(b"autonomousentities"):
        return "autonomous_entities"
    if text and text.startswith("dimension"):
        return "dimension"
    return "other"


def key_text(key: bytes) -> str:
    parsed = _parse_chunk_key(key)
    if parsed is not None:
        cx, cz, dim, kind, cy = parsed
        dim_text = {None: "overworld", 1: "nether", 2: "end"}.get(dim, str(dim))
        if cy is None:
            return f"chunk {dim_text} ({cx}, {cz}) {kind}"
        return f"chunk {dim_text} ({cx}, {cz}) subchunk {cy}"
    text = _printable_text(key)
    if text is not None:
        return text
    return "0x" + key.hex()


def try_parse_nbt(value: bytes):
    errors = []
    for decoder in (utf8_decoder, utf8_escape_decoder):
        try:
            return load(value, compressed=False, little_endian=True, string_decoder=decoder), ""
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    return None, "; ".join(errors)


def hex_preview(value: bytes, limit: int = 512) -> str:
    data = value[:limit]
    lines = []
    for offset in range(0, len(data), 16):
        chunk = data[offset : offset + 16]
        hex_part = " ".join(f"{byte:02x}" for byte in chunk)
        ascii_part = "".join(chr(byte) if 32 <= byte <= 126 else "." for byte in chunk)
        lines.append(f"{offset:08x}  {hex_part:<47}  {ascii_part}")
    if len(value) > limit:
        lines.append(f"... 仅显示前 {limit} 字节，共 {len(value)} 字节")
    return "\n".join(lines)


def _printable_text(key: bytes) -> str | None:
    try:
        text = key.decode("utf-8")
    except UnicodeDecodeError:
        return None
    printable = set(string.printable) | set("世界工具地图画玩家常加载区域计分板村庄数据传送门缓存维度")
    if not text or any(ch not in printable or ord(ch) < 32 for ch in text):
        return None
    return text


def _parse_chunk_key(key: bytes) -> tuple[int, int, int | None, str, int | None] | None:
    if len(key) == 10 and key[8:9] == b"/":
        cx, cz = struct.unpack("<ii", key[:8])
        cy = struct.unpack("b", key[9:10])[0]
        return cx, cz, None, "subchunk", cy
    if len(key) == 14 and key[12:13] == b"/":
        cx, cz, dim = struct.unpack("<iii", key[:12])
        cy = struct.unpack("b", key[13:14])[0]
        return cx, cz, dim, "subchunk", cy
    if len(key) == 9:
        cx, cz = struct.unpack("<ii", key[:8])
        return cx, cz, None, f"tag 0x{key[8]:02x}", None
    if len(key) == 13:
        cx, cz, dim = struct.unpack("<iii", key[:12])
        return cx, cz, dim, f"tag 0x{key[12]:02x}", None
    return None
