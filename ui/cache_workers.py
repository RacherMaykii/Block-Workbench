from __future__ import annotations

import os
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from core.constants import (
    BIOME_CACHE,
    CHUNK_LIBRARY,
    ITEM_ICONS_ROOT,
    MAP_CACHE_ROOT,
    LOG_DIR,
    directory_size_bytes,
)


class CacheClearWorker(QObject):
    progress = Signal(int, str)
    finished = Signal()
    failed = Signal(str)

    def __init__(self, cache_root: Path, display_name: str = "地图缓存") -> None:
        super().__init__()
        self.cache_root = cache_root
        self.display_name = display_name

    @Slot()
    def run(self) -> None:
        try:
            files: list[Path] = []
            dirs: list[Path] = []
            if self.cache_root.exists():
                for root, dirnames, filenames in os.walk(self.cache_root, topdown=False):
                    current = Path(root)
                    dirs.append(current)
                    for filename in filenames:
                        files.append(current / filename)

            total = max(1, len(files))
            for index, path in enumerate(files, 1):
                try:
                    path.unlink()
                except OSError:
                    pass
                if index == 1 or index % 100 == 0 or index == len(files):
                    self.progress.emit(int(index / total * 100), f"正在清除{self.display_name} {index}/{len(files)}")

            for path in dirs:
                try:
                    if path != self.cache_root:
                        path.rmdir()
                except OSError:
                    pass

            if self.cache_root.exists():
                try:
                    shutil.rmtree(self.cache_root, ignore_errors=True)
                except OSError:
                    pass
            self.cache_root.mkdir(parents=True, exist_ok=True)
            self.progress.emit(100, f"{self.display_name}已清除")
            self.finished.emit()
        except Exception as exc:
            self.failed.emit(str(exc))

class CacheSizeWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    @Slot()
    def run(self) -> None:
        try:
            self.finished.emit(
                {
                    "map_cache": directory_size_bytes(MAP_CACHE_ROOT),
                    "biome_cache": directory_size_bytes(BIOME_CACHE),
                    "item_icons": directory_size_bytes(ITEM_ICONS_ROOT),
                    "chunk_library": directory_size_bytes(CHUNK_LIBRARY),
                    "logs": directory_size_bytes(LOG_DIR),
                }
            )
        except Exception as exc:
            self.failed.emit(str(exc))
