import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QWidget
from shiboken6 import delete
from core.plugin_host import PluginManager, PluginError
from core.plugin_host.preferences import PluginSettings
from tools.plugin_sdk import new, check
from ui.main_window import MainWindow


class PluginCenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["plugin-center"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"BW_PLUGIN_DATA_ROOT": tmp.name, "BW_DISABLE_PLUGINS": "0"})
        env.start()
        self.addCleanup(env.stop)
        self.manager = PluginManager(self.root)

    def window(self):
        with patch.object(MainWindow, "try_recover_session"), patch.object(MainWindow, "refresh_library"), \
                patch.object(MainWindow, "start_console_timer"), patch.object(MainWindow, "_record_launch_and_maybe_prompt_star"):
            w = MainWindow()
        self.addCleanup(lambda: delete(w))
        w.switch_module(w.plugins_index)
        return w

    def sample(self, version="1.0.0", **extra):
        meta = dict(schema_version=2, host_api=2, id="sample", name="Sample", version=version,
                    entry="sample.entry:create_page", **extra)
        target = self.root / (version + ".bwplugin")
        with zipfile.ZipFile(target, "x") as archive:
            archive.writestr("manifest.json", json.dumps(meta))
            archive.writestr("sample/__init__.py", "")
            archive.writestr("sample/entry.py", "raise RuntimeError('loaded')\n")
        return self.manager.install(target)

    def test_stopped_plugin_does_not_execute_and_keeps_settings(self):
        p = self.sample()
        settings = PluginSettings(self.root, p)
        settings.set("value", 5)
        settings.save()
        self.manager.preferences.update("sample", enabled=False, pinned=True)
        reopened = PluginManager(self.root)
        self.assertTrue(reopened.preferences.get("sample")["pinned"])
        with self.assertRaises(PluginError):
            reopened.create_page("sample", None)
        reopened.uninstall("sample")
        self.assertEqual(PluginSettings(self.root, p).get("value"), 5)

    def test_version_preference_and_invalid_upgrade(self):
        self.sample()
        self.sample("2.0.0")
        self.manager.select_version("sample", "1.0.0")
        self.assertEqual(PluginManager(self.root).list_installed()[0]["version"], "1.0.0")
        with self.assertRaises(PluginError):
            self.sample("3.0.0", settings={"schema": "../untrusted.json"})
        self.assertEqual(self.manager.list_installed()[0]["version"], "1.0.0")
        self.sample("4.0.0")
        self.assertEqual(self.manager.list_installed()[0]["version"], "4.0.0")

    def test_actions_hide_independently_and_safe_mode_keeps_management(self):
        p = self.sample(contributes={"actions": [
            {"id": "open", "title": "Sample", "location": "chunk.sidebar"},
            {"id": "menu", "title": "Sample", "location": "chunk.context_menu"},
        ]})
        w = self.window()
        runtime = w.more_functions_page
        self.assertEqual(w.plugin_actions_layout.count(), 1)
        runtime.change("sample", **{"action.open": False})
        self.assertEqual(w.plugin_actions_layout.count(), 0)
        self.assertEqual(len(list(runtime.contributions([p], "chunk.context_menu"))), 1)
        with patch.dict(os.environ, {"BW_DISABLE_PLUGINS": "1"}):
            safe = self.window().more_functions_page
            self.assertEqual(safe.center.list.count(), 1)
            self.assertFalse(safe.center.open_button.isEnabled())
            self.assertFalse(safe.manager._factories)

    def test_extension_slots_shortcuts_and_cache_navigation(self):
        locations = ["archive.sidebar", "player.sidebar", "world_tools.sidebar", "map_art.sidebar",
                     "chunk.toolbar", "status_bar", "map_art.context_menu"]
        p = self.sample(contributes={"actions": [
            {"id": f"tool{i}", "title": "Sample", "location": loc}
            for i, loc in enumerate(locations)
        ]})
        w = self.window()
        runtime = w.more_functions_page
        for loc in locations[:5]:
            self.assertEqual(runtime.extension_slots[loc].count(), 1)
        menu = QMenu()
        runtime.extend_menu(menu, "map_art.context_menu")
        self.assertEqual(len(menu.actions()), 1)
        self.assertFalse(runtime.status_menu.menu().isEmpty())
        self.assertTrue(runtime.conflict("Ctrl+C", "sample", [p]))
        self.assertTrue(runtime.conflict("F9", "sample", [p]))
        self.assertFalse(runtime.conflict("Ctrl+Alt+F9", "sample", [p]))
        runtime.change("sample", shortcut="Ctrl+Alt+F9")
        self.assertEqual(len(runtime.bindings), 1)
        runtime.center.open_cache()
        self.assertEqual(runtime.center.tabs.currentIndex(), 5)
        runtime.toggle(p, False)
        self.assertTrue(runtime.status_menu.menu().isEmpty())
        self.assertFalse(runtime.bindings)
        for loc in locations[:5]:
            self.assertEqual(runtime.extension_slots[loc].count(), 0)
        self.assertFalse(runtime.manager._factories)

    def test_busy_disable_and_custom_settings(self):
        p = self.sample()
        runtime = self.window().more_functions_page
        def make_settings(pid, api, parent):
            QTimer.singleShot(0, parent.accept)
            return QWidget(parent)
        with patch.object(runtime.manager, "create_settings_page", side_effect=make_settings) as factory:
            runtime.open_settings(p)
            factory.assert_called_once()
        page = QWidget(runtime)
        page.is_busy = lambda: True
        runtime._contents["sample"] = page
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            runtime.toggle(p, False)
        self.assertTrue(runtime.prefs.enabled("sample"))
        self.assertTrue(runtime.prefs.get("sample")["disable_next_start"])
        self.assertFalse(PluginManager(self.root).preferences.enabled("sample"))

    def test_migration_recovery_and_cache_isolation(self):
        p = self.sample()
        settings = PluginSettings(self.root, p)
        settings.set("legacy", 6)
        settings.save()
        p["settings"] = {"schema": "schema.json"}
        schema = {"schema_version": 1, "groups": [{"fields": [
            {"key": "count", "previous_key": "legacy", "type": "integer", "label": "Count", "default": 1}
        ]}]}
        (Path(p["path"]) / "schema.json").write_text(json.dumps(schema), encoding="utf8")
        migrated = PluginSettings(self.root, p)
        self.assertEqual(migrated.get("count"), 6)
        migrated.set("count", 7)
        migrated.save()
        migrated.path.write_text("{", encoding="utf8")
        recovered = PluginSettings(self.root, p)
        self.assertTrue(recovered.recovered)
        self.assertEqual(recovered.get("count"), 6)
        recovered.save()
        storage = recovered.storage
        project = storage.path("settings.json").parent.parent / "project"
        project.write_bytes(b"keep")
        (storage.cache / "test").write_bytes(b"1234")
        self.assertEqual(storage.cache_size(), 4)
        with self.assertRaises(ValueError):
            storage.path("..", "project")
        storage.clear_cache()
        self.assertEqual(storage.cache_size(), 0)
        self.assertEqual(project.read_bytes(), b"keep")
        self.assertEqual(PluginSettings(self.root, p).get("count"), 6)

    def test_package_toggle_settings_open_and_uninstall(self):
        source = self.root / "sample"
        new(source, "sample")
        manifest = source / "plugin.json"
        meta = json.loads(manifest.read_text(encoding="utf8"))
        meta["settings"] = {"schema": "settings.json"}
        manifest.write_text(json.dumps(meta), encoding="utf8")
        field = {"key": "project_directory", "type": "directory", "label": "Path", "default": ""}
        schema = {"schema_version": 1, "groups": [{"title": "Paths", "fields": [field]}]}
        (source / "settings.json").write_text(json.dumps(schema), encoding="utf8")
        archive = self.root / "sample.bwplugin"
        check(source, archive)
        p = self.manager.install(archive)
        w = self.window()
        runtime = w.more_functions_page
        center = runtime.center
        center.manage("sample", 1)
        self.assertFalse(runtime.manager._factories)
        center.form.controls["project_directory"][1](str(self.root))
        self.assertTrue(center.form.apply())
        runtime.change("sample", pinned=True)
        center.open_button.click()
        self.assertIsInstance(runtime._contents["sample"], QWidget)
        self.assertEqual(runtime._apis["sample"].settings.get("project_directory"), str(self.root))
        self.assertEqual(runtime._apis["sample"].capabilities()["api_version"], 2)
        self.assertIs(w.center_stack.currentWidget(), runtime.workspace)
        runtime.back()
        center.toggle.click()
        self.assertFalse(runtime.pages)
        self.assertFalse(runtime.pin_buttons)
        self.assertFalse(PluginManager(self.root).preferences.enabled("sample"))
        center.toggle.click()
        self.assertTrue(runtime.pin_buttons)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            runtime._uninstall(p)
        self.assertEqual(center.list.count(), 0)
        self.assertTrue((self.root / "plugin_data/sample/.workbench/settings.json").is_file())
