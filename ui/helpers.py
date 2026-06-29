from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QThread
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QSizePolicy


def create_group(title: str) -> QFrame:
    group = QFrame()
    group.setObjectName("panelGroup")
    group.setProperty("title", title)
    group.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return group


def create_section_note(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("mutedText")
    label.setWordWrap(True)
    return label


def create_separator() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFrameShadow(QFrame.Shadow.Plain)
    line.setObjectName("sectionSeparator")
    return line


def create_action_button(
    text: str,
    slot,
    click_wrapper: Callable[[QPushButton, Callable], None],
    event_filter_obj: QObject | None = None,
    *,
    primary: bool = False,
) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("primaryButton" if primary else "panelButton")
    button.clicked.connect(
        lambda _checked=False, target=button, action=slot: click_wrapper(target, action)
    )
    if event_filter_obj is not None:
        button.installEventFilter(event_filter_obj)
    return button


def apply_soft_disabled_state(
    button: QPushButton,
    available: bool,
    reason: str,
    refresh_style: Callable[[QPushButton], None],
    event_filter_obj: QObject | None = None,
) -> None:
    # Keep the button clickable so the UI can explain why the action is unavailable.
    button.setEnabled(True)
    button.setProperty("softDisabled", "true" if not available else "false")
    button.setProperty("disabledReason", "" if available else reason)
    button.setToolTip("" if available else reason)
    if available:
        button.setStyleSheet("")
    else:
        button.setStyleSheet(
            "background: #eef2f3; border-color: #d8e0e3; "
            "color: #9aa7ad; font-weight: 400;"
        )
    if event_filter_obj is not None and not button.property("softDisableFilterInstalled"):
        button.installEventFilter(event_filter_obj)
        button.setProperty("softDisableFilterInstalled", True)
    refresh_style(button)


def thread_is_running(thread: QThread | None) -> bool:
    if thread is None:
        return False
    try:
        return thread.isRunning()
    except RuntimeError:
        return False
