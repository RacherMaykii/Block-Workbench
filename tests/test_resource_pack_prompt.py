import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QMessageBox, QPushButton, QWidget

from core import settings
from ui.plugins.host_api import DesktopPluginAPI
from ui.resource_pack_panel import ResourcePackPanel


class PromptHost(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = settings.AppSettings()
        self.settings_index = 6
        self.settings_center_stack = SimpleNamespace(indexOf=Mock(return_value=6))
        self.switch_module = Mock()
        self.switch_settings_page = Mock()

    def _group(self, title):
        return QFrame()

    def _section_note(self, text):
        return QLabel(text)

    def _action_button(self, text, callback):
        button = QPushButton(text)
        button.clicked.connect(callback)
        return button


class ResourcePackPromptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for obj, field, value in (
            (settings, "SETTINGS_FILE", self.root / "settings.json"),
            (settings, "ensure_app_dirs", Mock()),
        ):
            mock = patch.object(obj, field, value)
            mock.start()
            self.addCleanup(mock.stop)
        for path, value in (
            ("ui.resource_pack_panel.PACK_ID", "none"),
            ("ui.resource_pack_panel.packs.installed", Mock(return_value={})),
        ):
            mock = patch(path, value)
            mock.start()
            self.addCleanup(mock.stop)
        self.host = PromptHost()
        self.panel = ResourcePackPanel(self.host)
        self.panel.setParent(self.host)
        self.panel.start = Mock()
        self.addCleanup(self.host.deleteLater)

    def choose(self, label, never=False):
        def click(box):
            box.checkBox().setChecked(never)
            next(b for b in box.buttons() if b.text() == label).click()
        with patch.object(QMessageBox, "exec", click):
            return self.panel.prompt_if_needed()

    def test_skip_only_once_and_no_download(self):
        self.assertTrue(self.choose("暂时跳过"))
        with patch.object(QMessageBox, "exec", side_effect=AssertionError):
            self.assertTrue(self.panel.prompt_if_needed())
        self.assertTrue(settings.load_settings().resource_pack_reminders)
        self.panel.start.assert_not_called()
        self.host.switch_module.assert_not_called()

    def test_opt_out_persists_and_can_be_reenabled(self):
        self.assertTrue(self.choose("暂时跳过", never=True))
        self.assertFalse(settings.load_settings().resource_pack_reminders)
        self.panel.prompted = False
        with patch.object(QMessageBox, "exec", side_effect=AssertionError):
            self.assertTrue(self.panel.prompt_if_needed())
        self.panel.reminders.click()
        self.assertTrue(settings.load_settings().resource_pack_reminders)

    def test_download_and_settings_are_distinct(self):
        self.assertFalse(self.choose("前往资源包设置"))
        self.host.switch_module.assert_called_with(self.host.settings_index)
        self.host.switch_settings_page.assert_called_with(6)
        self.panel.start.assert_not_called()
        self.panel.prompted = False
        self.assertFalse(self.choose("下载并安装"))
        self.panel.start.assert_called_once_with(None)

    def test_no_prompt_for_active_pending_or_installing_pack(self):
        with patch.object(QMessageBox, "exec", side_effect=AssertionError):
            with patch("ui.resource_pack_panel.PACK_ID", "local"):
                self.assertTrue(self.panel.prompt_if_needed())
            with patch("ui.resource_pack_panel.packs.installed", return_value={"id": "pending"}):
                self.assertTrue(self.panel.prompt_if_needed())
            self.panel.job = Mock()
            self.assertTrue(self.panel.prompt_if_needed())
            self.assertFalse(self.panel.prompted)

    def test_both_plugin_apis_share_one_material_notification(self):
        notify = Mock()
        api = DesktopPluginAPI(self.root, on_missing_material=notify)
        api._material_resolver.get = Mock(return_value={"missing": False})
        state = {"name": "minecraft:stone", "states": {}, "version": 0}
        self.assertFalse(api.get_block_material(state)["missing"])
        notify.assert_not_called()
        api._material_resolver.get.return_value = {"missing": True}
        with ThreadPoolExecutor(4) as pool:
            jobs = [pool.submit(method, state) for method in [api.get_block_material, api.blocks.material] * 50]
            self.assertTrue(all(job.result()["missing"] for job in jobs))
        notify.assert_called_once_with()
