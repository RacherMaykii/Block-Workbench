import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import delete

from core import settings, world_changes
from ui.host_tasks import run_io
from ui.session_actions import SessionActions


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.host = SessionActions()
        self.host.settings = settings.AppSettings()
        self.host._area_pending = set()
        self.host.session = SimpleNamespace(info=SimpleNamespace(
            safe_operation_mode=True, original_path=self.path, world_path=self.path))
        self.host._saved_revision = world_changes.revision(self.path)

    def test_separate_draft_and_db_states(self):
        self.host._score_pending = True
        self.host._area_pending.add(2)
        self.assertFalse(self.host.unsaved_world())
        self.assertEqual(self.host.check_page_edits(), ["计分板", "常加载区域"])
        world_changes.changed(self.path)
        self.assertTrue(self.host.unsaved_world())
        self.host.session.info.safe_operation_mode = False
        self.assertFalse(self.host.unsaved_world())
        self.assertIn("直接", self.host.write_notice())

    def test_global_save_does_not_silently_skip_drafts(self):
        self.host._score_pending = True
        self.host.content_busy = self.host._plugin_tasks_pending = lambda: False
        self.host.session.save_to_original = Mock()
        with patch("ui.session_actions.QApplication.focusWidget", return_value=None), \
             patch("ui.session_actions.QMessageBox.information") as explain:
            self.assertFalse(self.host.save_world())
            explain.assert_called_once()
            self.host.session.save_to_original.assert_not_called()

    def test_recent_mru_layout_and_preferences(self):
        with patch.object(settings, "SETTINGS_FILE", self.path / "settings.json"), \
             patch.object(settings, "ensure_app_dirs"):
            self.host.settings.sidebar_widths = [294, 322]
            self.host.settings.sidebar_hidden = [False, True]
            self.host.settings.developer_tools = True
            for i in range(10):
                self.host.remember_world(self.path / str(i))
            self.host.remember_world(self.path / "6")
            restored = settings.load_settings()
            self.assertEqual(len(set(restored.recent_worlds)), 8)
            self.assertEqual(Path(restored.recent_worlds[0]).name, "6")
            self.assertEqual(restored.sidebar_widths, [294, 322])
            self.assertEqual(restored.sidebar_hidden, [False, True])
            self.assertTrue(restored.developer_tools)

    def test_io_runs_off_gui_thread_and_releases_busy_on_failure(self):
        parent = QWidget()
        self.addCleanup(delete, parent)
        gui_thread = QThread.currentThread()
        self.assertTrue(run_io(parent, "读取", lambda: QThread.currentThread() != gui_thread))
        with self.assertRaisesRegex(OSError, "disk"):
            run_io(parent, "保存", Mock(side_effect=OSError("disk")))
        self.assertFalse(parent._io_busy)
