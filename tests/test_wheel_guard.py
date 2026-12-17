import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QScrollArea, QSlider, QSpinBox, QVBoxLayout, QWidget

from ui.wheel_guard import install_form_wheel_guard


class WheelGuardTests(unittest.TestCase):
    def test_focused_values_do_not_change_but_form_still_scrolls(self):
        app = QApplication.instance() or QApplication([])
        install_form_wheel_guard()
        area = QScrollArea()
        content = QWidget()
        layout = QVBoxLayout(content)
        combo, spin, slider = QComboBox(), QSpinBox(), QSlider(Qt.Orientation.Horizontal)
        combo.addItems(["first", "second", "third"])
        combo.setCurrentIndex(1)
        spin.setValue(50)
        slider.setValue(50)
        for widget in (combo, spin, slider):
            layout.addWidget(widget)
        content.setMinimumHeight(1200)
        area.setWidget(content)
        area.resize(300, 250)
        area.show()
        app.processEvents()
        try:
            for widget in (combo, spin, spin.lineEdit(), slider):
                widget.setFocus()
                area.verticalScrollBar().setValue(0)
                event = QWheelEvent(
                    QPointF(5, 5), QPointF(widget.mapToGlobal(QPoint(5, 5))),
                    QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
                )
                QApplication.sendEvent(widget, event)
                self.assertEqual(combo.currentIndex(), 1)
                self.assertEqual(spin.value(), 50)
                self.assertEqual(slider.value(), 50)
                self.assertGreater(area.verticalScrollBar().value(), 0)
        finally:
            area.close()
