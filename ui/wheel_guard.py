"""Keep wheel scrolling from silently changing form values throughout the app."""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QApplication, QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox,
    QComboBox, QScrollBar, QTabBar, QWidget,
)


class FormWheelGuard(QObject):
    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.Wheel or not isinstance(watched, QWidget):
            return False
        control = watched
        while control is not None:
            is_form = isinstance(control, (QAbstractSpinBox, QComboBox, QTabBar))
            is_form |= isinstance(control, QAbstractSlider) and not isinstance(control, QScrollBar)
            if is_form:
                self._scroll_container(control, event)
                return True
            if isinstance(control, QAbstractScrollArea):
                break  # Lists, combo popup lists and preview canvases retain scrolling.
            control = control.parentWidget()
        return False

    @staticmethod
    def _scroll_container(control, event):
        parent = control.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            viewport = parent.viewport()
            forwarded = QWheelEvent(
                viewport.mapFromGlobal(event.globalPosition().toPoint()), event.globalPosition(),
                event.pixelDelta(), event.angleDelta(), event.buttons(), event.modifiers(),
                event.phase(), event.inverted(), event.source(), event.pointingDevice(),
            )
            QApplication.sendEvent(viewport, forwarded)
        event.accept()


def install_form_wheel_guard():
    app = QApplication.instance()
    if app is not None and not hasattr(app, "_form_wheel_guard"):
        app._form_wheel_guard = FormWheelGuard(app)
        app.installEventFilter(app._form_wheel_guard)
