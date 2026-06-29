from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QLabel, QTabWidget, QTableWidget, QVBoxLayout, QWidget


class ScoreboardPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build(self) -> QWidget:
        page, layout, header = self.host._tool_page(
            "计分板",
            "管理 scoreboard 记录中的主体和规则。修改只在点击保存后写入当前存档。",
        )
        self.host.scoreboard_scan_button = self.host._action_button("读取", self.host.load_scoreboard_tool, primary=True)
        self.host.scoreboard_save_button = self.host._action_button("保存", self.host.save_scoreboard_tool, primary=True)
        self.host.scoreboard_reset_button = self.host._action_button("重置", self.host.reset_scoreboard_tool)
        header.addWidget(self.host.scoreboard_scan_button)
        header.addWidget(self.host.scoreboard_save_button)
        header.addWidget(self.host.scoreboard_reset_button)

        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        subject_page = QWidget()
        subject_layout = QVBoxLayout(subject_page)
        subject_layout.setContentsMargins(12, 12, 12, 12)
        subject_layout.setSpacing(8)
        subject_bar = QHBoxLayout()
        self.host.scoreboard_add_subject_button = self.host._action_button("添加主体", self.host.add_scoreboard_subject)
        self.host.scoreboard_delete_subject_button = self.host._action_button("删除选中主体", self.host.delete_scoreboard_subjects)
        self.host.scoreboard_clear_players_button = self.host._action_button("清空玩家主体", lambda: self.host.clear_scoreboard_subjects(True, False))
        self.host.scoreboard_clear_entities_button = self.host._action_button("清空非玩家主体", lambda: self.host.clear_scoreboard_subjects(False, True))
        self.host.scoreboard_scan_orphans_button = self.host._action_button("扫描无关联主体", self.host.scan_scoreboard_orphan_subjects)
        subject_bar.addWidget(self.host.scoreboard_add_subject_button)
        subject_bar.addWidget(self.host.scoreboard_delete_subject_button)
        subject_bar.addWidget(self.host.scoreboard_clear_players_button)
        subject_bar.addWidget(self.host.scoreboard_clear_entities_button)
        subject_bar.addWidget(self.host.scoreboard_scan_orphans_button)
        subject_bar.addStretch(1)
        subject_layout.addLayout(subject_bar)
        self.host.scoreboard_subject_table = QTableWidget(0, 8)
        self.host.scoreboard_subject_table.setObjectName("portalTable")
        self.host.scoreboard_subject_table.setHorizontalHeaderLabels(
            ["序号", "类型", "名称/标识", "IdentityType", "玩家唯一ID", "实体ID", "FakePlayerName", "计分板主体ID"]
        )
        self.host.scoreboard_subject_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.host.scoreboard_subject_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.host.scoreboard_subject_table.setAlternatingRowColors(True)
        self.host.scoreboard_subject_table.verticalHeader().setVisible(False)
        self.host.scoreboard_subject_table.horizontalHeader().setStretchLastSection(True)
        self.host.scoreboard_subject_table.horizontalHeaderItem(4).setToolTip("PlayerId：玩家自己的唯一 ID，不等于计分板主体 ID。")
        self.host.scoreboard_subject_table.horizontalHeaderItem(7).setToolTip(
            "ScoreboardId：计分板内部主体 ID，Objectives[*].Scores 通过它关联玩家、实体或假名。"
        )
        self.host.scoreboard_subject_table.itemChanged.connect(self.host.on_scoreboard_subject_item_changed)
        subject_layout.addWidget(self.host.scoreboard_subject_table, 1)
        tabs.addTab(subject_page, "主体")

        rule_page = QWidget()
        rule_layout = QVBoxLayout(rule_page)
        rule_layout.setContentsMargins(12, 12, 12, 12)
        rule_layout.setSpacing(8)
        rule_bar = QHBoxLayout()
        self.host.scoreboard_add_rule_button = self.host._action_button("添加规则", self.host.add_scoreboard_rule)
        self.host.scoreboard_delete_rule_button = self.host._action_button("删除选中规则", self.host.delete_scoreboard_rules)
        self.host.scoreboard_clear_rule_players_button = self.host._action_button("清空当前规则玩家", lambda: self.host.clear_selected_rule_subjects(True, False))
        self.host.scoreboard_clear_rule_entities_button = self.host._action_button("清空当前规则非玩家", lambda: self.host.clear_selected_rule_subjects(False, True))
        rule_bar.addWidget(self.host.scoreboard_add_rule_button)
        rule_bar.addWidget(self.host.scoreboard_delete_rule_button)
        rule_bar.addWidget(self.host.scoreboard_clear_rule_players_button)
        rule_bar.addWidget(self.host.scoreboard_clear_rule_entities_button)
        rule_bar.addStretch(1)
        rule_layout.addLayout(rule_bar)
        self.host.scoreboard_rule_table = QTableWidget(0, 6)
        self.host.scoreboard_rule_table.setObjectName("portalTable")
        self.host.scoreboard_rule_table.setHorizontalHeaderLabels(["类别", "序号", "名称", "显示/槽位", "条件/排序", "ScoreboardId/分数"])
        self.host.scoreboard_rule_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.host.scoreboard_rule_table.setAlternatingRowColors(True)
        self.host.scoreboard_rule_table.verticalHeader().setVisible(False)
        self.host.scoreboard_rule_table.horizontalHeader().setStretchLastSection(True)
        self.host.scoreboard_rule_table.itemChanged.connect(self.host.on_scoreboard_rule_item_changed)
        self.host.scoreboard_rule_table.itemSelectionChanged.connect(self.host.populate_selected_scoreboard_rule_scores)
        rule_layout.addWidget(self.host.scoreboard_rule_table, 2)

        score_label = QLabel("当前规则下的主体 / 分数")
        score_label.setObjectName("mutedText")
        rule_layout.addWidget(score_label)
        self.host.scoreboard_rule_score_table = QTableWidget(0, 7)
        self.host.scoreboard_rule_score_table.setObjectName("portalTable")
        self.host.scoreboard_rule_score_table.setHorizontalHeaderLabels(
            ["类型", "名称/标识", "计分板主体ID", "分数", "玩家唯一ID", "实体ID", "FakePlayerName"]
        )
        self.host.scoreboard_rule_score_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.host.scoreboard_rule_score_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.host.scoreboard_rule_score_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.host.scoreboard_rule_score_table.setAlternatingRowColors(True)
        self.host.scoreboard_rule_score_table.verticalHeader().setVisible(False)
        self.host.scoreboard_rule_score_table.horizontalHeader().setStretchLastSection(True)
        self.host.scoreboard_rule_score_table.horizontalHeaderItem(2).setToolTip("ScoreboardId：当前规则分数记录用它指向 Entries 中的主体。")
        self.host.scoreboard_rule_score_table.horizontalHeaderItem(4).setToolTip("PlayerId：玩家自己的唯一 ID，和 ScoreboardId 是两个不同概念。")
        self.host.scoreboard_rule_score_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.host.scoreboard_rule_score_table.customContextMenuRequested.connect(self.host.open_scoreboard_rule_score_menu)
        rule_layout.addWidget(self.host.scoreboard_rule_score_table, 1)
        tabs.addTab(rule_page, "规则")
        return page
