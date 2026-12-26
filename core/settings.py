from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .constants import APP_DIR, RENDER_STEP, SETTINGS_FILE, ensure_app_dirs


VALID_RENDER_STEPS = {1, 2, 4, 8, 16}
DEFAULT_CACHE_LIMIT_MB = 512
DEFAULT_LOG_LIMIT_MB = 64
DEFAULT_LOG_KEEP_COUNT = 30
CHUNK_READ_MODES = {"fast", "balanced", "strict"}
VALID_WORKER_COUNTS = {0, 1, 2, 4, 6, 8, 12, 16}
BIOME_TOOLS = {"point", "box", "circle", "bucket", "eyedropper"}
LEVELDB_BACKEND_MODES = {"builtin", "external"}
LEVELDB_EXTERNAL_BACKEND_TYPES = {"auto", "leveldb", "plyvel"}
DIALOG_DIRECTORY_FIELDS = (
    "open_world_dir",
    "new_world_dir",
    "save_as_dir",
    "map_art_import_dir",
    "map_art_package_import_dir",
    "map_art_export_dir",
    "plugin_import_dir",
    "chunk_export_dir",
    "world_tools_export_dir",
    "diagnostics_export_dir",
    "voidstory_project_dir",
)


def default_dialog_directory() -> str:
    return str(APP_DIR)


def dialog_directory(settings: "AppSettings", field_name: str) -> str:
    value = getattr(settings, field_name, "") or default_dialog_directory()
    path = Path(value)
    if path.is_file():
        path = path.parent
    if not path.is_dir():
        path = APP_DIR
    return str(path)


def remember_dialog_directory(settings: "AppSettings", field_name: str, chosen_path: str | Path) -> bool:
    if not str(chosen_path):
        return False
    chosen = Path(chosen_path)
    directory = chosen if chosen.is_dir() else chosen.parent
    if not directory.is_dir():
        return False
    setattr(settings, field_name, str(directory))
    return True


@dataclass
class AppSettings:
    render_step: int = RENDER_STEP
    auto_cache_cleanup: bool = True
    cache_limit_mb: int = DEFAULT_CACHE_LIMIT_MB
    auto_log_cleanup: bool = True
    log_limit_mb: int = DEFAULT_LOG_LIMIT_MB
    log_keep_count: int = DEFAULT_LOG_KEEP_COUNT
    cache_write_enabled: bool = True
    safe_operation_mode: bool = True
    chunk_read_mode: str = "balanced"
    worker_count: int = 0
    biome_load_chunk_background: bool = False
    biome_opacity: int = 70
    biome_tool: str = "point"
    biome_brush_size: int = 1
    biome_primary: int = 1
    biome_secondary: int = 4
    biome_render_step: int = RENDER_STEP
    biome_auto_save_draft: bool = True
    open_world_dir: str = ""
    new_world_dir: str = ""
    save_as_dir: str = ""
    map_art_import_dir: str = ""
    map_art_package_import_dir: str = ""
    map_art_export_dir: str = ""
    plugin_import_dir: str = ""
    chunk_export_dir: str = ""
    world_tools_export_dir: str = ""
    diagnostics_export_dir: str = ""
    voidstory_project_dir: str = ""
    leveldb_backend_mode: str = "builtin"
    external_leveldb_backend_type: str = "auto"
    external_leveldb_backend_path: str = ""
    external_leveldb_python_path: str = ""
    launch_count: int = 0
    star_prompt_shown: bool = False
    resource_pack_reminders: bool = True
    recent_worlds: list[str] = field(default_factory=list)
    sidebar_widths: list[int] = field(default_factory=lambda: [250, 270])
    sidebar_hidden: list[bool] = field(default_factory=lambda: [False, False])
    developer_tools: bool = False
    mcp_endpoint: str = ""
    mcp_notify: bool = True
    mcp_enabled: bool = False
    mcp_quick_access: bool = True
    mcp_pairing_key: str = field(default="", repr=False)


def load_settings() -> AppSettings:
    ensure_app_dirs()
    if not SETTINGS_FILE.exists():
        return AppSettings()
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        render_step = int(data.get("render_step", RENDER_STEP))
        if render_step not in VALID_RENDER_STEPS:
            render_step = RENDER_STEP
        auto_cache_cleanup = bool(data.get("auto_cache_cleanup", True))
        cache_limit_mb = int(data.get("cache_limit_mb", DEFAULT_CACHE_LIMIT_MB))
        if cache_limit_mb < 16:
            cache_limit_mb = 16
        auto_log_cleanup = bool(data.get("auto_log_cleanup", True))
        log_limit_mb = int(data.get("log_limit_mb", DEFAULT_LOG_LIMIT_MB))
        if log_limit_mb < 1:
            log_limit_mb = 1
        log_keep_count = int(data.get("log_keep_count", DEFAULT_LOG_KEEP_COUNT))
        log_keep_count = max(1, min(999, log_keep_count))
        cache_write_enabled = bool(data.get("cache_write_enabled", True))
        safe_operation_mode = bool(data.get("safe_operation_mode", True))
        chunk_read_mode = str(data.get("chunk_read_mode", "balanced"))
        if chunk_read_mode not in CHUNK_READ_MODES:
            chunk_read_mode = "balanced"
        worker_count = int(data.get("worker_count", 0))
        if worker_count not in VALID_WORKER_COUNTS:
            worker_count = 0
        biome_opacity = int(data.get("biome_opacity", 70))
        biome_opacity = max(0, min(100, biome_opacity))
        biome_tool = str(data.get("biome_tool", "point"))
        if biome_tool not in BIOME_TOOLS:
            biome_tool = "point"
        biome_brush_size = int(data.get("biome_brush_size", 1))
        if biome_brush_size not in {1, 2, 4, 8, 16}:
            biome_brush_size = 1
        biome_render_step = int(data.get("biome_render_step", RENDER_STEP))
        if biome_render_step not in VALID_RENDER_STEPS:
            biome_render_step = RENDER_STEP
        leveldb_backend_mode = str(data.get("leveldb_backend_mode", "builtin"))
        if leveldb_backend_mode not in LEVELDB_BACKEND_MODES:
            leveldb_backend_mode = "builtin"
        external_leveldb_backend_type = str(data.get("external_leveldb_backend_type", "auto"))
        if external_leveldb_backend_type not in LEVELDB_EXTERNAL_BACKEND_TYPES:
            external_leveldb_backend_type = "auto"
        def pair(key, kind, default):
            value = data.get(key)
            if isinstance(value, list) and len(value) == 2 and all(type(v) is kind for v in value):
                return value
            return default

        recent = data.get("recent_worlds")
        return AppSettings(
            recent_worlds=[v for v in recent if isinstance(v, str) and v][:8] if isinstance(recent, list) else [],
            sidebar_widths=pair("sidebar_widths", int, [250, 270]),
            sidebar_hidden=pair("sidebar_hidden", bool, [False, False]),
            developer_tools=data.get("developer_tools") is True,
            mcp_notify=bool(data.get("mcp_notify", True)),
            mcp_enabled=data.get("mcp_enabled") is True,
            mcp_quick_access=data.get("mcp_quick_access", True) is True,
            mcp_pairing_key=str(data.get("mcp_pairing_key","")),
            mcp_endpoint=str(data.get("mcp_endpoint", "")),
            render_step=render_step,
            auto_cache_cleanup=auto_cache_cleanup,
            cache_limit_mb=cache_limit_mb,
            auto_log_cleanup=auto_log_cleanup,
            log_limit_mb=log_limit_mb,
            log_keep_count=log_keep_count,
            cache_write_enabled=cache_write_enabled,
            safe_operation_mode=safe_operation_mode,
            chunk_read_mode=chunk_read_mode,
            worker_count=worker_count,
            biome_load_chunk_background=bool(data.get("biome_load_chunk_background", False)),
            biome_opacity=biome_opacity,
            biome_tool=biome_tool,
            biome_brush_size=biome_brush_size,
            biome_primary=int(data.get("biome_primary", 1)),
            biome_secondary=int(data.get("biome_secondary", 4)),
            biome_render_step=biome_render_step,
            biome_auto_save_draft=bool(data.get("biome_auto_save_draft", True)),
            open_world_dir=str(data.get("open_world_dir", "")),
            new_world_dir=str(data.get("new_world_dir", "")),
            save_as_dir=str(data.get("save_as_dir", "")),
            map_art_import_dir=str(data.get("map_art_import_dir", "")),
            map_art_package_import_dir=str(data.get("map_art_package_import_dir", "")),
            map_art_export_dir=str(data.get("map_art_export_dir", "")),
            plugin_import_dir=str(data.get("plugin_import_dir", "")),
            chunk_export_dir=str(data.get("chunk_export_dir", "")),
            world_tools_export_dir=str(data.get("world_tools_export_dir", "")),
            diagnostics_export_dir=str(data.get("diagnostics_export_dir", "")),
            voidstory_project_dir=str(data.get("voidstory_project_dir", "")),
            leveldb_backend_mode=leveldb_backend_mode,
            external_leveldb_backend_type=external_leveldb_backend_type,
            external_leveldb_backend_path=str(data.get("external_leveldb_backend_path", "")),
            external_leveldb_python_path=str(data.get("external_leveldb_python_path", "")),
            launch_count=max(0, int(data.get("launch_count", 0))),
            star_prompt_shown=bool(data.get("star_prompt_shown", False)),
            resource_pack_reminders=bool(data.get("resource_pack_reminders", True)),
        )
    except Exception:
        return AppSettings()


def save_settings(settings: AppSettings) -> None:
    ensure_app_dirs()
    SETTINGS_FILE.write_text(
        json.dumps(
            {
                "recent_worlds": settings.recent_worlds,
                "sidebar_widths": settings.sidebar_widths,
                "sidebar_hidden": settings.sidebar_hidden,
                "developer_tools": settings.developer_tools,
                "mcp_endpoint": settings.mcp_endpoint,
                "mcp_notify": settings.mcp_notify,
                "mcp_enabled": settings.mcp_enabled,
                "mcp_quick_access": settings.mcp_quick_access,
                "mcp_pairing_key": settings.mcp_pairing_key,
                "render_step": settings.render_step,
                "auto_cache_cleanup": settings.auto_cache_cleanup,
                "cache_limit_mb": settings.cache_limit_mb,
                "auto_log_cleanup": settings.auto_log_cleanup,
                "log_limit_mb": settings.log_limit_mb,
                "log_keep_count": settings.log_keep_count,
                "cache_write_enabled": settings.cache_write_enabled,
                "safe_operation_mode": settings.safe_operation_mode,
                "chunk_read_mode": settings.chunk_read_mode,
                "worker_count": settings.worker_count,
                "biome_load_chunk_background": settings.biome_load_chunk_background,
                "biome_opacity": settings.biome_opacity,
                "biome_tool": settings.biome_tool,
                "biome_brush_size": settings.biome_brush_size,
                "biome_primary": settings.biome_primary,
                "biome_secondary": settings.biome_secondary,
                "biome_render_step": settings.biome_render_step,
                "biome_auto_save_draft": settings.biome_auto_save_draft,
                "open_world_dir": settings.open_world_dir,
                "new_world_dir": settings.new_world_dir,
                "save_as_dir": settings.save_as_dir,
                "map_art_import_dir": settings.map_art_import_dir,
                "map_art_package_import_dir": settings.map_art_package_import_dir,
                "map_art_export_dir": settings.map_art_export_dir,
                "plugin_import_dir": settings.plugin_import_dir,
                "chunk_export_dir": settings.chunk_export_dir,
                "world_tools_export_dir": settings.world_tools_export_dir,
                "diagnostics_export_dir": settings.diagnostics_export_dir,
                "voidstory_project_dir": settings.voidstory_project_dir,
                "leveldb_backend_mode": settings.leveldb_backend_mode,
                "external_leveldb_backend_type": settings.external_leveldb_backend_type,
                "external_leveldb_backend_path": settings.external_leveldb_backend_path,
                "external_leveldb_python_path": settings.external_leveldb_python_path,
                "launch_count": settings.launch_count,
                "star_prompt_shown": settings.star_prompt_shown,
                "resource_pack_reminders": settings.resource_pack_reminders,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def recommended_worker_count() -> int:
    cpu_count = os.cpu_count() or 4
    return max(1, min(8, cpu_count))


def worker_count_options() -> list[int]:
    cpu_count = os.cpu_count() or 4
    options = [0, 1, 2, 4, 6, 8, 12, 16]
    return [value for value in options if value == 0 or value <= max(1, cpu_count)]
