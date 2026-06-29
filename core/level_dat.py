from __future__ import annotations

import struct
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from time import perf_counter
from typing import Any

from core import diagnostics
from core.bedrock_nbt import ByteTag, IntTag, LongTag, StringTag, load


LEVEL_DAT_HEADER_SIZE = 8


GAME_TYPES = {
    0: "生存",
    1: "创造",
    2: "冒险",
    3: "默认",
    5: "旁观",
}

DIFFICULTIES = {
    0: "和平",
    1: "简单",
    2: "普通",
    3: "困难",
}


@dataclass
class LevelDatInfo:
    path: Path
    header_version: int
    tag: Any
    raw_bytes: bytes

    @property
    def root(self):
        return self.tag.compound


def _read_level_dat_plain(world_path: Path) -> LevelDatInfo:
    path = world_path / "level.dat"
    raw = path.read_bytes()
    if len(raw) < LEVEL_DAT_HEADER_SIZE:
        raise ValueError("level.dat 文件太短，无法读取。")
    header_version = struct.unpack("<i", raw[:4])[0]
    tag = load(raw[LEVEL_DAT_HEADER_SIZE:], compressed=False, little_endian=True)
    return LevelDatInfo(path, header_version, tag, raw)


def read_level_dat(world_path: Path) -> LevelDatInfo:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start("leveldat_read", {"world_path": world_path}, "level_dat")
    path = world_path / "level.dat"
    try:
        info = _read_level_dat_plain(world_path)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "level_dat_exists": path.exists(),
                "level_dat_size": path.stat().st_size if path.exists() else 0,
                "nbt_decode_success": True,
                "fields_read_count": len(info.root),
                "unsupported_fields_count": 0,
            },
            module="level_dat",
        )
        return info
    except Exception as exc:
        diagnostics.log_exception(
            operation_id,
            "level_dat",
            "read",
            exc,
            {"level_dat_exists": path.exists(), "level_dat_size": path.stat().st_size if path.exists() else 0},
        )
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="level_dat")
        raise


def _write_level_dat_plain(info: LevelDatInfo) -> None:
    buffer = BytesIO()
    info.tag.save_to(buffer, compressed=False, little_endian=True)
    payload = buffer.getvalue()
    header = struct.pack("<ii", info.header_version, len(payload))
    info.path.write_bytes(header + payload)
    level_name = get_string(info, "LevelName", "")
    if level_name:
        (info.path.parent / "levelname.txt").write_text(level_name, encoding="utf-8")


def write_level_dat(info: LevelDatInfo) -> None:
    started = perf_counter()
    operation_id = diagnostics.log_operation_start(
        "leveldat_write",
        {"level_dat": info.path, "fields_count": len(info.root)},
        "level_dat",
    )
    try:
        before = info.path.read_bytes() if info.path.exists() else b""
        _write_level_dat_plain(info)
        verify = _read_level_dat_plain(info.path.parent)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "fields_changed": "unknown",
                "backup_created": False,
                "write_success": True,
                "verification_readback_success": bool(verify.root),
                "bytes_before": len(before),
                "bytes_after": info.path.stat().st_size if info.path.exists() else 0,
            },
            module="level_dat",
        )
    except Exception as exc:
        diagnostics.log_exception(operation_id, "level_dat", "write", exc, {"level_dat": info.path})
        diagnostics.log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="level_dat")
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


def get_string(info: LevelDatInfo, key: str, default: str = "") -> str:
    tag = info.root.get(key)
    return tag.py_str if tag is not None and hasattr(tag, "py_str") else default


def get_int(info: LevelDatInfo, key: str, default: int = 0) -> int:
    tag = info.root.get(key)
    return int(tag.py_int) if tag is not None and hasattr(tag, "py_int") else default


def get_long(info: LevelDatInfo, key: str, default: int = 0) -> int:
    return get_int(info, key, default)


def get_bool(info: LevelDatInfo, key: str, default: bool = False) -> bool:
    return bool(get_int(info, key, int(default)))


def set_string(info: LevelDatInfo, key: str, value: str) -> None:
    info.root[key] = StringTag(value)


def set_int(info: LevelDatInfo, key: str, value: int) -> None:
    info.root[key] = IntTag(value)


def set_long(info: LevelDatInfo, key: str, value: int) -> None:
    info.root[key] = LongTag(value)


def set_bool(info: LevelDatInfo, key: str, value: bool) -> None:
    info.root[key] = ByteTag(1 if value else 0)
