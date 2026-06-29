from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QTreeWidget, QWidget

from ui.nbt_tree import begin_tree_value_edit
from ui.record_tool_panel import RecordToolPanel


class TickingAreaPanel(RecordToolPanel):
    def __init__(self, host: Any) -> None:
        super().__init__(host)

    def build(self) -> QWidget:
        page, layout, header = self.host._tool_page(
            "常加载区域",
            "查看并管理 tickingarea 记录；字段或右键 Key 修改需要点击保存写入当前存档。",
        )
        self.host.ticking_area_scan_button = self.host._action_button("扫描", lambda: self.host.scan_category_records("ticking_area"), primary=True)
        self.host.ticking_area_add_button = self.host._action_button("添加", self.host.add_ticking_area_record)
        self.host.ticking_area_save_button = self.host._action_button("保存", self.host.save_selected_ticking_area_record, primary=True)
        self.host.ticking_area_delete_button = self.host._action_button("删除选中", lambda: self.host.delete_selected_category_records("ticking_area"))
        header.addWidget(self.host.ticking_area_scan_button)
        header.addWidget(self.host.ticking_area_add_button)
        header.addWidget(self.host.ticking_area_save_button)
        header.addWidget(self.host.ticking_area_delete_button)

        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        layout.addLayout(body, 1)
        table = self.record_table()
        table.setProperty("category", "ticking_area")
        table.itemSelectionChanged.connect(lambda: self.host.show_selected_category_record("ticking_area"))
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self.host.open_ticking_area_context_menu)
        self.host.ticking_area_table = table
        body.addWidget(table, 1)

        self.host.ticking_area_tree = QTreeWidget()
        self.host.ticking_area_tree.setObjectName("levelTree")
        self.host.ticking_area_tree.setHeaderLabels(["字段", "值"])
        self.host.ticking_area_tree.itemChanged.connect(self.host.on_ticking_area_tree_item_changed)
        self.host.ticking_area_tree.itemDoubleClicked.connect(
            lambda item, column: begin_tree_value_edit(self.host.ticking_area_tree, item, column)
        )
        body.addWidget(self.host.ticking_area_tree, 1)
        return page
