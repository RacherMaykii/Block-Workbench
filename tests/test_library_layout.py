import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QListView, QListWidget

from ui.chunk_actions import ChunkActionsMixin


class LibraryLayoutTests(unittest.TestCase):
    def test_scrollbar_does_not_change_row_height(self):
        app = QApplication.instance() or QApplication(["library-test"])
        host = ChunkActionsMixin()
        view = host.library_list = QListWidget()
        self.addCleanup(view.close)
        view.setViewMode(QListView.ViewMode.IconMode)
        view.setResizeMode(QListView.ResizeMode.Adjust)
        view.setMovement(QListView.Movement.Static)
        view.resize(258, 800)
        view.addItems(["one", "two", "three", "four"])
        view.setCurrentRow(2)
        view.show()
        app.processEvents()
        host.update_library_icon_size()
        app.processEvents()
        grid = view.gridSize()
        full_height = grid.height() * view.count()
        frame_height = view.height() - view.maximumViewportSize().height()

        for offset in (-1, 0, -1):
            view.resize(258, frame_height + full_height + offset)
            for _ in range(4):
                app.processEvents()
                host.update_library_icon_size()
                self.assertEqual(view.gridSize(), grid)
            self.assertEqual(view.verticalScrollBar().isVisible(), offset < 0)
            self.assertFalse(view.horizontalScrollBar().isVisible())
            self.assertEqual(view.currentRow(), 2)
