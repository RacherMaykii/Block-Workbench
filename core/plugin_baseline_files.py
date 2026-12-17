"""Shared file evidence and locking for session copies, baselines and writeback."""
from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core.plugin_contract import PluginHostAPIError


MAX_BASELINE_BYTES = 256 * 1024 * 1024


def _copy_ignore(directory: str, names: list[str]) -> set[str]:
    return {"LOCK"} if Path(directory).name == "db" and "LOCK" in names else set()


@contextmanager
def _optional_context(lock: Any) -> Iterator[None]:
    if lock is None:
        yield
    else:
        with lock:
            yield


@contextmanager
def _exclusive_existing_lock(lock_path: Path) -> Iterator[None]:
    """Take a read-only Windows share lock only when Bedrock already has LOCK."""
    if not lock_path.exists():
        yield
        return
    if os.name != "nt":
        try:
            with lock_path.open("rb"):
                yield
        except OSError as exc:
            raise PluginHostAPIError("WORLD_BUSY", "无法独占读取现有 LevelDB LOCK 文件。") from exc
        return
    import ctypes
    from ctypes import wintypes

    create_file = ctypes.windll.kernel32.CreateFileW
    create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create_file.restype = wintypes.HANDLE
    handle = create_file(str(lock_path), 0x80000000, 0, None, 3, 0x80, None)  # GENERIC_READ, share none, OPEN_EXISTING
    invalid = wintypes.HANDLE(-1).value
    if handle == invalid:
        raise PluginHostAPIError("WORLD_BUSY", "LevelDB LOCK 文件正被其他进程占用。")
    try:
        yield
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def probe_existing_db_lock(db_path: Path) -> tuple[bool, str]:
    """Check an existing LevelDB LOCK without opening the database or creating files."""
    lock_path = Path(db_path) / "LOCK"
    try:
        with _exclusive_existing_lock(lock_path):
            return False, ""
    except PluginHostAPIError as exc:
        return True, str(exc)


def _directory_size(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file() and not item.is_symlink())


def _file_manifest(path: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for item in sorted(path.rglob("*")):
        if _is_link_like(item):
            raise PluginHostAPIError("UNSAFE_WORLD_LAYOUT", "世界副本中不能包含符号链接或目录联接。")
        if not item.is_file():
            continue
        relative = item.relative_to(path).as_posix()
        if relative == "db/LOCK":
            continue
        digest = hashlib.sha256()
        with item.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        files.append({"path": relative, "bytes": item.stat().st_size, "sha256": digest.hexdigest()})
    return files


def _is_link_like(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _reject_symlinks(path: Path) -> None:
    if _is_link_like(path):
        raise PluginHostAPIError("UNSAFE_WORLD_LAYOUT", "世界副本根目录不能是符号链接或目录联接。")
    for item in path.rglob("*"):
        if _is_link_like(item):
            raise PluginHostAPIError("UNSAFE_WORLD_LAYOUT", "世界副本中不能包含符号链接或目录联接。")


def _manifest_fingerprint(files: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _level_dat_metadata(path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _write_json_atomically(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)
