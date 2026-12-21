import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from shiboken6 import delete

from core.plugin_host import PluginError, PluginManager
from core.plugin_host.data import PluginData
from core.plugin_host.services import Snapshots
from tools.plugin_sdk import new, check
from ui.main_window import MainWindow


class SDKTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.manager = PluginManager(self.root)
        self.source = self.root / "demo"
        new(self.source, "demo")

    def pack(self, name="demo", **updates):
        path = self.source / "plugin.json"
        manifest = json.loads(path.read_text(encoding="utf8"))
        manifest.update(updates)
        path.write_text(json.dumps(manifest), encoding="utf8")
        archive = self.root / (name + ".bwplugin")
        check(self.source, archive)
        return archive

    def test_sdk_no_overwrite_no_execution_and_invalid_package(self):
        code = self.source / "extension/entry.py"
        code.write_text("raise RuntimeError('never imported')", encoding="utf8")
        archive = self.pack()
        self.assertEqual(check(archive)["id"], "demo")
        with self.assertRaises(ValueError):
            check(self.source, archive)
        with self.assertRaises(FileExistsError):
            new(self.source, "demo")
        code.write_text("def foo(", encoding="utf8")
        with self.assertRaises(PluginError):
            self.pack("invalid")
        self.assertFalse((self.root / "invalid.bwplugin").exists())

    def test_mcp_manifest_preflight(self):
        self.pack(mcp={"min_api":2,"requires":["images","queries","tasks"]})
        for index, spec in enumerate(({"min_api":3},{"min_api":True},{"requires":["shell"]},{"unexpected":[] })):
            with self.assertRaises(PluginError):
                self.pack("bad"+str(index),mcp=spec)

    def test_host_ranges_dependencies_and_cycles(self):
        with self.assertRaises(PluginError):
            self.pack("future", host_version={"min": "99.0"})
        with self.assertRaises(PluginError):
            self.pack("old", host_version={"max_exclusive": "0.1"})
        with self.assertRaises(PluginError):
            self.pack("unsupported", host_version={}, dependencies={"libraries": {"untrusted": "1.0"}})
        demo = self.pack(dependencies={"plugins": {"base": "1.0"}})
        with self.assertRaises(PluginError):
            self.manager.install(demo)
        self.manager.install(self.pack("base", id="base", dependencies={}))
        self.manager.install(demo)
        with self.assertRaises(PluginError):
            self.manager.install(self.pack("cycle", version="2.0.0", dependencies={"plugins": {"demo": "1"}}))
        self.manager.preferences.update("base", enabled=False)
        with self.assertRaises(PluginError):
            self.manager.create_page("demo", None)
        self.assertFalse(self.manager._factories)

    def test_json_migration_backup_collision_and_rollback(self):
        prior = PluginData(self.root, {"id": "demo"})
        prior.save({"old": 8, "new": 9})
        p = {"id": "demo", "data_version": 3, "migrations": {
            "1": {"rename": {"old": "new"}}, "2": {"defaults": {"name": "test"}}}}
        data = PluginData(self.root, p)
        with self.assertRaises(ValueError):
            data.load()
        self.assertEqual(prior.load(), {"old": 8, "new": 9})
        prior.save({"old": 8})
        self.assertEqual(data.load(), {"new": 8, "name": "test"})
        self.assertEqual(data.load()["new"], 8)
        backups = list(data.storage.path().glob("data-v1-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text())["values"], {"old": 8})
        with self.assertRaises(ValueError):
            prior.save({})
        self.assertEqual(data.load()["new"], 8)

    def test_upgrade_preflight_and_deferred_migration(self):
        old = self.manager.install(self.pack())
        data = PluginData(self.root, old)
        data.save({"a": 1, "b": 2})
        upgrade = self.pack("next", version="2.0.0", data_version=2, migrations={"1": {"rename": {"a": "b"}}})
        with self.assertRaises(PluginError):
            self.manager.install(upgrade)
        self.assertEqual(len(self.manager.versions()), 1)
        data.save({"a": 1})
        latest = self.manager.install(upgrade)
        self.assertEqual(data.load(), {"a": 1})
        self.manager._factory("demo")
        self.assertEqual(PluginData(self.root, latest).load(), {"b": 1})
        with self.assertRaises(PluginError):
            self.manager.select_version("demo", "1.0.0")
        self.assertEqual(self.manager.list_installed()[0]["version"], "2.0.0")

    def test_detached_snapshots(self):
        player = SimpleNamespace(key_text="local", is_local=True, parsed=True, inventory=[])
        biome = SimpleNamespace(image=QImage(2, 2, QImage.Format.Format_RGB32), bounds=(-1, 0, -1, 0),
                                step=8, current_pixels=[3, 4, 5, 65535])
        host = SimpleNamespace(player_entries=[player], biome_result=biome, scoreboard_data=SimpleNamespace(root={}))
        snapshots = Snapshots(host)
        snapshots.players()[0]["inventory"].append({})
        self.assertFalse(player.inventory)
        self.assertEqual(snapshots.biome_at(-16, 0), 3)
        self.assertIsNone(snapshots.biome_at(-1, 15))
        self.assertEqual(snapshots.scoreboard()["subjects"], [])
        self.assertFalse(host.scoreboard_data.root)

    def open_page(self):
        self.app = QApplication.instance() or QApplication(["plugin-sdk"])
        p = self.manager.install(self.pack())
        with patch.dict(os.environ, {"BW_PLUGIN_DATA_ROOT": str(self.root), "BW_DISABLE_PLUGINS": "0"}), \
                patch.object(MainWindow, "try_recover_session"), patch.object(MainWindow, "refresh_library"), \
                patch.object(MainWindow, "start_console_timer"), patch.object(MainWindow, "_record_launch_and_maybe_prompt_star"):
            self.window = MainWindow()
        self.addCleanup(lambda: delete(self.window))
        self.runtime = self.window.more_functions_page
        with patch.object(QMessageBox, "warning"):
            self.runtime._open_plugin(p)
        return self.runtime._apis["demo"]

    def wait(self, api):
        for _ in range(300):
            if not api.tasks.busy:
                return
            QTest.qWait(10)
        self.fail("worker timeout")

    def test_tasks_success_error_cancel_and_busy_guard(self):
        api = self.open_page()
        calls = []
        def work(task):
            task.progress(50, "half")
            return threading.get_ident()
        api.tasks.run("demo", work, on_done=lambda result: calls.append((result, threading.get_ident())))
        self.assertTrue(self.runtime.busy("demo"))
        with patch.object(QMessageBox, "information"):
            self.assertTrue(self.window._plugin_tasks_pending())
        self.wait(api)
        self.assertNotEqual(calls[0][0], threading.get_ident())
        self.assertEqual(calls[0][1], threading.get_ident())
        api.tasks.run("error", lambda task: 1 / 0, on_error=calls.append, show_progress=False)
        self.wait(api)
        self.assertIn("ZeroDivisionError", calls[-1])
        cancel = api.tasks.run("cancel", work, on_done=calls.append, on_cancel=lambda: calls.append("cancelled"))
        cancel()
        self.wait(api)
        self.assertEqual(calls[-1], "cancelled")
        self.assertFalse(self.runtime.tasks_running())

    def test_layers_selection_pointer_and_unload(self):
        api = self.open_page()
        self.window.show()
        self.window.switch_module(1)
        self.window.switch_to_chunk_clip()
        view = self.window.map_view
        view.set_scene_bounds((-4, -4, 4, 4))
        view.scale(8, 8)
        view.centerOn(0, 0)
        self.app.processEvents()
        view.export_image(self.root / "before.png")
        changes, clicks = [], []
        unsubscribe = api.events.on("selection_changed", changes.append)
        api.events.on("map_click", clicks.append)
        api.selection.set([(-1, -1)])
        with self.assertRaises(ValueError):
            api.selection.set([(0, 0), (100, 100)])
        self.assertEqual(api.selection.get()["chunks"], [[-1, -1]])
        api.selection.set([(1, 1)], "add")
        api.selection.set([(-1, -1)], "remove")
        unsubscribe()
        self.assertEqual(changes, [1, 2, 1])
        before = view.viewport().grab().toImage()
        api.map.set_layer("test", [{"type": "point", "at": [0, 0], "label": "marker"},
                                   {"type": "line", "at": [1, 1], "to": [16, 0]}])
        self.assertNotEqual(view.viewport().grab().toImage(), before)
        view.export_image(self.root / "after.png")
        self.assertEqual((self.root / "before.png").read_bytes(), (self.root / "after.png").read_bytes())
        for pixels in (2, 16):
            view.set_chunk_pixels(pixels)
            point = view.mapFromScene(QPointF(-pixels / 2, -pixels / 2))
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=point)
            self.assertEqual(clicks[-1], {"x": -8, "z": -8, "cx": -1, "cz": -1})
        view.reset()
        self.assertFalse(api.map.layers)
        self.runtime.back()
        self.runtime.toggle(self.runtime.center.plugins["demo"], False)
        self.assertFalse(view.plugin_maps)
        with self.assertRaises(RuntimeError):
            api.map.clear()
