from __future__ import annotations

import hashlib
import json
import platform
import shutil
import sys
import threading
import traceback
import uuid
import zipfile
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any, Iterator

from PySide6.QtCore import qVersion

from .constants import (
    APP_VERSION,
    APP_WORKSPACE,
    BIOME_CACHE,
    BUILD_TYPE,
    CHUNK_LIBRARY,
    DIAGNOSTIC_DIR,
    LOG_DIR,
    MAP_CACHE,
    SESSION_WORLD,
    SNAPSHOT_DIR,
    directory_size_bytes,
    ensure_app_dirs,
)


MAX_LINES = 1200
MAX_FILE_BYTES = 8 * 1024 * 1024
SENSITIVE_KEYS_EXACT = {
    "path",
    "world_path",
    "original_path",
    "temp_path",
    "output_path",
    "backup_path",
    "player_id",
    "uuid",
    "xuid",
    "seed",
    "raw",
    "raw_value",
    "nbt",
    "colors",
    "image",
}
SENSITIVE_KEY_SUFFIXES = ("_path", "_raw", "_raw_value", "_nbt", "_colors", "_image")
KNOWN_COUNTERS = (
    "cache_hit_chunks",
    "cache_miss_chunks",
    "dirty_chunks",
    "missing_chunks",
    "cache_hit_tiles",
    "cache_miss_tiles",
    "dirty_tiles",
    "missing_tiles",
    "tile_dirty_reason.cache_file_missing",
    "tile_dirty_reason.fingerprint_missing",
    "tile_dirty_reason.fingerprint_changed",
    "tile_dirty_reason.sparse_position_region",
    "tiles_to_rebuild",
    "chunks_to_rebuild",
    "chunks_covered_by_missing_tiles",
    "chunks_total",
    "tiles_total",
    "avg_chunks_per_tile",
    "rebuilt_chunks",
    "db_changed_but_cache_reused",
    "invalid_sparse_position_tiles",
    "tiles_checked_for_fingerprint",
    "tile_fingerprint_unchanged",
    "tile_fingerprint_changed",
    "tile_fingerprint_missing",
    "cache_hit_tiles_initial",
    "cache_hit_tiles_after_validation",
    "subchunks_requested",
    "subchunks_found",
    "subchunks_palette_checked",
    "subchunks_skipped_all_air_before_decode",
    "subchunks_skipped_all_invalid_before_search",
    "subchunks_block_indices_decoded",
    "subchunks_entered_top_search",
    "subchunks_decoded",
    "subchunks_skipped_missing",
    "subchunks_skipped_all_air",
    "h3_indices_output_type",
    "h3_indices_output_dtype",
    "h3_indices_output_shape",
    "h3_indices_numpy_ready_count",
    "h3_indices_numpy_created_count",
    "h3_indices_numpy_create_time",
    "h3_indices_numpy_copy_count",
    "h3_indices_numpy_view_count",
    "chunks_early_stopped",
    "columns_resolved_total",
    "h4_columns_checked",
    "h4_y_checks_total",
    "h4_avg_y_checks_per_column",
    "h4_max_y_checks_per_column",
    "h4_all_air_subchunks_skipped",
    "h4_palette_all_air_skipped",
    "h4_numpy_fast_path_enabled",
    "h4_numpy_fast_path_used",
    "h4_numpy_fast_path_fallback",
    "h4_numpy_fast_path_fallback_reasons",
    "h4_numpy_indices_convert_time",
    "h4_indices_already_numpy_count",
    "h4_indices_asarray_count",
    "h4_indices_copy_count",
    "h4_indices_astype_count",
    "h4_indices_reshape_count",
    "h4_indices_transpose_count",
    "h4_indices_no_copy_fast_path_count",
    "h4_numpy_visible_mask_time",
    "h4_visible_mask_alloc_count",
    "h4_visible_mask_reuse_count",
    "h4_visible_mask_skipped_all_air_palette",
    "h4_visible_mask_skipped_all_invisible_palette",
    "h4_visible_mask_single_visible_palette_fast_path",
    "h4_visible_mask_buffer_reuse_enabled",
    "h4_numpy_top_y_time",
    "h4_top_y_algorithm",
    "h4_top_y_argmax_time",
    "h4_top_y_weighted_max_time",
    "h4_top_y_bitmask_lookup_time",
    "h4_top_y_lookup_build_time",
    "h4_top_y_algorithm_fallback_count",
    "h4_top_y_algorithm_fallback_reasons",
    "h4_top_y_algorithm_compare_count",
    "h4_top_y_algorithm_mismatch_count",
    "h4_top_y_algorithm_selected_reason",
    "h4_python_fallback_time",
    "h4_numpy_result_columns",
    "h4_numpy_empty_columns",
    "h4_subchunks_processed_top_view",
    "h4_subchunks_skipped_after_all_columns_found",
    "h4_columns_found_by_numpy",
    "h4_columns_remaining_for_lower_subchunks",
    "h4_top_view_merge_time",
    "h4_numpy_debug_compare_enabled",
    "h4_numpy_debug_compared_subchunks",
    "h4_numpy_debug_mismatch_subchunks",
    "h4_numpy_debug_mismatch_columns",
    "h5_resolve_color_calls",
    "h5_top_block_color_requests",
    "h5_palette_table_color_requests",
    "h5_lazy_color_resolve_requests",
    "h5_block_color_cache_requests",
    "h5_block_color_cache_hits",
    "h5_block_color_cache_misses",
    "h5_resolve_color_calls_total",
    "h5_resolve_color_calls_from_palette_build",
    "h5_resolve_color_calls_from_top_view",
    "h5_resolve_color_calls_from_layer_slice",
    "h5_unique_block_states",
    "h5_top_block_state_count",
    "h5_slowest_block_color_resolve",
    "h5_color_from_palette_table",
    "h5_color_from_block_cache",
    "h5_color_fallback",
    "palette_cache_key_samples",
    "palette_cache_hits",
    "palette_cache_misses",
    "palette_cache_scope",
    "palette_cache_size",
    "palette_cache_puts",
    "palette_cache_hit_rate",
    "palette_key_build_time",
    "palette_cache_worker_count",
    "palette_cache_merged_stats",
    "palette_tables_cache_hits",
    "palette_tables_cache_misses",
    "palette_tables_cache_puts",
    "palette_tables_cache_size",
    "palette_tables_cache_hit_rate",
    "palette_tables_build_time",
    "palette_visible_table_build_time",
    "palette_color_table_build_time",
    "palette_color_table_lazy_enabled",
    "palette_color_table_eager_build_count",
    "palette_color_lazy_resolve_count",
    "palette_color_lazy_cache_hits",
    "palette_color_lazy_cache_misses",
    "palette_color_lazy_unique_indices",
    "palette_color_lazy_resolve_time",
    "palette_color_eager_avoided_count",
    "palette_tint_sensitive_entries",
    "palette_unsafe_fallback_entries",
    "block_color_cache_hits",
    "block_color_cache_misses",
    "block_color_cache_bypassed_tint_sensitive",
    "tint_sensitive_total",
    "tint_sensitive_cached",
    "tint_sensitive_bypassed",
    "tint_cache_hits",
    "tint_cache_misses",
    "tint_cache_key_mode",
    "tint_fallback_reasons",
    "tint_default_color_used",
    "tint_biome_color_used",
    "tint_fixed_color_used",
    "tint_unsafe_fallback_used",
    "render_mode",
    "layer_y",
    "cache_key_render_mode",
    "cache_key_layer_y",
    "cache_mode_compatible",
    "cache_mode_mismatch_count",
    "layer_cache_hit_tiles",
    "layer_cache_miss_tiles",
    "top_view_cache_hit_tiles",
    "top_view_cache_miss_tiles",
    "layer_slice_enabled",
    "layer_slice_target_y",
    "layer_slice_subchunk_y",
    "layer_slice_local_y",
    "layer_slice_numpy_used",
    "layer_slice_missing_subchunks",
    "layer_slice_indices_extract_time",
    "layer_slice_color_map_time",
    "layer_slice_color_lazy_used",
    "layer_slice_unique_palette_indices",
    "layer_slice_color_lazy_resolve_time",
    "layer_slice_h4_not_used",
    "layer_slice_tiles_rendered",
    "layer_slice_cache_hit_tiles",
    "layer_slice_cache_miss_tiles",
    "world_size_chunks_total",
    "world_size_tiles_total",
    "world_size_avg_chunks_per_tile",
    "world_size_level",
    "render_plan_mode",
    "render_plan_reason",
    "render_order_mode",
    "estimated_tiles_to_rebuild",
    "estimated_chunks_to_rebuild",
    "estimated_cache_hit_tiles",
    "estimated_cache_miss_tiles",
    "expected_slow_first_render",
    "expected_fast_cache_load",
    "h4_top_y_min",
    "h4_top_y_max",
    "h4_top_y_avg",
    "h4_top_y_most_common",
    "h4_top_y_histogram_summary",
    "flat_world_like_detected",
    "flat_world_like_confidence",
    "tile_fingerprint_input_chunks",
    "tile_fingerprint_input_records",
    "tile_fingerprint_hash_bytes_estimated",
    "tile_fingerprint_next_optimization_candidate",
    "dirty_reason.index_missing",
    "dirty_reason.cache_file_missing",
    "dirty_reason.namespace_mismatch",
    "dirty_reason.dimension_mismatch",
    "dirty_reason.render_step_mismatch",
    "dirty_reason.fingerprint_changed",
    "dirty_reason.version_mismatch",
    "dirty_reason.db_changed_but_cache_reused",
    "dirty_reason.sparse_position_region",
    "dirty_reason.unknown",
)


@dataclass
class StageStats:
    count: int = 0
    total: float = 0.0
    minimum: float | None = None
    maximum: float = 0.0

    def add(self, elapsed: float) -> None:
        self.count += 1
        self.total += elapsed
        self.minimum = elapsed if self.minimum is None else min(self.minimum, elapsed)
        self.maximum = max(self.maximum, elapsed)

    @property
    def average(self) -> float:
        return self.total / self.count if self.count else 0.0


_lock = threading.RLock()
_lines: list[str] = []
_stats: OrderedDict[str, StageStats] = OrderedDict()
_counters: OrderedDict[str, Any] = OrderedDict()
_run_started_at = 0.0
_latest_log: Path | None = None
_session_log: Path | None = None
_last_operation: dict[str, Any] = {}
_last_error_context: dict[str, Any] = {}
_world_context: dict[str, Any] = {}
_log_level = "INFO"
_level_order = {"TRACE": 5, "DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40}


def _timestamp() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _iso_timestamp() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _now_name() -> str:
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def hash_text(value: object, digest_size: int = 12) -> str:
    text = "" if value is None else str(value)
    return hashlib.blake2b(text.encode("utf-8", errors="replace"), digest_size=digest_size).hexdigest()


def hash_bytes(value: bytes, digest_size: int = 12) -> str:
    return hashlib.blake2b(value, digest_size=digest_size).hexdigest()


def safe_filename(path: Path | str | None) -> str:
    if not path:
        return ""
    return Path(path).name


def safe_path_info(path: Path | str | None) -> dict[str, Any]:
    if not path:
        return {}
    value = Path(path)
    info = {"name": value.name, "path_hash": hash_text(str(value.resolve() if value.exists() else value))}
    try:
        if value.exists():
            info["exists"] = True
            info["size"] = value.stat().st_size if value.is_file() else directory_size_bytes(value)
        else:
            info["exists"] = False
    except OSError:
        info["exists"] = None
    return info


def set_world_context(**items: Any) -> None:
    with _lock:
        for key, value in items.items():
            if value is None:
                _world_context.pop(key, None)
            else:
                _world_context[key] = _redact(value)


def world_context() -> dict[str, Any]:
    with _lock:
        return dict(_world_context)


def configure(log_level: str = "INFO") -> None:
    global _latest_log, _session_log, _log_level
    ensure_app_dirs()
    _log_level = log_level.upper()
    _latest_log = LOG_DIR / "latest.log"
    _session_log = LOG_DIR / f"app_{_now_name()}.log"
    _latest_log.write_text("", encoding="utf-8")
    _session_log.write_text("", encoding="utf-8")


def log_startup(extra: dict[str, Any] | None = None) -> None:
    from .leveldb_backend import backend_info

    leveldb_info = backend_info()
    info = {
        "app_version": APP_VERSION,
        "build_type": BUILD_TYPE,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
        "qt_version": qVersion(),
        "numpy_version": _optional_version("numpy"),
        "leveldb_backend": leveldb_info.get("backend_version", ""),
        "backend_name": leveldb_info.get("backend_name", "not_available"),
        "app_workspace": safe_path_info(APP_WORKSPACE),
        "safe_operation_mode": _world_context.get("safe_operation_mode", True),
        "log_level": _log_level,
    }
    if extra:
        info.update(extra)
    log_structured("INFO", "app", "startup", "application_start", info)


def _optional_version(module_name: str) -> str:
    try:
        module = __import__(module_name)
        return str(getattr(module, "__version__", "available"))
    except Exception:
        return "not_available"


def _should_write(level: str) -> bool:
    return _level_order.get(level, 20) >= _level_order.get(_log_level, 20)


def _redact(value: Any) -> Any:
    if isinstance(value, Path):
        return safe_path_info(value)
    if isinstance(value, bytes):
        return {"bytes_len": len(value), "hash": hash_bytes(value)}
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            lower = key_text.lower()
            if lower in SENSITIVE_KEYS_EXACT or lower.endswith(SENSITIVE_KEY_SUFFIXES):
                if "filename" in lower or lower.endswith("name"):
                    redacted[key_text] = safe_filename(str(child))
                elif isinstance(child, (str, Path)):
                    redacted[key_text] = safe_path_info(child)
                elif isinstance(child, bytes):
                    redacted[key_text] = {"bytes_len": len(child), "hash": hash_bytes(child)}
                else:
                    redacted[key_text] = {"redacted": True, "hash": hash_text(child)}
            else:
                redacted[key_text] = _redact(child)
        return redacted
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if len(items) > 50:
            return {"count": len(items), "sample": [_redact(item) for item in items[:20]]}
        return [_redact(item) for item in items]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _base_record(level: str, module: str, stage: str, operation_id: str | None) -> dict[str, Any]:
    context = world_context()
    return {
        "timestamp": _iso_timestamp(),
        "level": level,
        "operation_id": operation_id or context.get("operation_id") or "-",
        "module": module,
        "stage": stage,
        "app_version": APP_VERSION,
        "stable_world_namespace": context.get("stable_world_namespace"),
        "current_db_fingerprint": context.get("current_db_fingerprint"),
        "safe_operation_mode": context.get("safe_operation_mode"),
        "dimension": context.get("dimension"),
    }


def log_structured(
    level: str,
    module: str,
    stage: str,
    message: str,
    extra: dict[str, Any] | None = None,
    operation_id: str | None = None,
) -> None:
    level = level.upper()
    record = _base_record(level, module, stage, operation_id)
    record["message"] = message
    if extra:
        record["extra"] = _redact(extra)
    line = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with _lock:
        if _should_write(level):
            _append_file_line(line)
        _lines.append(f"[{_timestamp()}] [{level}] {record['operation_id']} {module}.{stage}: {message}")
        if len(_lines) > MAX_LINES:
            del _lines[: len(_lines) - MAX_LINES]


def _append_file_line(line: str) -> None:
    for path in (_latest_log, _session_log):
        if not path:
            continue
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
            if path.stat().st_size > MAX_FILE_BYTES:
                _trim_log_file(path)
        except OSError:
            pass


def _trim_log_file(path: Path) -> None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def log(message: str) -> None:
    log_structured("INFO", "legacy", "log", message)


def log_operation_start(operation_name: str, params: dict[str, Any] | None = None, module: str | None = None) -> str:
    operation_id = f"{operation_name}-{uuid.uuid4().hex[:10]}"
    with _lock:
        _last_operation.clear()
        _last_operation.update(
            {
                "operation_id": operation_id,
                "operation_name": operation_name,
                "started_at": _iso_timestamp(),
                "params": _redact(params or {}),
            }
        )
    log_structured("INFO", module or operation_name, "start", "operation_start", params or {}, operation_id)
    return operation_id


def log_operation_stage(
    operation_id: str,
    stage_name: str,
    elapsed: float | None = None,
    extra: dict[str, Any] | None = None,
    module: str | None = None,
) -> None:
    payload = dict(extra or {})
    if elapsed is not None:
        payload["elapsed"] = round(float(elapsed), 6)
    log_structured("INFO", module or "operation", stage_name, "operation_stage", payload, operation_id)


def log_operation_summary(
    operation_id: str,
    success: bool,
    elapsed: float,
    counters: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    errors: list[str] | None = None,
    module: str | None = None,
) -> None:
    payload = {
        "success": success,
        "elapsed": round(float(elapsed), 6),
        "counters": counters or {},
        "warnings": warnings or [],
        "errors": errors or [],
    }
    with _lock:
        _last_operation.update({"finished_at": _iso_timestamp(), "summary": _redact(payload)})
    log_structured("INFO" if success else "ERROR", module or "operation", "summary", "operation_summary", payload, operation_id)


def log_exception(
    operation_id: str | None,
    module: str,
    stage: str,
    exception: BaseException,
    context: dict[str, Any] | None = None,
) -> None:
    payload = {
        "exception_type": type(exception).__name__,
        "exception_message": str(exception),
        "traceback": traceback.format_exc(),
        "context": context or {},
    }
    with _lock:
        _last_error_context.clear()
        _last_error_context.update(_redact({**payload, **_base_record("ERROR", module, stage, operation_id)}))
    log_structured("ERROR", module, stage, "operation_exception", payload, operation_id)
    _write_crash_log(payload, operation_id, module, stage)


def _write_crash_log(payload: dict[str, Any], operation_id: str | None, module: str, stage: str) -> None:
    try:
        path = LOG_DIR / f"crash_{_now_name()}.log"
        record = _base_record("ERROR", module, stage, operation_id)
        record["payload"] = _redact(payload)
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


@contextmanager
def operation(operation_name: str, params: dict[str, Any] | None = None, module: str | None = None) -> Iterator[str]:
    started = perf_counter()
    op_id = log_operation_start(operation_name, params, module)
    try:
        yield op_id
    except Exception as exc:
        log_exception(op_id, module or operation_name, "exception", exc, params or {})
        log_operation_summary(op_id, False, perf_counter() - started, errors=[str(exc)], module=module or operation_name)
        raise
    else:
        log_operation_summary(op_id, True, perf_counter() - started, module=module or operation_name)


def reset_run(title: str = "区块地图加载") -> None:
    global _run_started_at
    with _lock:
        _stats.clear()
        _counters.clear()
        for counter in KNOWN_COUNTERS:
            _counters[counter] = 0
        _run_started_at = perf_counter()
    log(f"=== {title}开始 ===")


def record_stage(stage: str, elapsed: float) -> None:
    with _lock:
        stats = _stats.setdefault(stage, StageStats())
        stats.add(elapsed)


def increment_counter(name: str, amount: int = 1) -> None:
    with _lock:
        current = _counters.get(name, 0)
        _counters[name] = (current if isinstance(current, int) else 0) + amount


def set_counter(name: str, value: Any) -> None:
    with _lock:
        _counters[name] = _redact(value)


def add_reason(reason: str, amount: int = 1) -> None:
    increment_counter(f"dirty_reason.{reason}", amount)


def counter_snapshot() -> dict[str, Any]:
    with _lock:
        return dict(_counters)


def log_stage(stage: str, elapsed: float, detail: str = "") -> None:
    record_stage(stage, elapsed)
    suffix = f" | {detail}" if detail else ""
    log(f"{stage}: {elapsed:.4f}s{suffix}")


def log_settings(items: dict[str, object]) -> None:
    if not items:
        return
    log_structured("INFO", "settings", "parameters", "settings", dict(items))


def summary_lines() -> list[str]:
    with _lock:
        elapsed_total = perf_counter() - _run_started_at if _run_started_at else 0.0
        lines = ["=== 区块加载耗时统计 ==="]
        if elapsed_total:
            lines.append(f"总耗时: {elapsed_total:.4f}s")
        for stage, stats in _stats.items():
            minimum = stats.minimum if stats.minimum is not None else 0.0
            lines.append(
                f"{stage}: count={stats.count}, total={stats.total:.4f}s, "
                f"avg={stats.average:.6f}s, min={minimum:.6f}s, max={stats.maximum:.6f}s"
            )
        if _counters:
            lines.append("=== 缓存命中/缺失统计 ===")
            for name, value in _counters.items():
                lines.append(f"{name}: {value}")
        return lines


def log_summary() -> None:
    for line in summary_lines():
        log(line)


def text() -> str:
    with _lock:
        return "\n".join(_lines)


def clear() -> None:
    with _lock:
        _lines.clear()
        _stats.clear()
        _counters.clear()


def latest_log_path() -> Path:
    return _latest_log or (LOG_DIR / "latest.log")


def export_diagnostic_package(
    destination: Path | None = None,
    detailed_diagnostics: bool = False,
    include_ui_state: dict[str, Any] | None = None,
) -> Path:
    started = perf_counter()
    operation_id = log_operation_start(
        "export_diagnostic_package",
        {"detailed_diagnostics": detailed_diagnostics, "destination": destination},
        "diagnostics",
    )
    try:
        ensure_app_dirs()
        destination = destination or (DIAGNOSTIC_DIR / f"diagnostic_{_now_name()}.zip")
        destination.parent.mkdir(parents=True, exist_ok=True)
        manifest = {
            "created_at": _iso_timestamp(),
            "app_version": APP_VERSION,
            "build_type": BUILD_TYPE,
            "detailed_diagnostics": detailed_diagnostics,
            "privacy": {
                "contains_world_db": False,
                "contains_raw_leveldb_values": False,
                "contains_full_nbt": False,
                "contains_full_paths": False,
                "contains_map_images": False,
            },
        }
        files: dict[str, str] = {
            "app_info.json": json.dumps(_app_info(), ensure_ascii=False, indent=2),
            "last_operation.json": json.dumps(_redact(_last_operation), ensure_ascii=False, indent=2),
            "world_summary.json": json.dumps(_world_summary(), ensure_ascii=False, indent=2),
            "cache_summary.json": json.dumps(_cache_summary(), ensure_ascii=False, indent=2),
            "snapshot_summary.json": json.dumps(_snapshot_summary(), ensure_ascii=False, indent=2),
            "error_context.json": json.dumps(_redact(_last_error_context), ensure_ascii=False, indent=2),
            "ui_state.json": json.dumps(_redact(include_ui_state or {}), ensure_ascii=False, indent=2),
            "manifest.json": json.dumps(manifest, ensure_ascii=False, indent=2),
        }
        if detailed_diagnostics:
            files["key_classification_summary.json"] = json.dumps(_key_classification_summary(), ensure_ascii=False, indent=2)
            files["failed_record_hashes.json"] = json.dumps(_failed_record_hashes(), ensure_ascii=False, indent=2)
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)
            for source, name in _log_files_for_package():
                if source.exists():
                    archive.write(source, name)
            health_report = DIAGNOSTIC_DIR / "world_health_report.json"
            if health_report.exists():
                archive.write(health_report, "world_health_report.json")
        log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            counters={"files": len(files), "zip_size": destination.stat().st_size if destination.exists() else 0},
            module="diagnostics",
        )
        return destination
    except Exception as exc:
        log_exception(operation_id, "diagnostics", "export_package", exc, {"destination": destination})
        log_operation_summary(operation_id, False, perf_counter() - started, errors=[str(exc)], module="diagnostics")
        raise


def _log_files_for_package() -> list[tuple[Path, str]]:
    result = [(latest_log_path(), "latest.log")]
    crash_logs = sorted(LOG_DIR.glob("crash_*.log"), key=lambda item: item.stat().st_mtime if item.exists() else 0)
    if crash_logs:
        result.append((crash_logs[-1], "crash.log"))
    return result


def _app_info() -> dict[str, Any]:
    from .leveldb_backend import backend_info

    leveldb_info = backend_info()
    return {
        "app_version": APP_VERSION,
        "build_type": BUILD_TYPE,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "python_version": sys.version.split()[0],
        "qt_version": qVersion(),
        "numpy_version": _optional_version("numpy"),
        "leveldb_backend": leveldb_info.get("backend_version", ""),
        "backend_name": leveldb_info.get("backend_name", "not_available"),
        "workspace": safe_path_info(APP_WORKSPACE),
        "log_level": _log_level,
    }


def _world_summary() -> dict[str, Any]:
    context = world_context()
    summary = dict(context)
    if SESSION_WORLD.exists():
        summary["session_world"] = safe_path_info(SESSION_WORLD)
        summary["level_dat"] = safe_path_info(SESSION_WORLD / "level.dat")
        db_path = SESSION_WORLD / "db"
        summary["db"] = {"exists": db_path.exists(), "path_hash": hash_text(db_path)}
        summary["db_lock_exists"] = (db_path / "LOCK").exists()
    return summary


def _cache_summary() -> dict[str, Any]:
    return {
        "map_cache_bytes": directory_size_bytes(MAP_CACHE),
        "biome_cache_bytes": directory_size_bytes(BIOME_CACHE),
        "chunk_library_bytes": directory_size_bytes(CHUNK_LIBRARY),
        "map_cache": safe_path_info(MAP_CACHE),
        "biome_cache": safe_path_info(BIOME_CACHE),
        "chunk_library": safe_path_info(CHUNK_LIBRARY),
    }


def _snapshot_summary() -> dict[str, Any]:
    shards = list(SNAPSHOT_DIR.glob("*.pkl")) if SNAPSHOT_DIR.exists() else []
    metadata = SNAPSHOT_DIR / "metadata.json"
    return {
        "snapshot_dir": safe_path_info(SNAPSHOT_DIR),
        "metadata_exists": metadata.exists(),
        "shards": len(shards),
        "bytes": sum(path.stat().st_size for path in shards if path.exists()),
    }


def _key_classification_summary() -> dict[str, Any]:
    return {"note": "Detailed key classification is generated by world tools when available."}


def _failed_record_hashes() -> dict[str, Any]:
    return {"last_error_context": _redact(_last_error_context)}


def cleanup_logs(max_mb: int = 64, keep_count: int = 30) -> dict[str, Any]:
    ensure_app_dirs()
    max_bytes = max(1, int(max_mb)) * 1024 * 1024
    keep_count = max(1, int(keep_count))
    protected = {latest_log_path()}
    if _session_log is not None:
        protected.add(_session_log)
    deleted = 0
    deleted_bytes = 0
    try:
        logs = [
            path
            for pattern in ("app_*.log", "crash_*.log")
            for path in LOG_DIR.glob(pattern)
            if path not in protected and path.exists()
        ]
        logs.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        to_delete = logs[keep_count:]
        keepers = logs[:keep_count]
        total_bytes = sum(path.stat().st_size for path in keepers if path.exists())
        total_bytes += sum(path.stat().st_size for path in protected if path.exists())
        if total_bytes > max_bytes:
            for path in sorted(keepers, key=lambda item: item.stat().st_mtime):
                if total_bytes <= max_bytes:
                    break
                if path in protected or not path.exists():
                    continue
                size = path.stat().st_size
                to_delete.append(path)
                total_bytes -= size
        seen: set[Path] = set()
        for path in to_delete:
            if path in seen or path in protected or not path.exists():
                continue
            seen.add(path)
            try:
                size = path.stat().st_size
                path.unlink()
                deleted += 1
                deleted_bytes += size
            except OSError:
                pass
        return {
            "deleted": deleted,
            "deleted_bytes": deleted_bytes,
            "remaining_bytes": directory_size_bytes(LOG_DIR),
            "max_mb": max_mb,
            "keep_count": keep_count,
        }
    except OSError as exc:
        return {"deleted": deleted, "deleted_bytes": deleted_bytes, "error": str(exc)}


def remove_old_logs(keep: int = 20) -> None:
    try:
        cleanup_logs(max_mb=64, keep_count=keep)
    except OSError:
        pass


def copy_latest_log_to(path: Path) -> None:
    source = latest_log_path()
    if source.exists():
        shutil.copy2(source, path)
