"""Explicit isolated plugin launch check for source and frozen hosts."""
import argparse
import json
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMainWindow, QWidget
from core.plugin_api import PluginHostAPI
from ui.plugins.api import PluginUI
from .preferences import PluginSettings
from .registry import PluginManager
from .services import Events, Snapshots
from .data import PluginData
from ui.plugins.tasks import PluginTasks
from ui.plugins.map_api import MapAPI
from ui.map_view import MapView


def run(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-smoke", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=False)
    report = {"world_opened": False, "world_written": False}
    app = QApplication.instance() or QApplication([])
    try:
        manager = PluginManager(args.output / "data")
        plugin = manager.install(args.plugin_smoke)
        api = PluginHostAPI(manager.data_root / "plugin_data" / plugin["id"])
        api.api_version = plugin["host_api"]
        api.settings = PluginSettings(manager.data_root, plugin)
        api.storage = api.settings.storage
        api.log = api.storage.log
        window = QMainWindow()
        api.ui = PluginUI(window, window.statusBar())
        Snapshots(None).bind(api)
        api.data = PluginData(manager.data_root, plugin)
        api.events = Events(api.log)
        api.tasks = PluginTasks(window, api.log, api.ui.show_notification)
        api.map = MapAPI(MapView(), api.events, lambda: False)
        api.selection.set = api.map.select
        page = manager.create_page(plugin["id"], api)
        if not isinstance(page, QWidget):
            raise TypeError("Plugin did not return QWidget")
        page.resize(1200, 850)
        page.show()

        def capture():
            report["page_created"] = True
            report["screenshot_saved"] = page.grab().save(str(args.output / "page.png"))
            app.quit()

        QTimer.singleShot(1800, capture)
        app.exec()
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    (args.output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report.get("page_created") and report.get("screenshot_saved") else 1
