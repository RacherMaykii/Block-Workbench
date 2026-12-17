"""Verified plugin patch writeback through the active safe world session."""

from __future__ import annotations

import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from core.plugin_entity_override import parse_override
from core.plugin_baseline_files import _copy_ignore, _file_manifest, _is_link_like as _link_like
from core.plugin_contract import PluginHostAPIError
from core.plugin_export_capabilities import apply_supported_patch
from core.plugin_world_export import PluginWorldExportError, non_database_manifest
from core.plugin_writeback_log import WritebackLog
from core.plugin_working_equivalence import check_working_equivalence
from core.world_changes import changed, exclusive_world


class PluginWritebackError(PluginWorldExportError):
    """A writeback failure with rollback evidence retained in its message."""


def write_patch_to_original(
    api: Any,
    baseline_id: str,
    region: dict[str, Any],
    changes: list[dict[str, Any]],
    protection: dict[str, Any] | None,
    state_reader: Callable[[Any], dict[str, Any]],
    state_key: Callable[[dict[str, Any]], str],
) -> dict[str, Any]:
    trace = WritebackLog(api, baseline_id)
    try:
        trace.context(api._require_safe_session())
        result = _write_patch_to_original(api, baseline_id, region, changes, protection, state_reader, state_key, trace)
        trace.finish('success' if result.get('ok') else 'rejected', code=result.get('code'),
                     backup_path=result.get('backup_path'), eligibility=result.get('eligibility'))
        if trace.saved:
            result['diagnostic_path'] = str(trace.path)
        return result
    except Exception as exc:
        trace.finish('failed', code=getattr(exc, 'code', type(exc).__name__), error=str(exc))
        if trace.saved:
            raise PluginWritebackError(getattr(exc, 'code', 'WRITEBACK_FAILED'), f'{exc}\n诊断日志：{trace.path}') from exc
        raise


def _write_patch_to_original(api, baseline_id, region, changes, protection, state_reader, state_key, trace):
    """Write a verified patch only when both session copies still equal its baseline."""
    eligibility = api.validate_export_patch(baseline_id, region, changes, protection)
    if not eligibility.get("eligible"):
        return {
            "ok": False,
            "supported": True,
            "code": eligibility.get("code", "PATCH_INELIGIBLE"),
            "baseline_id": baseline_id,
            "eligibility": eligibility,
        }
    baseline = api._load_baseline(baseline_id, require_integrity=True)
    session = api._require_safe_session()
    info = session.info
    if baseline.metadata["source"]["session_id"] != api._session_id(info):
        _fail("BASELINE_SESSION_MISMATCH", "冻结基线不属于当前安全世界会话，已拒绝写回原存档。")

    stage_root = _safe_directory(api.data_root, "writeback_staging")
    stage = _safe_new_child(stage_root, f".writeback-{uuid.uuid4().hex}")
    expected = baseline.metadata["source"]["files"]
    stage_root.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copytree(baseline.world_path, stage, ignore=_copy_ignore)
        if _manifest(stage) != baseline.metadata["files"]:
            _fail("WRITEBACK_STAGE_MISMATCH", "写回暂存副本与冻结基线不一致。")
        non_db_before = non_database_manifest(stage)
        normalized = eligibility["validation"]["region"]
        box = tuple(normalized["min"]), tuple(normalized["max"])
        readback = apply_supported_patch(stage, baseline.dimension, changes, state_reader, state_key, box, parse_override(protection))
        if non_database_manifest(stage) != non_db_before:
            _fail("WRITEBACK_STAGE_MISMATCH", "补丁修改了数据库以外的世界文件。")
        patched = _manifest(stage)
        api._load_baseline(baseline_id, require_integrity=True)
        return _commit(api, session, baseline, stage, expected, patched, eligibility, readback, trace)
    finally:
        _remove_temporary(stage, stage_root)


def _commit(
    api: Any,
    session: Any,
    baseline: Any,
    stage: Path,
    expected: list[dict[str, Any]],
    patched: list[dict[str, Any]],
    eligibility: dict[str, Any],
    readback: dict[str, Any],
    trace: WritebackLog,
) -> dict[str, Any]:
    info = session.info
    original = Path(info.original_path).resolve()
    working = Path(info.world_path).resolve()
    marker = api._session_marker(info)
    backup: Path | None = None
    installed = False
    with session.lock, exclusive_world(working):
        api._ensure_same_safe_session(session, marker)
        if api._require_safe_session() is not session or api._session_id(session.info) != baseline.metadata["source"]["session_id"]:
            _fail("BASELINE_SESSION_MISMATCH", "写回准备期间存档会话已变化，请重新加载场地。")
        if working == original:
            _fail("UNSAFE_SESSION", "写回仅支持安全操作模式的工作副本。")
        reference = getattr(info, "original_manifest", None)
        original_expected = reference if reference is not None else expected
        _require_unlocked(session, original)
        if not _working_matches(api, baseline, working, expected, trace, 'working_before_backup'):
            _fail("WORKING_COPY_CHANGED", "当前工作副本已在冻结基线后变化，请重新加载场地。")
        if not trace.compare('original_before_backup', original, original_expected, _manifest(original)):
            _fail("ORIGINAL_CHANGED", "原存档已在冻结基线后变化，已拒绝覆盖近期编辑。")
        backup = _create_backup(original, original_expected)
        try:
            _require_unlocked(session, original)
            if not _working_matches(api, baseline, working, expected, trace, 'working_before_install'):
                _fail("WORKING_COPY_CHANGED", "准备提交时工作副本发生变化，已取消写回。")
            if not trace.compare('original_before_install', original, original_expected, _manifest(original)):
                _fail("ORIGINAL_CHANGED", "准备提交时原存档发生变化，已取消写回。")
            _install_world(session, stage, working, patched)
            installed = True
            _require_unlocked(session, original)
            if not trace.compare('original_before_save', original, original_expected, _manifest(original)):
                _fail("ORIGINAL_CHANGED", "最终提交前原存档发生变化，已取消写回。")
            session.save_to_original()
            original_ok = trace.compare('original_after_save', original, patched, _manifest(original))
            working_ok = trace.compare('working_after_save', working, patched, _manifest(working))
            if not original_ok or not working_ok:
                _fail("WRITEBACK_VERIFY_FAILED", "写回后原存档或工作副本与已验证补丁不一致。")
        except Exception as exc:
            report = _rollback_after_failure(session, baseline.world_path, original, working, backup, expected, original_expected, patched, installed)
            if getattr(info, "original_manifest", None) != reference and _try_manifest(original) == original_expected:
                info.original_manifest = reference
                try:
                    session._write_session()
                except Exception:
                    report += "；恢复会话信息失败，请重新打开世界"
            if isinstance(exc, PluginWritebackError):
                message = str(exc)
                code = exc.code
            else:
                message = f"写回原存档失败：{exc}"
                code = "WRITEBACK_FAILED"
            _fail(code, f"{message} 回滚状态：{report}。备份：{backup}")
        changed(working)
    notification = getattr(api, "on_world_saved", None)
    if notification:
        try:
            chunks = {tuple(item["chunk"]) for item in eligibility["affected_subchunks"]}
            notification(api._session_id(info), baseline.dimension, chunks)
        except Exception as exc:
            trace.data["cache_notification_error"] = str(exc)
    return {
        "ok": True,
        "supported": True,
        "code": "WRITTEN_TO_ORIGINAL",
        "baseline_id": baseline.baseline_id,
        "original_path": str(original),
        "backup_path": str(backup),
        "backup_retained": True,
        "baseline_consumed": True,
        "eligibility": eligibility,
        "readback": readback,
    }


def _working_matches(api, baseline, working, expected, trace, label):
    if trace.compare(label, working, expected, _manifest(working)):
        return True
    result = check_working_equivalence(working, baseline.world_path, expected,
                                       baseline.metadata['files'],
                                       _safe_directory(api.data_root, 'writeback_staging'), _manifest)
    trace.data.setdefault('working_equivalence', []).append({'stage': label, **result.to_dict()})
    trace.save()
    return result.matches


def _create_backup(original: Path, expected: list[dict[str, Any]]) -> Path:
    root = _safe_directory(original.parent, ".chunk_workbench_backups")
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
    backup = _safe_new_child(root, f"{original.name}-{stamp}-{uuid.uuid4().hex[:8]}")
    try:
        shutil.copytree(original, backup, ignore=_copy_ignore)
        if _manifest(backup) != expected:
            _fail("BACKUP_VERIFY_FAILED", f"原存档备份校验失败；失败备份保留在 {backup}。")
    except PluginWritebackError:
        raise
    except Exception as exc:
        _fail("BACKUP_FAILED", f"原存档备份失败；已有内容保留在 {backup}：{exc}")
    return backup


def _install_world(session: Any, source: Path, destination: Path, expected: list[dict[str, Any]]) -> None:
    replacement = _safe_new_child(destination.parent, f".{destination.name}.plugin_writeback_{uuid.uuid4().hex}")
    try:
        shutil.copytree(source, replacement, ignore=_copy_ignore)
        if _manifest(replacement) != expected:
            _fail("WORKING_INSTALL_FAILED", "已验证补丁复制到工作副本时发生变化。")
        session._replace_directory(replacement, destination)
        if _manifest(destination) != expected:
            _fail("WORKING_INSTALL_FAILED", "工作副本安装后校验失败。")
    finally:
        _remove_temporary(replacement, destination.parent)


def _rollback_after_failure(
    session: Any,
    baseline_world: Path,
    original: Path,
    working: Path,
    backup: Path,
    expected: list[dict[str, Any]],
    original_expected: list[dict[str, Any]],
    patched: list[dict[str, Any]],
    installed: bool,
) -> str:
    outcomes: list[str] = []
    current_working = _try_manifest(working)
    if installed and current_working == patched:
        try:
            _install_world(session, baseline_world, working, expected)
            outcomes.append("工作副本已恢复")
        except Exception:
            outcomes.append("工作副本恢复失败")
    elif installed and current_working != expected:
        outcomes.append("工作副本有并发变化，未覆盖")

    try:
        locked, _detail = session._database_lock_status(original)
    except Exception:
        locked = True
    current_original = None if locked else _try_manifest(original)
    if current_original == patched:
        try:
            restore = _safe_new_child(original.parent, f".{original.name}.plugin_restore_{uuid.uuid4().hex}")
            try:
                shutil.copytree(backup, restore, ignore=_copy_ignore)
                session._replace_directory(restore, original)
                outcomes.append("原存档已从备份恢复" if _manifest(original) == original_expected else "原存档恢复校验失败")
            finally:
                _remove_temporary(restore, original.parent)
        except Exception:
            outcomes.append("原存档恢复失败")
    elif current_original == original_expected:
        outcomes.append("原存档未被本次提交改变")
    else:
        outcomes.append("原存档被占用或有并发变化，未覆盖")
    return "；".join(outcomes)


def _require_unlocked(session: Any, original: Path) -> None:
    try:
        locked, _detail = session._database_lock_status(original)
    except Exception as exc:
        _fail("ORIGINAL_LOCK_CHECK_FAILED", f"无法确认原存档是否关闭：{exc}")
    if locked:
        _fail("ORIGINAL_BUSY", "原存档正被 Minecraft 或其他程序占用，请关闭后重试。")


def _try_manifest(path: Path) -> list[dict[str, Any]] | None:
    try:
        return _manifest(path)
    except Exception:
        return None


def _manifest(path: Path) -> list[dict[str, Any]]:
    if _link_like(path):
        _fail("UNSAFE_WORLD_LAYOUT", "世界目录不能是符号链接或目录联接。")
    try:
        return _file_manifest(path)
    except PluginHostAPIError as exc:
        raise PluginWritebackError(exc.code, str(exc)) from exc


def _safe_directory(parent: Path, name: str) -> Path:
    parent = parent.resolve()
    if _link_like(parent) or not parent.is_dir():
        _fail("UNSAFE_WRITEBACK_PATH", "写回暂存或备份父目录无效。")
    raw = parent / name
    if _link_like(raw):
        _fail("UNSAFE_WRITEBACK_PATH", "写回暂存或备份目录不能是符号链接或目录联接。")
    raw.mkdir(parents=False, exist_ok=True)
    if _link_like(raw) or raw.resolve() != parent / name:
        _fail("UNSAFE_WRITEBACK_PATH", "写回暂存或备份目录解析到允许范围之外。")
    return raw


def _safe_new_child(parent: Path, name: str) -> Path:
    parent = parent.resolve()
    if _link_like(parent) or not parent.is_dir():
        _fail("UNSAFE_WRITEBACK_PATH", "写回目标父目录无效。")
    raw = parent / name
    if raw.exists() or _link_like(raw) or raw.resolve(strict=False).parent != parent:
        _fail("UNSAFE_WRITEBACK_PATH", "写回临时目标已存在、含链接或越出允许目录。")
    return raw


def _remove_temporary(path: Path, allowed_parent: Path) -> None:
    """Remove only the exact non-link child that this operation allocated."""
    try:
        parent = allowed_parent.resolve()
        if _link_like(path) or path.resolve(strict=False).parent != parent:
            return
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        return


def _fail(code: str, message: str) -> None:
    raise PluginWritebackError(code, message)
