import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QWidget
from PySide6.QtCore import QTimer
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
            with patch.object(QMessageBox, "exec", autospec=True) as popup:
                page._open_plugin(plugin)
            popup.assert_called_once()
            self.assertNotIn("sample", page.pages)

            information.reset_mock()
            self.window.map_view.selected.add((0, 0))
            page._open_plugin(plugin)
            information.assert_not_called()
            self.assertIn("sample", page.pages)

    def test_mcp_select_all_only_available_without_selection(self):
        from core.mcp_contract import SELECTION_SCOPES
        w = self.window
        panel, page = w.mcp_panel, w.more_functions_page
        building = dict(id="build_workspace", name="AI建筑", version="1.0.0",
                        requires={"selection": True}, contributes={"mcp":["read","request"]})
        with patch.object(page.manager, "list_installed", return_value=[building]), patch.object(
                panel.bridge, "client", object()):
            page.refresh()
            panel.mode.button(1).click()
            panel.select_all.click()
            for scope in SELECTION_SCOPES:
                self.assertFalse(panel.checks[scope].isEnabled(), scope)
                self.assertFalse(panel.checks[scope].isChecked(), scope)
            for scope in ("world","scores","score_write","map","art_read","art_write","areas",
                          "players","inventory_write","level_write","library_read","library_write"):
                self.assertTrue(panel.checks[scope].isChecked(), scope)
            self.assertFalse(panel.build_preset.isEnabled())
            self.assertFalse(panel.selected_plugins())
            w.map_view.map_bounds = (0,0,1,1)
            w.map_view.selected = {(0,0)}
            w.map_view.selectionChanged.emit(1)
            self.assertTrue(panel.build_preset.isEnabled())
            self.assertTrue(panel.checks["blocks"].isEnabled())
            self.assertFalse(panel.checks["blocks"].isChecked())
            panel.select_all.click()
            self.assertTrue(panel.checks["blocks"].isChecked())
            self.assertTrue(panel.selected_plugins())
            w.map_view.selected.clear()
            w.map_view.selectionChanged.emit(0)
            self.assertFalse(panel.selected_plugins())
            self.assertFalse(panel.checks["blocks"].isChecked())
            self.assertTrue(panel.checks["scores"].isChecked())

    def test_mcp_permissions_before_open_and_after_disable(self):
        from PySide6.QtWidgets import QCheckBox, QDialog
        w = self.window
        page, panel = w.more_functions_page, w.mcp_panel
        tools = panel.bridge.tools
        p = dict(id="sample", name="AI建筑", version="1.0.0", schema_version=2,
                 contributes={"mcp":["read","image","request"]})
        with patch.object(page.manager,"list_installed",return_value=[p]), patch.object(
                page.manager,"create_page",return_value=QWidget()) as factory:
            page.refresh()
            slot, = tools.plugins()
            self.assertFalse(tools.grant)
            self.assertFalse(page.pages)
            self.assertIn("可配置 1",panel.plugin_count.text())
            def check(dialog):
                for cb in dialog.findChildren(QCheckBox):
                    if cb.isEnabled():
                        cb.click()
                return QDialog.DialogCode.Accepted
            with patch.object(QDialog,"exec",check):
                panel.plugin_button.click()
            kinds = {"read","image","request"}
            self.assertEqual(panel.selected_plugins(),{slot:kinds})
            factory.assert_not_called()
            self.assertFalse(tools.grant)
            with patch.object(tools,"session",return_value=("test","main")), patch.object(
                    tools,"context",return_value=(("test","main"),0)):
                tools.authorize(["plugins"],permissions=panel.selected_plugins())
                self.assertEqual(tools.request("list_plugin_tools",{})["tools"],[])
                page._open_plugin(p)
                self.assertIs(page._apis["sample"].mcp,slot)
                self.assertTrue(tools.permitted(slot,"request"))
                page.toggle(p,False)
                self.assertEqual(list(tools.plugins()),[])
                self.assertFalse(tools.grant)
            page.toggle(p,True)
            new, = tools.plugins()
            self.assertIsNot(slot,new)
            self.assertEqual(panel.plugin_choices[new],kinds)
            self.assertFalse(tools.permitted(new,"request"))
            p["version"] = "1.0.1"
            page.refresh()
            self.assertFalse(panel.selected_plugins())

    def test_selection_entry_explains_and_only_clears_on_request(self):
        w = self.window
        page, view = w.more_functions_page, w.map_view
        p = dict(id="sample", name="AI建筑", version="0.70.0", schema_version=2,
                 requires={"selection":True}, contributes={"actions":[
                     dict(id="clip", title="AI建筑", location="chunk.sidebar"),
                     dict(id="context", title="AI建筑", location="chunk.context_menu")]})
        with patch.object(page.manager,"list_installed",return_value=[p]):
            page.refresh()
        button = w.plugin_actions_layout.itemAt(0).widget()
        self.assertTrue(button.isEnabled())
        with patch.object(QMessageBox,"information") as popup:
            button.click()
            self.assertIn("存档",popup.call_args.args[2])
        root = Path(self.temp.name)
        info = SimpleNamespace(safe_operation_mode=True, original_path=root/"original", world_path=root/"copy")
        w.session = SimpleNamespace(is_open=True, info=info)
        view.map_bounds = (-3,-3,3,3)
        page.update_availability()
        with patch.object(QMessageBox,"information") as popup:
            button.click()
            self.assertIn("框选",popup.call_args.args[2])
        view.selected = {(-1,-1),(0,-1),(0,0)}
        page.update_availability()
        msg = []
        def choose(i):
            box = self.app.activeModalWidget()
            msg.append(box.text())
            if i == 0:
                box.defaultButton().click()
            else:
                next(b for b in box.buttons() if "重新框选" in b.text()).click()
        QTimer.singleShot(0,lambda:choose(0))
        button.click()
        self.assertIn("缺少 1 个",msg[-1])
        self.assertEqual(len(view.selected),3)
        view.selected.add((-30,7))
        page.update_availability()
        self.assertTrue(button.isEnabled())
        menu = QMenu(w)
        page.extend_menu(menu,"chunk.context_menu")
        self.assertTrue(menu.actions()[0].isEnabled())
        with patch.object(page,"request_selection") as navigate, patch.object(w,"update_actions"):
            QTimer.singleShot(0,lambda:choose(1))
            menu.actions()[0].trigger()
            navigate.assert_called_once()
        self.assertIn("(-30, 7)",msg[-1])
        self.assertFalse(view.selected)
        self.assertNotIn("sample",page.pages)
        page._failed["sample"]="broken"
        page.update_availability()
        self.assertFalse(button.isEnabled())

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
