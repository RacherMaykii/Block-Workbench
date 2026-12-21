"""Per-workspace choices, bound to page instances rather than plugin IDs."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QLabel,
                               QScrollArea, QVBoxLayout, QWidget)

LABELS = {"read":"数据","image":"图片","task":"分析任务","request":"提交草稿与进度","template":"方块模板"}


def capabilities(plugin):
    kinds = {spec["kind"] for spec in plugin.extensions.values()}
    if plugin.entries.keys() - plugin.writers.keys():
        kinds.add("read")
    if plugin.writers:
        kinds.add("template")
    return kinds


def choose(panel, previous):
    dialog = QDialog(panel)
    dialog.setWindowTitle("插件 MCP 权限")
    layout = QVBoxLayout(dialog)
    tip = QLabel("只列出已打开并注册工具的插件。图片、分析任务和提交草稿均需要数据权限。\n"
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
        if not plugin.entries:
            continue
        i = len(rows)
        controls = rows[plugin] = {}
        label = QLabel(plugin.plugin_id)
        label.setTextFormat(Qt.TextFormat.PlainText)
        grid.addWidget(label,i,0)
        kinds = capabilities(plugin)
        for col,(kind,text) in enumerate(LABELS.items(),1):
            cb = controls[kind] = QCheckBox(text)
            cb.setEnabled(kind in kinds and (kind!="template" or panel.mode.checkedId()!=0))
            cb.setChecked(cb.isEnabled() and kind in previous.get(plugin,()))
            grid.addWidget(cb,i,col)
        def toggle(on, checks=controls, available=kinds):
            for name in ("task","image","request"):
                checks[name].setEnabled(on and name in available)
                if not on:
                    checks[name].setChecked(False)
        controls["read"].toggled.connect(toggle)
        toggle(controls["read"].isChecked())
    if not rows:
        grid.addWidget(QLabel("暂无已注册 MCP 工具的插件。请先打开插件工作区。"),0,0)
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
