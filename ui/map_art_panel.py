from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QVBoxLayout,
    QWidget,
)


class MapArtPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_side_page(self) -> QWidget:
        page = self.host._panel_page("地图画")
        layout = page.layout()
        self.host.scan_map_art_button = self.host._action_button("读取当前存档地图画", self.host.start_map_art_scan, primary=True)
        layout.addWidget(self.host.scan_map_art_button)
        self.host.import_map_art_package_button = self.host._action_button(
            "导入地图画包并生成箱子",
            self.host.import_map_art_package,
        )
        layout.addWidget(self.host.import_map_art_package_button)

        self.host.show_empty_map_art = QCheckBox("显示空地图画")
        self.host.show_empty_map_art.setChecked(False)
        layout.addWidget(self.host.show_empty_map_art)

        self.host.map_art_batch_mode = QCheckBox("批量选择")
        self.host.map_art_batch_mode.toggled.connect(self.host.on_map_art_batch_mode_changed)
        layout.addWidget(self.host.map_art_batch_mode)

        self.host.export_selected_map_art_button = self.host._action_button("导出选中地图画", self.host.export_selected_map_art)
        self.host.delete_selected_map_art_button = self.host._action_button("删除选中地图画", self.host.delete_selected_map_art)
        self.host.delete_blank_map_art_button = self.host._action_button(
            "删除空白地图", lambda: self.host.start_map_art_cleanup("blank_all")
        )
        self.host.delete_blank_map_art_button.setObjectName("dangerButton")
        layout.addWidget(self.host.export_selected_map_art_button)
        layout.addWidget(self.host.delete_selected_map_art_button)
        layout.addWidget(self.host.delete_blank_map_art_button)

        self.host.map_art_count_label = QLabel("未读取")
        self.host.map_art_count_label.setObjectName("metricValue")
        layout.addWidget(self.host.map_art_count_label)
        layout.addWidget(
            self.host._section_note(
                "这里读取手持地图和展示框中地图对应的 map_* 数据。专用导入包会先严格校验，再在指定坐标生成装有已命名、已锁定地图的单箱。"
            )
        )
        layout.addStretch(1)
        return page

    def build_center_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("mapPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("mapBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 8, 12, 8)

        title_block = QVBoxLayout()
        title_block.setContentsMargins(0, 0, 0, 0)
        title_block.setSpacing(2)
        title = QLabel("地图画")
        title.setObjectName("panelTitle")
        hint = QLabel("选择一张地图画查看大图，上传图像后确认写入临时存档")
        hint.setObjectName("mutedText")
        title_block.addWidget(title)
        title_block.addWidget(hint)

        header_layout.addLayout(title_block)
        header_layout.addStretch(1)
        self.host.map_art_search = QLineEdit()
        self.host.map_art_search.setPlaceholderText("搜索地图画标签")
        self.host.map_art_search.textChanged.connect(self.host.populate_map_art_list)
        header_layout.addWidget(self.host.map_art_search)
        layout.addWidget(header)

        self.host.map_art_list = QListWidget()
        self.host.map_art_list.setObjectName("mapArtList")
        self.host.map_art_list.setViewMode(QListView.ViewMode.IconMode)
        self.host.map_art_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.host.map_art_list.setMovement(QListView.Movement.Static)
        self.host.map_art_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.host.map_art_list.itemClicked.connect(self.host.open_map_art_dialog)
        self.host.map_art_list.itemSelectionChanged.connect(self.host.update_actions)
        self.host.map_art_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.host.map_art_list.customContextMenuRequested.connect(self.host.show_map_art_context_menu)
        self.host.map_art_list.viewport().installEventFilter(self.host)
        layout.addWidget(self.host.map_art_list, 1)
        return page
