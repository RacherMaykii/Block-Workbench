import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt, QThreadPool, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu
from shiboken6 import delete

from ui.recent_worlds import RecentWorlds


class RecentWorldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.world = self.root / "WorldA"
        (self.world / "db").mkdir(parents=True)
        (self.world / "level.dat").write_bytes(b"unchanged")
        (self.world / "levelname.txt").write_text("Test Save", encoding="utf-8")
        self.lost = self.root / "missing"
        self.host = Mock()
        self.host.settings = SimpleNamespace(recent_worlds=[str(self.lost), str(self.world)])
        self.host.content_busy.return_value = False
        self.panel = RecentWorlds(self.host)
        self.addCleanup(delete, self.panel)
        self.panel.resize(940, 350)
        self.panel.show()
        self.settle()
        self.view = self.panel.list

    def settle(self):
        self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
        self.app.processEvents()
        QTest.qWait(40)

    def test_direct_double_click_and_enter(self):
        row = self.view.itemWidget(self.view.item(1))
        QTest.mouseDClick(row, Qt.MouseButton.LeftButton, pos=QPoint(30, 30))
        self.host.open_session_only.assert_called_once_with(self.world)
        self.host.open_session_only.reset_mock()
        QTest.keyClick(self.view, Qt.Key.Key_Return)
        self.host.open_session_only.assert_called_once_with(self.world)
        self.host.open_session_only.reset_mock()
        self.host.content_busy.return_value = True
        row.open_button.click()
        self.host.open_session_only.assert_not_called()

    def test_resize_filter_and_open(self):
        self.panel.resize(620, 330)
        self.settle()
        row = self.view.itemWidget(self.view.item(1))
        self.assertLess(row.open_button.geometry().right(), self.view.viewport().width())
        self.panel.search.setText("test SAVE")
        self.assertTrue(self.view.item(0).isHidden())
        self.assertFalse(self.view.item(1).isHidden())
        QTest.keyClick(self.panel.search, Qt.Key.Key_Return)
        self.host.open_session_only.assert_called_once_with(self.world)
        self.panel.search.setText("absent")
        self.assertTrue(self.panel.empty.isVisible())
        self.panel.empty.click()
        self.assertTrue(self.view.isVisible())

    def test_relink_deduplicates_and_remove_only_forgets(self):
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.world)):
            self.view.itemWidget(self.view.item(0)).open_button.click()
        self.settle()
        self.assertEqual(self.host.settings.recent_worlds, [str(self.world)])
        self.assertEqual(self.view.count(), 1)
        def select_remove():
            menu = self.app.activePopupWidget()
            if isinstance(menu, QMenu):
                menu.setActiveAction(menu.actions()[-1])
                QTest.keyClick(menu, Qt.Key.Key_Return)

        QTimer.singleShot(30, select_remove)
        self.panel.menu(str(self.world), QPoint())
        self.assertFalse(self.host.settings.recent_worlds)
        self.assertEqual((self.world / "level.dat").read_bytes(), b"unchanged")
        self.assertTrue((self.world / "db").is_dir())
        self.assertEqual(self.host.persist_workspace.call_count, 2)
