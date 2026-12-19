"""Integrate the Windows caption with the workbench navigation on recent Qt."""
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFrame, QGridLayout, QHBoxLayout, QSizePolicy, QToolButton


class WindowControls(QFrame):
    """One navigation slot: close on top, minimize and maximize below."""

    def __init__(self, host, reference):
        super().__init__()
        self.host = host
        self.setObjectName("windowControls")
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(4)
        for i in (0, 1):
            grid.setColumnStretch(i, 1)
            grid.setRowStretch(i, 1)

        def control(name, glyph, label, action):
            button = QToolButton()
            button.setObjectName(name)
            button.setText(glyph)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
            button.clicked.connect(action)
            return button

        # Windows' Segoe MDL2 Assets caption glyphs follow the system DPI.
        self.close_button = control("windowClose", "\ue8bb", "关闭", host.close)
        self.minimize_button = control("windowMinimize", "\ue921", "最小化", host.showMinimized)
        self.maximize_button = control("windowMaximize", "", "", self.toggle_maximized)
        grid.addWidget(self.close_button, 0, 0, 1, 2)
        grid.addWidget(self.minimize_button, 1, 0)
        grid.addWidget(self.maximize_button, 1, 1)
        self.update_maximize()
        self.setFixedSize(reference.sizeHint())
        reference.installEventFilter(self)
        host.installEventFilter(self)

    def toggle_maximized(self):
        if self.host.isMaximized():
            self.host.showNormal()
        else:
            self.host.showMaximized()

    def update_maximize(self):
        maximized = self.host.isMaximized()
        label = "还原" if maximized else "最大化"
        self.maximize_button.setText("\ue923" if maximized else "\ue922")
        self.maximize_button.setToolTip(label)
        self.maximize_button.setAccessibleName(label)

    def eventFilter(self, watched, event):
        if watched is self.host:
            if event.type() == QEvent.Type.WindowStateChange:
                self.update_maximize()
        elif event.type() == QEvent.Type.Resize:
            self.setFixedSize(event.size())
        return False


class AppHeader(QFrame):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName("appHeader")
        flags = Qt.WindowType
        self.integrated = (QApplication.platformName() == "windows"
                           and hasattr(flags, "ExpandedClientAreaHint")
                           and hasattr(flags, "NoTitleBarBackgroundHint"))
        if self.integrated:
            host.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
            host.setWindowFlags(flags.Window | flags.CustomizeWindowHint | flags.WindowSystemMenuHint
                                | flags.ExpandedClientAreaHint | flags.NoTitleBarBackgroundHint)
            # A customized caption without WindowCloseButtonHint can disable SC_CLOSE.
            self.close_key = QShortcut(QKeySequence("Alt+F4"), host)
            self.close_key.activated.connect(host.close)
        self.row = QHBoxLayout(self)
        self.row.setSpacing(12)
        self.row.setContentsMargins(14, 10, 14, 8)
        self.controls = None
        self._layout_state = None

    def prepare_caption(self):
        if not self.integrated:
            return
        self.controls = WindowControls(self.host, self.host.module_buttons[-1])
        self.row.addWidget(self.controls, 0, Qt.AlignmentFlag.AlignVCenter)
        self._layout_state = None
        self.sync()

    def sync(self):
        host = self.host
        width = host.width() - self.row.contentsMargins().right()
        compact = width < (1100 if self.integrated else 1010)
        state = (compact, host._workspace)
        if state == self._layout_state:
            return
        self._layout_state = state
        if self.property("compact") != compact:
            self.setProperty("compact", compact)
            for button in host.module_buttons:
                host._refresh_widget_style(button)
        show_title = not host._workspace and not compact
        host.brand.setVisible(show_title)
        host.brand_icon.show()
        if hasattr(host, "more_functions_page"):
            host.more_functions_page.layout_pins()

    def mousePressEvent(self, event):
        if self.integrated and event.button() == Qt.MouseButton.LeftButton:
            if self.host.windowHandle().startSystemMove():
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.integrated and event.button() == Qt.MouseButton.LeftButton:
            self.controls.toggle_maximized()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
