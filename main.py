from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from core import diagnostics
from core.constants import RESOURCES, ensure_app_dirs
from core.single_instance import SingleInstanceLock
from ui.main_window import MainWindow


def main() -> int:
    os.environ.setdefault("PYTHONUTF8", "1")
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    ensure_app_dirs()
    app = QApplication(sys.argv)
    app.setStyle("Fusion")

    icon_path = RESOURCES / "app_icons" / "app_icon_mini.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    instance_lock = SingleInstanceLock()
    if not instance_lock.acquire():
        QMessageBox.information(None, "程序已打开", "方块工坊已经在运行。\n请切换到已打开的窗口继续使用。")
        return 0
    app._chunk_workbench_instance_lock = instance_lock
    app.aboutToQuit.connect(instance_lock.release)

    diagnostics.configure("DEBUG")
    diagnostics.log_startup()

    style_path = RESOURCES / "style.qss"
    if style_path.exists():
        stylesheet = style_path.read_text(encoding="utf-8").replace("__RESOURCE_DIR__", RESOURCES.as_posix())
        app.setStyleSheet(stylesheet)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
