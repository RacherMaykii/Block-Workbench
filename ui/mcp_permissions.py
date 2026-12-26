"""Plugin permission defaults and connection-specific choices."""
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QMessageBox,
                               QScrollArea, QVBoxLayout, QWidget)

LABELS = {"read":"数据","image":"图片","task":"分析任务","request":"提交草稿与进度","template":"方块模板",
          "prepare":"启动并共享建筑选区"}


def capabilities(plugin):
    kinds = set(getattr(plugin, "declared", ()))
    if plugin.plugin_id == "build_workspace" and {"read","request"} <= kinds:
        kinds.add("prepare")
    kinds.update(spec["kind"] for spec in plugin.extensions.values())
    if plugin.entries.keys() - plugin.writers.keys():
        kinds.add("read")
    if plugin.writers:
        kinds.add("template")
    return kinds


def save_defaults(panel, choices):
    active = set(panel.bridge.tools.plugins())
    if not choices.keys() <= active:
        raise ValueError("插件已变更，请重新选择。")
    for plugin, kinds in choices.items():
        if hasattr(plugin, "declared"):
            defaults = (kinds & plugin.declared) - {"template"}
            if defaults != plugin.defaults:
                panel.host.more_functions_page.prefs.update(
                    plugin.plugin_id, mcp_version=plugin.identity[0], mcp_selection=sorted(defaults))
                plugin.defaults = defaults


def choose(panel, previous):
    dialog = QDialog(panel)
    dialog.setWindowTitle("插件 MCP 权限")
    layout = QVBoxLayout(dialog)
    tip = QLabel("启用后即可配置已声明权限的插件。勾选项可记住，连接仍需授权，数据需由插件共享。\n"
                 "提交权限允许客户端向插件发送草稿、修订和交付信息，不允许确认或写入地图。\n"
                 "分析任务运行插件提供的代码，请只授权可信插件。方块模板需要写入模式。")
    tip.setWordWrap(True)
    layout.addWidget(tip)
    area = QScrollArea()
    area.setWidgetResizable(True)
    body = QWidget()
    body.setObjectName("settingsBody")
    grid = QGridLayout(body)
    rows = {}
    for plugin in panel.bridge.tools.plugins():
        if not capabilities(plugin):
            continue
        kinds = panel.available_kinds(plugin)
        i = len(rows)
        controls = rows[plugin] = {}
        label = QLabel(getattr(plugin, "display_name", plugin.plugin_id))
        label.setToolTip(plugin.plugin_id)
        if not kinds and getattr(plugin, "requires_selection", False):
            label.setText(label.text() + "（需要选区）")
        label.setTextFormat(Qt.TextFormat.PlainText)
        grid.addWidget(label,i,0)
        for col,(kind,text) in enumerate(LABELS.items(),1):
            cb = controls[kind] = QCheckBox(text)
            cb.setEnabled(kind in kinds)
            cb.setChecked(cb.isEnabled() and kind in previous.get(plugin, getattr(plugin,"defaults",())))
            grid.addWidget(cb,i,col)
        def toggle(on, checks=controls, available=kinds):
            for name in ("task","image","request","prepare"):
                checks[name].setEnabled(on and name in available)
                if not on:
                    checks[name].setChecked(False)
        controls["read"].toggled.connect(toggle)
        toggle(controls["read"].isChecked())
    if not rows:
        grid.addWidget(QLabel("暂无可配置的插件。请在插件中心启用支持 MCP 的插件。"),0,0)
    grid.setRowStretch(grid.rowCount(),1)
    area.setWidget(body)
    layout.addWidget(area)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确定")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.resize(740,340)
    accepted = dialog.exec()
    dialog.deleteLater()
    if accepted:
        return {p:{k for k,cb in row.items() if cb.isChecked()} for p,row in rows.items()}


class PermissionControls:
    """Configure plugin choices and presets for the current connection."""

    def available_kinds(self, plugin):
        kinds = capabilities(plugin)
        if not self.bridge.tools.has_selection():
            if getattr(plugin, "requires_selection", False):
                return set()
            kinds -= {"prepare", "template"}
        if self.mode.checkedId() == 0:
            kinds.discard("template")
        return kinds

    def change_permissions(self):
        self.bridge.revoke(keep_suspended=True)

    def select_build_draft(self):
        plugin = next((p for p in self.bridge.tools.plugins() if "prepare" in self.available_kinds(p)), None)
        if not plugin:
            return
        self.change_permissions()
        self.mode.button(0).setChecked(True)
        self.mode_changed(0)
        self.plugin_choices = {p:set() for p in self.bridge.tools.plugins()}
        self.plugin_choices[plugin] = {"read","image","request","prepare"} & capabilities(plugin)
        for key, check in self.checks.items():
            with QSignalBlocker(check):
                check.setChecked(key in {"selection","blocks","map","plugins"})
        self.sync()

    def select_scopes(self, on):
        previous = self.selected_plugins()
        changed = False
        self.plugin_choices = {p:set() for p in self.bridge.tools.plugins()}
        if on:
            for plugin in self.bridge.tools.plugins():
                kinds = self.available_kinds(plugin)
                if kinds:
                    self.plugin_choices[plugin] = kinds
        for key,check in self.checks.items():
            allowed = on and check.isEnabled()
            if key in ("plugins","plugin_edits"):
                kind = "read" if key=="plugins" else "template"
                allowed = allowed and any(kind in kinds for kinds in self.plugin_choices.values())
            with QSignalBlocker(check):
                changed |= check.isChecked()!=allowed
                check.setChecked(allowed)
        if changed or previous!=self.selected_plugins() or not on:
            self.change_permissions()
        self.sync()

    def choose_plugins(self):
        choices = choose(self, self.plugin_choices)
        if choices is not None:
            try:
                save_defaults(self, {p:v for p,v in choices.items() if self.available_kinds(p)})
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "无法保存插件权限设置", str(exc))
                return
            previous = self.selected_plugins()
            self.plugin_choices = choices
            changed = False
            for key,kind in (("plugins","read"),("plugin_edits","template")):
                check = self.checks[key]
                selected = any(kind in v for v in choices.values())
                changed |= check.isChecked()!=selected
                with QSignalBlocker(check):
                    check.setChecked(selected)
            if changed or previous!=self.selected_plugins():
                self.change_permissions()
            self.sync()

    def selected_plugins(self):
        selected = {}
        for plugin in self.bridge.tools.plugins():
            kinds = self.available_kinds(plugin).intersection(self.plugin_choices.get(plugin, ()))
            if not self.checks["plugins"].isChecked():
                kinds -= {"read","image","task","request","prepare"}
            if not self.checks["plugin_edits"].isChecked() or not self.mode.checkedId():
                kinds.discard("template")
            if kinds:
                selected[plugin] = kinds
        return selected
