from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QTextEdit, QWidget


class WorldHealthPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build(self) -> QWidget:
        page, layout, header = self.host._tool_page("存档体检", "统计当前临时存档 LevelDB 的关键记录数量。")
        self.host.health_scan_button = self.host._action_button("开始体检", self.host.run_storage_health, primary=True)
        header.addWidget(self.host.health_scan_button)
        self.host.health_report_text = QTextEdit()
        self.host.health_report_text.setReadOnly(True)
        self.host.health_report_text.setObjectName("toolText")
        layout.addWidget(self.host.health_report_text, 1)
        return page
