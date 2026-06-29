from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QListWidget, QVBoxLayout, QWidget


class PlayerPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_side_page(self) -> QWidget:
        page = self.host._panel_page("玩家")
        layout = page.layout()
        self.host.scan_players_button = self.host._action_button("读取玩家", self.host.load_players, primary=True)
        self.host.clear_players_button = self.host._action_button("清空玩家记录", self.host.clear_all_players)
        layout.addWidget(self.host.scan_players_button)
        layout.addWidget(self.host.clear_players_button)
        self.host.player_count_label = QLabel("未读取")
        self.host.player_count_label.setObjectName("metricValue")
        layout.addWidget(self.host.player_count_label)
        layout.addWidget(
            self.host._section_note("local player 会单独显示在顶部，其余玩家显示在下方。右键玩家可删除，双击可查看详情和物品栏。")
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
        title = QLabel("玩家")
        title.setObjectName("panelTitle")
        hint = QLabel("双击打开详情；右键删除选中玩家")
        hint.setObjectName("mutedText")
        title_block.addWidget(title)
        title_block.addWidget(hint)

        header_layout.addLayout(title_block)
        header_layout.addStretch(1)
        layout.addWidget(header)

        self.host.player_list = QListWidget()
        self.host.player_list.setObjectName("playerList")
        self.host.player_list.itemClicked.connect(self.host.open_player_dialog)
        self.host.player_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.host.player_list.customContextMenuRequested.connect(self.host.show_player_context_menu)
        layout.addWidget(self.host.player_list, 1)
        return page
