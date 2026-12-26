"""Crash recovery and committed request receipts, outside the exported world."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from core.mcp_contract import Denied
from core.plugin_baseline_files import (
    _file_manifest, _is_link_like, _manifest_fingerprint, _reject_symlinks, probe_existing_db_lock,
)
from core.world_changes import changed


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def _atomic(path, value):
    handle = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False)
    tmp = Path(handle.name)
    try:
        with handle:
            json.dump(value, handle, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def pending(world):
    return world.parent / ".mcp-pending.json"


def draft_path(world):
    return world.parent / ".mcp-draft.json"


def require_clean(world):
    if pending(world).exists() or pending(world).is_symlink():
        raise Denied("MCP 提交尚未完成。请保留临时目录并重启恢复，勿保存或切换世界。")


def _receipt_path(world, session_id, request_id):
    return world.parent / (".mcp-receipt-" + digest([session_id, request_id]) + ".json")


def lookup(world, session_id, request_id, grant, payload=None):
    require_clean(world)
    path = _receipt_path(world, session_id, request_id)
    if _is_link_like(path):
        raise Denied("无效的 MCP 回执路径。")
    if not path.exists():
        return None
    row = json.loads(path.read_text(encoding="ascii"))
    if row["grant"] != grant or (payload and row["payload"] != payload):
        raise Denied("该请求编号已使用，参数或授权范围不一致。")
    return dict(row["result"], replayed=True)


def begin(tx, world):
    require_clean(world)
    entry = dict(version=1, session=tx.context["session_id"], root=tx.root.name, level_only=tx.level_only,
                 before=_manifest_fingerprint(tx.before), after=_manifest_fingerprint(tx.after),
                 draft_commit=tx.operation=="commit_edit_session",
                 receipt=getattr(tx, "receipt", None))
    _atomic(pending(world), entry)
    tx.keep_backup = True
    return entry


def complete(world, entry):
    receipt = entry["receipt"]
    if receipt:
        path = _receipt_path(world, entry["session"], receipt["result"]["request_id"])
        _atomic(path, receipt)
    if entry.get("draft_commit"):
        draft_path(world).unlink(missing_ok=True)
    pending(world).unlink()


def recover(world, session_id):
    """Caller owns the session and world locks. Never guess at an unknown DB."""
    marker = pending(world)
    if not marker.exists() and not marker.is_symlink():
        return
    if _is_link_like(marker) or world.resolve() != world.absolute():
        raise Denied("MCP 恢复路径异常。")
    entry = json.loads(marker.read_text(encoding="ascii"))
    if (entry["version"] != 1 or entry["session"] != session_id
            or not re.fullmatch(r"\.mcp-[a-z0-9_-]+", entry["root"])):
        raise Denied("MCP 日志与当前临时存档不匹配。")
    root = world.parent / entry["root"]
    live, backup = world / "db", root / "previous"
    _reject_symlinks(world)
    _reject_symlinks(root)
    if not world.is_dir() or probe_existing_db_lock(live)[0] or probe_existing_db_lock(backup)[0]:
        raise Denied("临时存档不存在或数据库正在使用中。")
    files = _file_manifest(world)
    if not entry.get("level_only") and not live.exists() and backup.is_dir():
        # Validate the virtual restored tree before touching either directory.
        for item in _file_manifest(backup):
            if item["path"] != "LOCK":
                files.append(dict(item, path="db/" + item["path"]))
        files.sort(key=lambda row: Path(row["path"]))
        if _manifest_fingerprint(files) != entry["before"]:
            raise Denied("MCP 备份校验失败，请保留临时目录。")
        backup.rename(live)
        files = _file_manifest(world)
    fingerprint = _manifest_fingerprint(files)
    if live.is_dir() and fingerprint == entry["after"]:
        # The UI may never have refreshed snapshot shards after the swap.
        snapshot = world.parent / "snapshot"
        if _is_link_like(snapshot):
            raise Denied("快照目录路径异常。")
        (snapshot / "metadata.json").unlink(missing_ok=True)
        complete(world, entry)
    elif live.is_dir() and fingerprint == entry["before"]:
        marker.unlink()
    else:
        raise Denied("无法确认 MCP 提交结果，已保留临时存档和备份。")
    changed(world)
