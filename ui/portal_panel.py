from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QAbstractItemView, QLabel, QTableWidget, QWidget


class PortalPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build(self) -> QWidget:
        page, layout, header = self.host._tool_page("传送门工具", "分析主世界/下界传送门匹配，并可清空映射缓存。")
        self.host.portal_scan_button = self.host._action_button("扫描传送门映射", self.host.scan_portal_mappings, primary=True)
        self.host.clear_portal_cache_button = self.host._action_button("清空传送门缓存", self.host.clear_portal_cache_records)
        self.host.portal_count_label = QLabel("传送门：未扫描")
        self.host.portal_count_label.setObjectName("mutedText")
        self.host.portal_cache_label = QLabel("缓存记录：未扫描")
        self.host.portal_cache_label.setObjectName("mutedText")
        header.addWidget(self.host.portal_scan_button)
        header.addWidget(self.host.clear_portal_cache_button)
        header.addWidget(self.host.portal_count_label)
        header.addWidget(self.host.portal_cache_label)
        self.host.portal_table = QTableWidget(0, 8)
        self.host.portal_table.setObjectName("portalTable")
        self.host.portal_table.setHorizontalHeaderLabels(["源维度", "源门", "方块数", "理论目标", "候选门", "距离", "判断", "目标维度"])
        self.host.portal_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.host.portal_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.host.portal_table.setAlternatingRowColors(True)
        self.host.portal_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.host.portal_table, 1)
        return page
