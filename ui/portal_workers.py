from __future__ import annotations

from .worker_common import *  # noqa: F403

class PortalScanWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, world_path: Path) -> None:
        super().__init__()
        self.world_path = world_path

    @Slot()
    def run(self) -> None:
        try:
            result = scan_portals(self.world_path, lambda percent, message: self.progress.emit(percent, message))
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))
