from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QHBoxLayout, QTextEdit, QTreeWidget, QVBoxLayout, QWidget

from core.world_tools import CATEGORY_LABELS
from ui.record_tool_panel import RecordToolPanel


class DataBrowserPanel(RecordToolPanel):
    def __init__(self, host: Any) -> None:
        super().__init__(host)

    def build(self) -> QWidget:
        page, layout, header = self.host._tool_page("数据浏览器", "按记录类型查看 LevelDB key，并尝试解析 NBT。")
        self.host.db_category_combo = QComboBox()
        for category in (
            "all",
            "map_art",
            "player",
            "ticking_area",
            "village",
            "scoreboard",
            "portal_cache",
            "mobevents",
            "biome_data",
            "autonomous_entities",
            "dimension",
            "chunk",
            "other",
        ):
            self.host.db_category_combo.addItem(CATEGORY_LABELS[category], category)
        self.host.db_scan_button = self.host._action_button("扫描", self.host.scan_db_browser_records, primary=True)
        header.addWidget(self.host.db_category_combo)
        header.addWidget(self.host.db_scan_button)
        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        layout.addLayout(body, 1)
        self.host.db_record_table = self.record_table()
        self.host.db_record_table.itemSelectionChanged.connect(self.host.show_selected_db_record)
        body.addWidget(self.host.db_record_table, 1)
        right = QVBoxLayout()
        body.addLayout(right, 1)
        self.host.db_record_tree = QTreeWidget()
        self.host.db_record_tree.setObjectName("levelTree")
        self.host.db_record_tree.setHeaderLabels(["字段", "值"])
        right.addWidget(self.host.db_record_tree, 1)
        self.host.db_record_hex = QTextEdit()
        self.host.db_record_hex.setReadOnly(True)
        self.host.db_record_hex.setObjectName("toolText")
        right.addWidget(self.host.db_record_hex, 1)
        return page
