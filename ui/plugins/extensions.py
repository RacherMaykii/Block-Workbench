"""Host-owned entry points. Only user-assigned, non-conflicting shortcuts are activated."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QKeySequenceEdit, QLineEdit, QMenu, QMessageBox, QPushButton, QToolButton, QVBoxLayout

from .center import button, icon_for


class ExtensionMixin:
    def extend_menu(self, menu, location):
        for p, action in self.contributions(self.center.plugins.values(), location):
            item = menu.addAction(icon_for(p), action["title"])
            item.setEnabled(not self.reason(p, action) or self.explain_on_click(p, action))
            item.triggered.connect(lambda checked=False, p=p, a=action: self._open_plugin(p, action=a))

    def register_extensions(self, installed):
        host = self.host
        if not hasattr(self, "extension_slots"):
            self.extension_slots = {}
            for index, location in ((0, "archive.sidebar"), (2, "map_art.sidebar"),
                                    (3, "player.sidebar"), (4, "world_tools.sidebar")):
                parent = host.side_stack.widget(index).widget().layout()
                slot = QVBoxLayout()
                # Keep the world tools safety note below all tool buttons.
                offset = 3 if location == "world_tools.sidebar" else 1
                parent.insertLayout(parent.count() - offset, slot)
                self.extension_slots[location] = slot
            self.extension_slots["chunk.toolbar"] = host.plugin_toolbar
            self.status_menu = QToolButton()
            self.status_menu.setObjectName("subModuleButton")
            self.status_menu.setText("插件操作")
            self.status_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            self.status_menu.setMenu(QMenu(self.status_menu))
            host.statusBar().addPermanentWidget(self.status_menu)
            self.bindings = []
        for location, slot in self.extension_slots.items():
            self._clear_layout(slot)
            for p, action in self.contributions(installed, location):
                item = QPushButton(action["title"])
                item.setObjectName("subModuleButton" if location == "world_tools.sidebar" else "panelButton")
                item.setIcon(QIcon(str(Path(p["path"]) / action["icon"])) if action.get("icon") else icon_for(p))
                item.clicked.connect(lambda checked=False, p=p, a=action: self._open_plugin(p, action=a))
                if location == "chunk.toolbar":
                    item.setAccessibleName(action["title"])
                    item.setText("")
                    item.setFixedWidth(44)
                slot.addWidget(item)
                self.shortcuts.append((item, p, action))
        menu = self.status_menu.menu()
        menu.clear()
        for p, action in self.contributions(installed, "status_bar"):
            item = menu.addAction(icon_for(p), action["title"])
            item.triggered.connect(lambda checked=False, p=p, a=action: self._open_plugin(p, action=a))
            self.shortcuts.append((item, p, action))
        self.status_menu.setVisible(not menu.isEmpty())
        for binding in self.bindings:
            binding.setEnabled(False)
            binding.deleteLater()
        self.bindings.clear()
        for p in installed:
            key = self.prefs.get(p["id"]).get("shortcut")
            if not key or not self.prefs.enabled(p["id"]) or self.conflict(key, p["id"], installed):
                continue
            binding = QShortcut(QKeySequence(key), host)
            binding.activated.connect(lambda p=p: self._open_plugin(p))
            self.bindings.append(binding)
            self.shortcuts.append((binding, p, None))

    def conflict(self, key, pid, installed):
        seq = QKeySequence(key)
        if seq in (QKeySequence("Ctrl+0"), QKeySequence("Ctrl+Shift+S")):
            return True
        if seq.count() != 1 or not seq[0].keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            return True
        if any(p["id"] != pid and self.prefs.get(p["id"]).get("shortcut") == key for p in installed):
            return True
        if any(seq in QKeySequence.keyBindings(k) for k in QKeySequence.StandardKey):
            return True
        if any(seq in a.shortcuts() for a in self.host.findChildren(QAction)):
            return True
        return any(s.isEnabled() and s not in self.bindings and s.key() == seq for s in self.host.findChildren(QShortcut))

    def shortcut_editor(self, layout, p):
        pid = p["id"]
        row = QHBoxLayout()
        edit = QKeySequenceEdit(QKeySequence(self.prefs.get(pid).get("shortcut", "")))
        edit.setClearButtonEnabled(True)
        field = edit.findChild(QLineEdit)
        if field is not None:
            field.setPlaceholderText("按下 Ctrl 或 Alt 组合键")
        edit.setMaximumSequenceLength(1)
        row.addWidget(edit)

        def apply():
            key = edit.keySequence().toString()
            if key and self.conflict(key, pid, self.center.plugins.values()):
                QMessageBox.warning(edit, "快捷键不可用", "请选择未占用的 Ctrl 或 Alt 组合键。")
                return
            self.change(pid, shortcut=key)

        row.addWidget(button("设置启动快捷键", apply))
        layout.addLayout(row)
