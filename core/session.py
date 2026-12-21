from __future__ import annotations

import json
import shutil
import tempfile
import time
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from threading import RLock

from . import diagnostics, mcp_journal
from .world_changes import changed, exclusive_world
from .world_save_paths import copy_new_world, require_world_directory
from .constants import CURRENT_SESSION, DEFAULT_DIMENSION, SESSION_FILE, SESSION_WORLD, ensure_app_dirs, normalize_dimension
from .plugin_baseline_files import MAX_BASELINE_BYTES, _directory_size, _file_manifest, probe_existing_db_lock


# Every window and worker shares the same physical SESSION_WORLD directory.
_session_lock = RLock()


def _preserve_previous(method):
    """Roll back failed switches without discarding the open session."""
    @wraps(method)
    def open_session(self, original_path):
        src, active = original_path.resolve(), CURRENT_SESSION.resolve()
        if src.is_relative_to(active) or active.is_relative_to(src):
            raise ValueError("不能打开临时工作目录或其上级目录。")
        if not CURRENT_SESSION.exists():
            return method(self, original_path)
        previous = CURRENT_SESSION.with_name(f".previous-session-{time.time_ns()}")
        CURRENT_SESSION.rename(previous)
        old_info = self.info
        try:
            result = method(self, original_path)
        except Exception:
            self.info = old_info
            if CURRENT_SESSION.exists():
                shutil.rmtree(CURRENT_SESSION)
            previous.rename(CURRENT_SESSION)
            raise
        shutil.rmtree(previous, ignore_errors=True)
        return result
    return open_session


def _session_operation(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self.lock, exclusive_world(SESSION_WORLD):
            mcp_journal.require_clean(SESSION_WORLD)
            return method(self, *args, **kwargs)
    return guarded


@dataclass
class SessionInfo:
    original_path: Path
    world_path: Path
    dimension: str
    opened_at: float
    safe_operation_mode: bool = True
    original_manifest: list[dict] | None = None


class WorldSession:
    def __init__(self) -> None:
        ensure_app_dirs()
        self.info: SessionInfo | None = None
        self.lock = _session_lock

    @property
    def is_open(self) -> bool:
        return self.info is not None

    def close(self) -> None:
        return

    @_session_operation
    def clear_temporary_session(self, include_caches: bool = True) -> None:
        self.close()
        if SESSION_FILE.exists():
            SESSION_FILE.unlink(missing_ok=True)
        if CURRENT_SESSION.exists():
            shutil.rmtree(CURRENT_SESSION, ignore_errors=True)
        ensure_app_dirs()

    def has_recoverable_session(self) -> bool:
        if not SESSION_FILE.exists() or not SESSION_WORLD.exists():
            return False
        try:
            data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        except Exception:
            return False
        return bool(data.get("original_path") and data.get("safe_operation_mode", True))

    def recover(self):
        with self.lock, exclusive_world(SESSION_WORLD):
            return self._recover_locked()

    def _recover_locked(self):
        self.close()
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        original = Path(data["original_path"])
        dimension = normalize_dimension(data.get("dimension", DEFAULT_DIMENSION))
        info = SessionInfo(original, SESSION_WORLD, dimension, data.get("opened_at", time.time()), True)
        if mcp_journal.pending(SESSION_WORLD).exists():
            from .plugin_api import PluginHostAPI
            if not data.get("safe_operation_mode", True) or original.resolve() == SESSION_WORLD.resolve():
                raise RuntimeError("无法确认 MCP 临时存档身份。")
            mcp_journal.recover(SESSION_WORLD, PluginHostAPI._session_id(info))
        self.info = info
        self.info.original_manifest = data.get("original_manifest")
        return None, dimension

    def ensure_level_open(self):
        if not self.info:
            raise RuntimeError("No world is open.")
        return self.info.world_path

    def close_for_raw_access(self) -> None:
        return

    @_session_operation
    @_preserve_previous
    def open_world_copy(self, original_path: Path):
        started = time.perf_counter()
        operation_id = diagnostics.log_operation_start(
            "open_world",
            {"original_world_path_hash": diagnostics.hash_text(original_path), "safe_operation_mode": True},
            "session",
        )
        self.close()
        try:
            locked, lock_error = self._database_lock_status(original_path)
            if locked:
                raise RuntimeError(
                    "该存档的 LevelDB 正被 Minecraft 或其他程序占用。请先关闭游戏和其他编辑器，再重新打开存档。"
                )
            changed(SESSION_WORLD)
            if CURRENT_SESSION.exists():
                shutil.rmtree(CURRENT_SESSION)
            CURRENT_SESSION.mkdir(parents=True, exist_ok=True)
            tracked = _directory_size(original_path) <= MAX_BASELINE_BYTES
            before = _file_manifest(original_path) if tracked else None
            shutil.copytree(original_path, SESSION_WORLD, ignore=self._copy_ignore)
            if tracked and (before != _file_manifest(SESSION_WORLD) or before != _file_manifest(original_path)):
                raise RuntimeError("复制期间原存档已变化，请重新打开。")
            self.info = SessionInfo(original_path.resolve(), SESSION_WORLD, normalize_dimension(DEFAULT_DIMENSION), time.time(), True, before)
            diagnostics.set_world_context(
                safe_operation_mode=True,
                dimension=self.info.dimension,
                original_world_path_hash=diagnostics.hash_text(str(original_path.resolve())),
                temp_world_path_hash=diagnostics.hash_text(str(SESSION_WORLD.resolve())),
            )
            self._log_open_world_precheck(operation_id, original_path, SESSION_WORLD)
            self._write_session()
            diagnostics.log_operation_summary(operation_id, True, time.perf_counter() - started, {"snapshot_reused": False}, module="session")
            return None, self.info.dimension
        except Exception as exc:
            diagnostics.log_exception(operation_id, "session", "open_world_copy", exc, {"original_path": original_path})
            diagnostics.log_operation_summary(operation_id, False, time.perf_counter() - started, errors=[str(exc)], module="session")
            raise

    @_session_operation
    @_preserve_previous
    def open_world_direct(self, original_path: Path):
        started = time.perf_counter()
        operation_id = diagnostics.log_operation_start(
            "open_world",
            {"original_world_path_hash": diagnostics.hash_text(original_path), "safe_operation_mode": False},
            "session",
        )
        self.close()
        try:
            locked, lock_error = self._database_lock_status(original_path)
            if locked:
                raise RuntimeError(
                    "该存档的 LevelDB 正被 Minecraft 或其他程序占用。请先关闭游戏和其他编辑器，再重新打开存档。"
                )
            changed(SESSION_WORLD)
            if CURRENT_SESSION.exists():
                shutil.rmtree(CURRENT_SESSION)
            CURRENT_SESSION.mkdir(parents=True, exist_ok=True)
            self.info = SessionInfo(original_path.resolve(), original_path.resolve(), normalize_dimension(DEFAULT_DIMENSION), time.time(), False)
            diagnostics.set_world_context(
                safe_operation_mode=False,
                dimension=self.info.dimension,
                original_world_path_hash=diagnostics.hash_text(str(original_path.resolve())),
            )
            self._log_open_world_precheck(operation_id, original_path, original_path)
            self._write_session()
            diagnostics.log_operation_summary(operation_id, True, time.perf_counter() - started, {"snapshot_reused": False}, module="session")
            return None, self.info.dimension
        except Exception as exc:
            diagnostics.log_exception(operation_id, "session", "open_world_direct", exc, {"original_path": original_path})
            diagnostics.log_operation_summary(operation_id, False, time.perf_counter() - started, errors=[str(exc)], module="session")
            raise

    def _write_session(self) -> None:
        if not self.info:
            return
        SESSION_FILE.write_text(
            json.dumps(
                {
                    "original_path": str(self.info.original_path),
                    "world_path": str(self.info.world_path),
                    "dimension": normalize_dimension(self.info.dimension),
                    "opened_at": self.info.opened_at,
                    "original_manifest": self.info.original_manifest,
                    "safe_operation_mode": self.info.safe_operation_mode,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def save_to_original(self) -> None:
        with self.lock:
            mcp_journal.require_clean(SESSION_WORLD)
            if self.info and self.info.safe_operation_mode:
                with exclusive_world(self.info.world_path):
                    self._save_locked()
            else:
                self._save_locked()

    def _save_locked(self) -> None:
        if not self.info:
            raise RuntimeError("No world is open.")
        started = time.perf_counter()
        operation_id = diagnostics.log_operation_start(
            "save_back_to_original",
            {
                "original_world_path_hash": diagnostics.hash_text(str(self.info.original_path)),
                "temp_world_path_hash": diagnostics.hash_text(str(self.info.world_path)),
                "backup_enabled": False,
                "temporary_rollback_directory": True,
                "safe_operation_mode": self.info.safe_operation_mode,
            },
            "session",
        )
        if not self.info.safe_operation_mode:
            locked, lock_error = self._database_lock_status(self.info.original_path)
            if locked:
                diagnostics.log_operation_summary(
                    operation_id,
                    False,
                    time.perf_counter() - started,
                    {
                        "precheck_original_access": True,
                        "minecraft_lock_detected": True,
                        "backup_enabled": False,
                        "copy_temp_to_original_success": False,
                        "verify_leveldb_open_success": False,
                        "verify_leveldat_read_success": (self.info.original_path / "level.dat").exists(),
                        "rollback_attempted": False,
                        "rollback_success": False,
                    },
                    errors=["Minecraft or another editor is using this world."],
                    module="session",
                )
                raise RuntimeError("该存档正在被 Minecraft 或其他程序占用，已取消保存。请关闭游戏后再保存。")
            self._write_session()
            diagnostics.log_operation_summary(
                operation_id,
                True,
                time.perf_counter() - started,
                {
                    "precheck_original_access": True,
                    "minecraft_lock_detected": False,
                    "backup_enabled": False,
                    "copy_temp_to_original_success": True,
                    "verify_leveldb_open_success": True,
                    "verify_leveldat_read_success": (self.info.original_path / "level.dat").exists(),
                    "rollback_attempted": False,
                    "rollback_success": False,
                },
                module="session",
            )
            return
        original = self.info.original_path
        counters = {
            "precheck_original_access": original.exists(),
            "minecraft_lock_detected": False,
            "backup_enabled": False,
            "backup_create_success": False,
            "backup_size_mb": 0,
            "temporary_rollback_directory": True,
            "copy_temp_to_original_success": False,
            "verify_leveldb_open_success": False,
            "verify_leveldat_read_success": False,
            "rollback_attempted": False,
            "rollback_success": False,
        }
        try:
            require_world_directory(original)
            require_world_directory(self.info.world_path)
            locked, lock_error = self._database_lock_status(original)
            counters["minecraft_lock_detected"] = locked
            if locked:
                raise RuntimeError("原存档正在被 Minecraft 或其他程序占用，已取消保存。请关闭游戏后再保存。")
            with tempfile.TemporaryDirectory(dir=original.parent, prefix=".bw-save-") as staging:
                replacement = Path(staging) / "world"
                shutil.copytree(self.info.world_path, replacement, ignore=self._copy_ignore)
                previous = self.info.original_manifest
                updated = None
                if previous is not None or _directory_size(replacement) <= MAX_BASELINE_BYTES:
                    updated = _file_manifest(replacement)
                    if previous is not None and _file_manifest(original) != previous:
                        raise RuntimeError("原存档已被其他程序修改，保存已取消。请另存当前工作副本。")
                require_world_directory(original)
                self._replace_directory(replacement, original)
            self.info.original_manifest = updated
            counters["copy_temp_to_original_success"] = True
            counters["verify_leveldb_open_success"] = (original / "db").exists()
            counters["verify_leveldat_read_success"] = (original / "level.dat").exists()
            self._write_session()
            diagnostics.log_operation_summary(operation_id, True, time.perf_counter() - started, counters, module="session")
        except Exception as exc:
            diagnostics.log_exception(operation_id, "session", "save_back_to_original", exc, {**counters, "failed_stage": "copy_or_replace"})
            diagnostics.log_operation_summary(
                operation_id,
                False,
                time.perf_counter() - started,
                counters,
                errors=[str(exc)],
                module="session",
            )
            raise

    @_session_operation
    def save_as(self, destination: Path) -> Path:
        if not self.info:
            raise RuntimeError("No world is open.")
        info = self.info
        with exclusive_world(info.world_path):
            if not info.safe_operation_mode and self._database_lock_status(info.world_path)[0]:
                raise RuntimeError("存档正在使用中，请关闭游戏后重试。")
            saved = copy_new_world(info.world_path, info.original_path, destination, CURRENT_SESSION, self._copy_ignore)
        if info.safe_operation_mode:
            baseline = _file_manifest(saved) if _directory_size(saved) <= MAX_BASELINE_BYTES else None
            self.info = SessionInfo(saved, info.world_path, info.dimension, time.time(), True, baseline)
            try:
                self._write_session()
            except Exception:
                self.info = info
                raise
        return saved

    def _replace_directory(self, replacement: Path, destination: Path) -> None:
        backup = destination.parent / f".{destination.name}.chunk_workbench_old_{time.time_ns()}"
        moved_original = False
        try:
            if destination.exists():
                destination.rename(backup)
                moved_original = True
            replacement.rename(destination)
            if moved_original and backup.exists():
                shutil.rmtree(backup, ignore_errors=True)
        except Exception:
            if not destination.exists() and moved_original and backup.exists():
                try:
                    backup.rename(destination)
                except Exception:
                    pass
            raise
        finally:
            if replacement.exists():
                shutil.rmtree(replacement, ignore_errors=True)

    @staticmethod
    def _copy_ignore(directory: str, names: list[str]) -> set[str]:
        path = Path(directory)
        if path.name == "db" and "LOCK" in names:
            return {"LOCK"}
        return set()

    @staticmethod
    def _database_lock_status(world_path: Path) -> tuple[bool, str]:
        db_path = world_path / "db"
        if not db_path.exists():
            return False, ""
        return probe_existing_db_lock(db_path)

    def _log_open_world_precheck(self, operation_id: str, original_path: Path, active_world_path: Path) -> None:
        level_dat = active_world_path / "level.dat"
        db_path = active_world_path / "db"
        diagnostics.log_operation_stage(
            operation_id,
            "open_world_precheck",
            0.0,
            {
                "original_world_path_hash": diagnostics.hash_text(str(original_path.resolve())),
                "world_name": original_path.name,
                "dimension": normalize_dimension(DEFAULT_DIMENSION),
                "temp_world_path_hash": diagnostics.hash_text(str(active_world_path.resolve())) if active_world_path != original_path else "",
                "level_dat_exists": level_dat.exists(),
                "level_dat_size": level_dat.stat().st_size if level_dat.exists() else 0,
                "db_exists": db_path.exists(),
                "db_readable": db_path.exists(),
                "db_writable": db_path.exists(),
                "db_LOCK_exists": (db_path / "LOCK").exists(),
                "stable_world_namespace": None,
                "current_db_fingerprint": None,
                "last_db_fingerprint": None,
                "db_fingerprint_changed": None,
                "snapshot_version": None,
            },
            "session",
        )
