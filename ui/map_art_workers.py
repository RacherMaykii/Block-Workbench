from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from core.map_art import build_map_art_cleanup_plan, scan_map_art


class MapArtScanWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, world_path: Path, include_empty: bool = False) -> None:
        super().__init__()
        self.world_path = world_path
        self.include_empty = include_empty

    @Slot()
    def run(self) -> None:
        try:
            entries = scan_map_art(
                self.world_path,
                lambda percent, message: self.progress.emit(percent, message),
                include_empty=self.include_empty,
            )
            self.finished.emit(entries)
        except Exception as exc:
            self.failed.emit(str(exc))

class MapArtCleanupWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, world_path: Path, mode: str) -> None:
        super().__init__()
        self.world_path = world_path
        self.mode = mode

    @Slot()
    def run(self) -> None:
        try:
            plan = build_map_art_cleanup_plan(
                self.world_path,
                self.mode,
                lambda percent, message: self.progress.emit(percent, message),
            )
            self.finished.emit(plan)
        except Exception as exc:
            self.failed.emit(str(exc))
