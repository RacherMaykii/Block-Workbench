from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QTableWidget, QTextEdit, QTreeWidget, QVBoxLayout, QWidget

from core.world_tools import CATEGORY_LABELS


class RecordToolPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_record_tool_page(self, title: str, category: str, exportable: bool = False, destructive: bool = True) -> QWidget:
        label = CATEGORY_LABELS.get(category, category)
        page, layout, header = self.host._tool_page(title, f"查看并管理 {label} 相关记录。")
        scan_button = self.host._action_button("扫描", lambda: self.host.scan_category_records(category), primary=True)
        setattr(self.host, f"{self.host._category_attr(category)}_scan_button", scan_button)
        header.addWidget(scan_button)
        if exportable:
            export_button = self.host._action_button("导出列表", lambda: self.host.export_category_records(category))
            header.addWidget(export_button)
        if destructive:
            delete_button = self.host._action_button("删除选中", lambda: self.host.delete_selected_category_records(category))
            clear_button = self.host._action_button("清空全部", lambda: self.host.clear_category_records(category))
            header.addWidget(delete_button)
            header.addWidget(clear_button)
        table = self.record_table()
        table.setProperty("category", category)
        table.itemSelectionChanged.connect(lambda table=table, category=category: self.host.show_selected_category_record(category))
        setattr(self.host, f"{self.host._category_attr(category)}_table", table)
        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        layout.addLayout(body, 1)
        body.addWidget(table, 1)
        right = QVBoxLayout()
        body.addLayout(right, 1)
        detail_tree = QTreeWidget()
        detail_tree.setObjectName("levelTree")
        detail_tree.setHeaderLabels(["字段", "值"])
        detail_hex = QTextEdit()
        detail_hex.setReadOnly(True)
        detail_hex.setObjectName("toolText")
        setattr(self.host, f"{self.host._category_attr(category)}_tree", detail_tree)
        setattr(self.host, f"{self.host._category_attr(category)}_hex", detail_hex)
        right.addWidget(detail_tree, 1)
        right.addWidget(detail_hex, 1)
        return page

    def record_table(self) -> QTableWidget:
        table = QTableWidget(0, 5)
        table.setObjectName("portalTable")
        table.setHorizontalHeaderLabels(["Key", "类型", "大小", "解析", "摘要"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setStretchLastSection(True)
        return table
