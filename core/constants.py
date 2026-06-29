from __future__ import annotations

import os
from pathlib import Path


APP_DIR = Path(__file__).resolve().parents[1]
APP_VERSION = "0.1"
BUILD_TYPE = "development"
REPOSITORY_URL = "https://github.com/RacherMaykii/Block-Workbench"
RELEASES_URL = f"{REPOSITORY_URL}/releases"
ISSUES_URL = f"{REPOSITORY_URL}/issues"
LATEST_RELEASE_API_URL = "https://api.github.com/repos/RacherMaykii/Block-Workbench/releases/latest"
TAGS_API_URL = "https://api.github.com/repos/RacherMaykii/Block-Workbench/tags"
APP_WORKSPACE = APP_DIR / "app_workspace"
LOG_DIR = APP_WORKSPACE / "logs"
DIAGNOSTIC_DIR = APP_WORKSPACE / "diagnostics"
CURRENT_SESSION = APP_WORKSPACE / "current_session"
SESSION_WORLD = CURRENT_SESSION / "world"
SESSION_FILE = CURRENT_SESSION / "session.json"
SETTINGS_FILE = APP_WORKSPACE / "settings.json"
MAP_CACHE = APP_WORKSPACE / "map_cache"
BIOME_CACHE = APP_WORKSPACE / "biome_cache"
ITEM_ICONS_CACHE = APP_WORKSPACE / "item_icons"
SNAPSHOT_DIR = CURRENT_SESSION / "snapshot"
CHUNK_LIBRARY = APP_DIR / "chunk_library"
RESOURCES = APP_DIR / "resources"
ASSETS_DIR = RESOURCES / "assets"
VANILLA_ASSETS = ASSETS_DIR / "vanilla"

DEFAULT_DIMENSION = "minecraft:overworld"
RENDER_STEP = 8
CHUNK_PIXELS = 16 // RENDER_STEP
FORMAT_VERSION = 1

DIMENSION_ALIASES = {
    "minecraft": "minecraft:overworld",
    "overworld": "minecraft:overworld",
    "minecraft:overworld": "minecraft:overworld",
    "nether": "minecraft:the_nether",
    "the_nether": "minecraft:the_nether",
    "minecraft:the_nether": "minecraft:the_nether",
    "end": "minecraft:the_end",
    "the_end": "minecraft:the_end",
    "minecraft:the_end": "minecraft:the_end",
}


def normalize_dimension(dimension: str | None) -> str:
    if not dimension:
        return DEFAULT_DIMENSION
    return DIMENSION_ALIASES.get(str(dimension).lower(), str(dimension))


def ensure_app_dirs() -> None:
    for path in (
        APP_WORKSPACE,
        LOG_DIR,
        DIAGNOSTIC_DIR,
        CURRENT_SESSION,
        ITEM_ICONS_CACHE,
        MAP_CACHE,
        BIOME_CACHE,
        SNAPSHOT_DIR,
        CHUNK_LIBRARY,
        RESOURCES,
    ):
        path.mkdir(parents=True, exist_ok=True)


def directory_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        pass
        except OSError:
            pass
    return total
