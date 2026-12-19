import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox, QWidget
from shiboken6 import delete
from ui.main_window import MainWindow


class PluginNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for name in ("try_recover_session", "_record_launch_and_maybe_prompt_star", "start_console_timer", "refresh_library"):
            mock = patch.object(MainWindow, name)
            mock.start()
            self.addCleanup(mock.stop)
        with patch.dict(os.environ, {"BW_PLUGIN_DATA_ROOT": self.temp.name}):
            self.window = MainWindow()
        self.addCleanup(lambda: delete(self.window))

    def test_no_more_tab_without_chunk_extensions(self):
        w = self.window
        page = w.more_functions_page
        self.assertTrue(w.chunk_more_button.isHidden())
        self.assertEqual(page.feature_layout.count(), 0)
        self.assertTrue(page.import_button.isEnabled())
        self.assertFalse(page.isAncestorOf(page.import_button))
        w.switch_module(1)
        w.chunk_biome_button.click()
        self.assertEqual(w.chunk_center_stack.currentIndex(), 1)
        w.open_more_functions()
        self.assertEqual(w.chunk_center_stack.currentIndex(), 1)

    def test_more_tracks_enabled_actions_and_falls_back_without_leaving_plugin_center(self):
        w = self.window
        page = w.more_functions_page
        plugin = {"id": "sample", "name": "Sample", "version": "0.1.0"}
        with patch.object(page.manager, "list_installed", return_value=[plugin]):
            page.refresh()
            self.assertFalse(w.chunk_more_button.isHidden())
            self.assertEqual(page.feature_layout.count(), 1)
            w.open_more_functions()
            self.assertIs(w.chunk_center_stack.currentWidget(), page)
            self.assertTrue(w.right_stack.isHidden())
            w.switch_module(w.plugins_index)
            page.change("sample", enabled=False)
            self.assertTrue(w.chunk_more_button.isHidden())
            self.assertEqual(w.center_stack.currentIndex(), w.plugins_index)
            self.assertEqual(w.chunk_center_stack.currentIndex(), 0)
            self.assertTrue(w.chunk_clip_button.isChecked())
            page.change("sample", enabled=True)
            self.assertFalse(w.chunk_more_button.isHidden())
            page.change("@ui", shortcuts=False)
            self.assertTrue(w.chunk_more_button.isHidden())

    def test_header_reserves_caption_space_with_many_pins(self):

        w = self.window
        page = w.more_functions_page
        plugins = [{"id": f"sample{i}", "name": "Sample plugin", "version": "1.0.0"} for i in range(10)]
        for plugin in plugins:
            page.prefs.update(plugin["id"], pinned=True)
        with patch.object(page.manager, "list_installed", return_value=plugins):
            page.refresh()
        header = w.app_header
        if header.controls is None:
            header.integrated = True
            header.prepare_caption()
        controls = header.controls
        w.show()
        for width in (1360, 980, 1126, 1200):
            w.resize(width, 700)
            self.app.processEvents()
            last = w.module_buttons[-1]
            edge = last.mapTo(w.app_header, last.rect().topRight()).x()
            self.assertLess(edge, controls.x())
            self.assertEqual(controls.size(), last.size(), f"width={width}")
            self.assertEqual(controls.y(), last.mapTo(header, last.rect().topLeft()).y())
            self.assertEqual(controls.close_button.width(), controls.width())
            self.assertLess(controls.close_button.geometry().bottom(), controls.minimize_button.y())
            self.assertLess(controls.minimize_button.geometry().right(), controls.maximize_button.x())
            self.assertLessEqual(controls.geometry().right(), header.width() - 1)
            self.assertTrue(page.pin_buttons)
            self.assertTrue(w.module_buttons[0].isVisible())

    def test_failed_plugin_stays_disabled_on_refresh(self):
        page = self.window.more_functions_page
        plugin = {"id": "broken", "name": "Broken", "version": "0.1.0"}
        count = self.window.chunk_center_stack.count()
        with patch.object(page.manager, "list_installed", return_value=[plugin]), patch.object(page.manager, "create_page", side_effect=ImportError("missing dependency")), patch("ui.more_functions_page.QMessageBox.warning"):
            page._open_plugin(plugin)
            page.refresh()
        self.assertEqual(self.window.chunk_center_stack.count(), count)
        self.assertFalse(page.feature_layout.itemAtPosition(0, 0).widget().isEnabled())

    def test_page_uses_plugin_scoped_api(self):
        page = self.window.more_functions_page
        plugin = {"id": "sample", "name": "Sample", "version": "0.1.0"}
        with patch.object(page.manager, "create_page", side_effect=lambda plugin_id, api, parent: QWidget(parent)):
            page._open_plugin(plugin)
        api = page._apis["sample"]
        self.assertEqual(api.data_root, Path(self.temp.name) / "plugin_data" / "sample")
        self.assertTrue(api.capabilities()["region_selection"]["supported"])
        self.assertFalse(api.get_selection()["map_loaded"])
        self.assertFalse(api.get_selection()["selection_valid"])
        self.assertIs(page.workspace.currentWidget(), page.pages["sample"])
        with patch.object(api, "get_session_info", return_value={
            "open": True, "safe_operation_mode": True, "dimension": "minecraft:overworld", "session_id": "test",
        }):
            self.assertTrue(api.request_region_selection()["opened"])
        self.assertEqual(self.window.chunk_center_stack.currentIndex(), 0)
        back = next(button for button in page.pages["sample"].findChildren(type(page.import_button)) if button.text() == "← 返回")
        self.assertEqual(back.maximumWidth(), 90)

    def test_successful_upgrade_discards_cached_page_api_and_failure(self):
        page = self.window.more_functions_page
        stale = QWidget()
        page.workspace.addWidget(stale)
        page.pages["sample"] = stale
        page._apis["sample"] = object()
        page._failed["sample"] = "old failure"
        plugin = {"id": "sample", "name": "Sample", "version": "0.2.0"}

        with patch("ui.more_functions_page.QFileDialog.getOpenFileName", return_value=("sample.bwplugin", "")), \
             patch("ui.more_functions_page.inspect_archive", return_value={**plugin, "description": ""}), \
             patch("ui.more_functions_page.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.window, "_remember_dialog_path"), \
             patch.object(page.manager, "install", return_value=plugin), \
             patch.object(page.manager, "list_installed", return_value=[plugin]):
            page._import()

        self.assertNotIn("sample", page.pages)
        self.assertNotIn("sample", page._apis)
        self.assertNotIn("sample", page._failed)
        self.assertEqual(page.workspace.indexOf(stale), -1)

    def test_cancelled_plugin_import_does_not_change_remembered_directory(self):
        page = self.window.more_functions_page
        with patch.object(self.window, "_dialog_directory", return_value="remembered") as directory, \
             patch.object(self.window, "_remember_dialog_path") as remember, \
             patch("ui.more_functions_page.QFileDialog.getOpenFileName", return_value=("", "")) as dialog:
            page._import()
        directory.assert_called_once_with("plugin_import_dir")
        self.assertEqual(dialog.call_args.args[2], "remembered")
        remember.assert_not_called()

    def test_selection_plugin_requires_loaded_rectangular_safe_selection(self):
        page = self.window.more_functions_page
        plugin = {"id": "sample", "name": "AI建筑", "version": "0.3.0", "requires_selection": True}
        with patch.object(page.manager, "create_page", side_effect=lambda plugin_id, api, parent: QWidget(parent)), \
             patch("ui.more_functions_page.QMessageBox.information") as information:
            page._open_plugin(plugin)
            information.assert_called_once()
            self.assertNotIn("sample", page.pages)

            information.reset_mock()
            root = Path(self.temp.name)
            info = SimpleNamespace(safe_operation_mode=True, original_path=root / "original", world_path=root / "copy")
            self.window.session = SimpleNamespace(is_open=True, info=info)
            self.window.map_view.map_bounds = (-2, -2, 2, 2)
            self.window.map_view.selected = {(-1, -1), (-1, 0), (0, -1)}
            page._open_plugin(plugin)
            information.assert_called_once()
            self.assertNotIn("sample", page.pages)

            information.reset_mock()
            self.window.map_view.selected.add((0, 0))
            page._open_plugin(plugin)
            information.assert_not_called()
            self.assertIn("sample", page.pages)

    def test_clip_action_is_injected_and_busy_plugin_cannot_be_uninstalled(self):
        page = self.window.more_functions_page
        plugin = {"id": "sample", "name": "AI建筑", "version": "0.3.0", "clip_action": "AI建筑"}
        with patch.object(page.manager, "list_installed", return_value=[plugin]):
            page.refresh()
        self.assertFalse(self.window.plugin_actions_group.isHidden())
        self.assertTrue(self.window.chunk_more_button.isHidden())
        self.assertEqual(self.window.plugin_actions_layout.itemAt(0).widget().text(), "AI建筑")

        content = QWidget()
        content.is_busy = lambda: True
        page._contents["sample"] = content
        with patch("ui.more_functions_page.QFileDialog.getOpenFileName") as dialog, \
             patch("ui.more_functions_page.QMessageBox.information") as information:
            page._import()
        dialog.assert_not_called()
        information.assert_called_once()

        with patch.object(page.manager, "uninstall") as uninstall, \
             patch("ui.more_functions_page.QMessageBox.information") as information:
            page._uninstall(plugin)
        uninstall.assert_not_called()
        information.assert_called_once()


if __name__ == "__main__":
    unittest.main()
