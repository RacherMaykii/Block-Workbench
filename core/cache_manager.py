from __future__ import annotations

import json
import hashlib
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from .constants import MAP_CACHE, directory_size_bytes, ensure_app_dirs, normalize_dimension
from .settings import load_settings


CACHE_INDEX_FILE = MAP_CACHE / "cache_index.json"
FINGERPRINT_INDEX_FILE = MAP_CACHE / "world_fingerprints.json"
CACHE_INDEX_VERSION = 1
POSITION_REGION_CACHE_VERSION = 4
_ACCESS_FLUSH_INTERVAL = 100000
_REGISTER_FLUSH_INTERVAL = 100000

_lock = threading.RLock()
_index: dict[str, Any] | None = None
_dirty_accesses = 0
_dirty_registers = 0


def _relative_cache_path(path: Path) -> str | None:
    try:
        return path.resolve().relative_to(MAP_CACHE.resolve()).as_posix()
    except ValueError:
        return None


def _load_index() -> dict[str, Any]:
    global _index
    if _index is not None:
        return _index
    ensure_app_dirs()
    try:
        data = json.loads(CACHE_INDEX_FILE.read_text(encoding="utf-8"))
        if data.get("version") != CACHE_INDEX_VERSION:
            raise ValueError("unsupported cache index")
        entries = data.get("entries")
        if not isinstance(entries, dict):
            raise ValueError("invalid cache index")
        _index = {"version": CACHE_INDEX_VERSION, "entries": entries}
    except Exception:
        _index = {"version": CACHE_INDEX_VERSION, "entries": {}}
    return _index


def _write_index() -> None:
    if _index is None:
        return
    ensure_app_dirs()
    CACHE_INDEX_FILE.write_text(json.dumps(_index, ensure_ascii=False, indent=2), encoding="utf-8")


def _entry_for(path: Path, now: float | None = None) -> tuple[str, dict[str, Any]] | None:
    rel = _relative_cache_path(path)
    if rel is None:
        return None
    if not path.exists() or not path.is_file():
        return None
    stat = path.stat()
    now = now or time.time()
    index = _load_index()
    entries = index["entries"]
    entry = entries.get(rel)
    if not isinstance(entry, dict):
        entry = {
            "created": now,
            "hits": 0,
        }
        entries[rel] = entry
    entry["size"] = int(stat.st_size)
    entry.setdefault("created", now)
    entry.setdefault("hits", 0)
    entry["last_access"] = now
    return rel, entry


def touch_cache_file(path: Path) -> None:
    global _dirty_accesses
    with _lock:
        result = _entry_for(path)
        if result is None:
            return
        _, entry = result
        entry["hits"] = int(entry.get("hits", 0)) + 1
        _dirty_accesses += 1
        if _dirty_accesses >= _ACCESS_FLUSH_INTERVAL:
            _dirty_accesses = 0
            _write_index()


def register_cache_file(path: Path) -> None:
    global _dirty_registers
    with _lock:
        result = _entry_for(path)
        if result is None:
            return
        _, entry = result
        entry["hits"] = max(1, int(entry.get("hits", 0)))
        _dirty_registers += 1
        if _dirty_registers >= _REGISTER_FLUSH_INTERVAL:
            _dirty_registers = 0
            _write_index()


def cache_entry_metadata(path: Path) -> dict[str, Any]:
    rel = _relative_cache_path(path)
    if rel is None:
        return {}
    with _lock:
        entry = _load_index().get("entries", {}).get(rel)
        return dict(entry) if isinstance(entry, dict) else {}


def update_cache_entry_metadata(path: Path, values: dict[str, Any]) -> None:
    rel = _relative_cache_path(path)
    if rel is None:
        return
    with _lock:
        result = _entry_for(path)
        if result is None:
            return
        _, entry = result
        entry.update(values)


def flush_cache_index() -> None:
    global _dirty_accesses, _dirty_registers
    with _lock:
        _dirty_accesses = 0
        _dirty_registers = 0
        started = time.perf_counter()
        _write_index()
        try:
            from . import diagnostics

            diagnostics.record_stage("H8 cache_index 写入", time.perf_counter() - started)
        except Exception:
            pass


def rebuild_cache_index() -> int:
    global _index, _dirty_accesses, _dirty_registers
    with _lock:
        now = time.time()
        entries: dict[str, dict[str, Any]] = {}
        if MAP_CACHE.exists():
            for file_path in MAP_CACHE.rglob("*"):
                if not file_path.is_file() or file_path == CACHE_INDEX_FILE:
                    continue
                rel = _relative_cache_path(file_path)
                if rel is None:
                    continue
                try:
                    stat = file_path.stat()
                except OSError:
                    continue
                old = (_index or {}).get("entries", {}).get(rel, {}) if isinstance(_index, dict) else {}
                entries[rel] = {
                    "size": int(stat.st_size),
                    "hits": int(old.get("hits", 0)) if isinstance(old, dict) else 0,
                    "last_access": float(old.get("last_access", stat.st_mtime)) if isinstance(old, dict) else stat.st_mtime,
                    "created": float(old.get("created", stat.st_ctime)) if isinstance(old, dict) else stat.st_ctime,
                }
        _index = {"version": CACHE_INDEX_VERSION, "entries": entries}
        _dirty_accesses = 0
        _dirty_registers = 0
        _write_index()
        return sum(int(entry.get("size", 0)) for entry in entries.values())


def enforce_cache_limit(limit_mb: int) -> int:
    with _lock:
        limit_bytes = max(16, int(limit_mb)) * 1024 * 1024
        index = _load_index()
        entries = index["entries"]
        total = 0
        stale: list[str] = []
        for rel, entry in list(entries.items()):
            path = MAP_CACHE / rel
            if not path.exists() or not path.is_file():
                stale.append(rel)
                continue
            try:
                size = path.stat().st_size
            except OSError:
                stale.append(rel)
                continue
            entry["size"] = int(size)
            total += int(size)
        for rel in stale:
            entries.pop(rel, None)
        if total <= limit_bytes:
            _write_index()
            return total

        victims = sorted(
            entries.items(),
            key=lambda item: (
                int(item[1].get("hits", 0)),
                float(item[1].get("last_access", 0)),
                float(item[1].get("created", 0)),
                item[0],
            ),
        )
        for rel, entry in victims:
            if total <= limit_bytes:
                break
            path = MAP_CACHE / rel
            try:
                size = int(entry.get("size", path.stat().st_size if path.exists() else 0))
                path.unlink(missing_ok=True)
                total -= size
            except OSError:
                pass
            entries.pop(rel, None)
        _write_index()
        return max(total, 0)


def apply_cache_policy() -> None:
    settings = load_settings()
    if settings.auto_cache_cleanup:
        enforce_cache_limit(settings.cache_limit_mb)


def cache_size_bytes() -> int:
    with _lock:
        try:
            return directory_size_bytes(MAP_CACHE)
        except Exception:
            return 0


def cache_index_entry_count() -> int:
    with _lock:
        return len(_load_index().get("entries", {}))


def cache_debug_snapshot(namespace: str | None, dimension: str, step: int) -> dict[str, Any]:
    dimension = normalize_dimension(dimension)
    dimension_key = dimension.replace("minecraft:", "").replace(":", "_")
    expected_tile_dir = (
        MAP_CACHE
        / "position_regions"
        / str(namespace or "")
        / dimension_key
        / f"v{POSITION_REGION_CACHE_VERSION}"
        / f"step_{step}"
    )
    with _lock:
        entries = dict(_load_index().get("entries", {}))

    namespace_counts: dict[str, int] = {}
    tile_namespace_counts: dict[str, int] = {}
    chunk_namespace_counts: dict[str, int] = {}
    dimension_counts: dict[str, int] = {}
    step_counts: dict[str, int] = {}
    chunk_cache_entries = 0
    tile_cache_entries = 0
    existing_entries = 0
    missing_entries = 0

    for rel in entries:
        parts = rel.split("/")
        if (MAP_CACHE / rel).exists():
            existing_entries += 1
        else:
            missing_entries += 1
        if parts and parts[0] in {"chunk_tiles", "top_surface", "position_tiles"}:
            chunk_cache_entries += 1
            if parts[0] == "position_tiles" and len(parts) > 1:
                chunk_namespace_counts[parts[1]] = chunk_namespace_counts.get(parts[1], 0) + 1
        if parts and parts[0] == "position_regions":
            tile_cache_entries += 1
            if len(parts) > 1:
                namespace_counts[parts[1]] = namespace_counts.get(parts[1], 0) + 1
                tile_namespace_counts[parts[1]] = tile_namespace_counts.get(parts[1], 0) + 1
            if len(parts) > 2:
                dimension_counts[parts[2]] = dimension_counts.get(parts[2], 0) + 1
            for part in parts:
                if part.startswith("step_"):
                    step_counts[part[5:]] = step_counts.get(part[5:], 0) + 1
        if parts and parts[0] == "position_tile_groups":
            tile_cache_entries += 1
            if len(parts) > 1:
                namespace_counts[parts[1]] = namespace_counts.get(parts[1], 0) + 1
                tile_namespace_counts[parts[1]] = tile_namespace_counts.get(parts[1], 0) + 1

    actual_tile_files = cached_region_tile_count(namespace, dimension, step)
    return {
        "cache_root": str(MAP_CACHE),
        "expected_tile_dir": str(expected_tile_dir),
        "expected_tile_dir_exists": expected_tile_dir.exists(),
        "tile_file_count": actual_tile_files,
        "cache_index_entries": len(entries),
        "cache_index_existing_entries": existing_entries,
        "cache_index_missing_entries": missing_entries,
        "chunk_cache_entries": chunk_cache_entries,
        "tile_cache_entries": tile_cache_entries,
        "namespaces": namespace_counts,
        "tile_namespace_counts": tile_namespace_counts,
        "chunk_namespace_counts": chunk_namespace_counts,
        "dimensions": dimension_counts,
        "render_steps": step_counts,
    }


def cached_region_tile_count(namespace: str | None, dimension: str, step: int) -> int:
    if not namespace:
        return 0
    dimension = normalize_dimension(dimension)
    dimension_key = dimension.replace("minecraft:", "").replace(":", "_")
    base = MAP_CACHE / "position_regions" / namespace / dimension_key / f"v{POSITION_REGION_CACHE_VERSION}" / f"step_{step}"
    if not base.exists():
        return 0
    count = 0
    stack = [base]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False) and entry.name.endswith(".png"):
                            count += 1
                    except OSError:
                        pass
        except OSError:
            pass
    return count


def reset_cache_index() -> None:
    global _index, _dirty_accesses, _dirty_registers
    with _lock:
        _index = {"version": CACHE_INDEX_VERSION, "entries": {}}
        _dirty_accesses = 0
        _dirty_registers = 0
        _write_index()


def _legacy_stable_world_namespace(world_path: Path, original_path: Path | None = None, validation_mode: str = "balanced") -> str:
    digest = hashlib.sha1()
    if validation_mode not in {"fast", "balanced", "strict"}:
        validation_mode = "balanced"
    digest.update(f"validation:{validation_mode}".encode("ascii"))
    if original_path is not None:
        digest.update(str(original_path.resolve()).lower().encode("utf-8", errors="replace"))
    else:
        digest.update(str(world_path.resolve()).lower().encode("utf-8", errors="replace"))
    return digest.hexdigest()[:24]


def stable_world_namespace(world_path: Path, original_path: Path | None = None, validation_mode: str = "balanced") -> str:
    digest = hashlib.sha1()
    digest.update(b"world-path-v2")
    identity_path = original_path if original_path is not None else world_path
    digest.update(str(identity_path.resolve()).lower().encode("utf-8", errors="replace"))
    return digest.hexdigest()[:24]


def legacy_world_namespaces(world_path: Path, original_path: Path | None = None) -> list[str]:
    values: list[str] = []
    for path_pair in ((world_path, original_path), (world_path, None)):
        for mode in ("balanced", "fast", "strict"):
            value = _legacy_stable_world_namespace(path_pair[0], path_pair[1], mode)
            if value not in values:
                values.append(value)
    return values


def db_fingerprint(world_path: Path, validation_mode: str = "balanced") -> str:
    digest = hashlib.sha1()
    if validation_mode not in {"fast", "balanced", "strict"}:
        validation_mode = "balanced"
    digest.update(f"db:{validation_mode}".encode("ascii"))

    db_path = world_path / "db"
    stack = [db_path]
    fast_count = 0
    fast_size = 0
    fast_mtime = 0
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in sorted(entries, key=lambda item: item.name):
                    try:
                        rel = Path(entry.path).relative_to(db_path).as_posix()
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        name = entry.name
                        if name in {"LOCK", "LOG", "LOG.old"} or name.startswith("LOG"):
                            continue
                        if not name.endswith((".ldb", ".sst")):
                            continue
                        stat = entry.stat(follow_symlinks=False)
                        fast_count += 1
                        fast_size += stat.st_size
                        fast_mtime = max(fast_mtime, stat.st_mtime_ns)
                        if validation_mode == "fast":
                            continue
                        digest.update(rel.encode("utf-8", errors="replace"))
                        digest.update(str(stat.st_size).encode("ascii"))
                        digest.update(str(stat.st_mtime_ns).encode("ascii"))
                        if validation_mode == "strict":
                            file_digest = hashlib.blake2b(digest_size=16)
                            with open(entry.path, "rb") as handle:
                                while True:
                                    chunk = handle.read(1024 * 1024)
                                    if not chunk:
                                        break
                                    file_digest.update(chunk)
                            digest.update(file_digest.digest())
                    except OSError:
                        pass
        except OSError:
            pass
    if validation_mode == "fast":
        digest.update(str(fast_count).encode("ascii"))
        digest.update(str(fast_size).encode("ascii"))
        digest.update(str(fast_mtime).encode("ascii"))
    return digest.hexdigest()[:24]


def last_db_fingerprint(namespace: str | None) -> str | None:
    if not namespace:
        return None
    try:
        data = json.loads(FINGERPRINT_INDEX_FILE.read_text(encoding="utf-8"))
        value = data.get(str(namespace))
        return str(value) if value else None
    except Exception:
        return None


def save_db_fingerprint(namespace: str | None, fingerprint: str | None) -> None:
    if not namespace or not fingerprint:
        return
    ensure_app_dirs()
    try:
        data = json.loads(FINGERPRINT_INDEX_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    data[str(namespace)] = str(fingerprint)
    FINGERPRINT_INDEX_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def invalidate_position_tiles(
    namespace: str | None,
    dimension: str | None = None,
    chunks: set[tuple[int, int]] | list[tuple[int, int]] | None = None,
) -> None:
    if chunks is None:
        for cache_name in ("position_tiles", "position_regions", "position_tile_groups"):
            base = MAP_CACHE / cache_name
            if namespace:
                base = base / namespace
            if dimension:
                dimension = normalize_dimension(dimension)
                dimension_key = dimension.replace("minecraft:", "").replace(":", "_")
                base = base / dimension_key
            if base.exists():
                shutil.rmtree(base, ignore_errors=True)
        return
    targets = {f"{cx}_{cz}.png" for cx, cz in chunks}
    region_targets = {f"{cx // 32}_{cz // 32}.png" for cx, cz in chunks}
    group_targets = {f"{(cx // 16) * 16}_{(cz // 16) * 16}_16.done" for cx, cz in chunks}
    for cache_name, names in (("position_tiles", targets), ("position_regions", region_targets), ("position_tile_groups", group_targets)):
        base = MAP_CACHE / cache_name
        if namespace:
            base = base / namespace
        if dimension:
            dimension = normalize_dimension(dimension)
            dimension_key = dimension.replace("minecraft:", "").replace(":", "_")
            base = base / dimension_key
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.name in names:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
