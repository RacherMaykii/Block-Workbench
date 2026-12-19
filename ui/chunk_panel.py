from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)


class ChunkPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_page(self) -> QWidget:
        page = self.host._panel_page("区块操作")
        layout = page.layout()

        sub_nav = QFrame()
        sub_nav.setObjectName("subNav")
        sub_nav_layout = QHBoxLayout(sub_nav)
        sub_nav_layout.setContentsMargins(0, 0, 0, 0)
        sub_nav_layout.setSpacing(6)

        clip_button = QPushButton("剪辑")
        clip_button.setObjectName("subModuleButton")
        clip_button.setCheckable(True)
        clip_button.setChecked(True)
        clip_button.setMinimumWidth(0)
        clip_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        more_button = QToolButton()
        more_button.setText("更多")
        more_button.setObjectName("subModuleButton")
        more_button.setCheckable(True)
        more_button.setMinimumWidth(0)
        more_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        more_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        more_button.clicked.connect(self.host.open_more_functions)

        biome = self.host.chunk_biome_button = QPushButton("生物群系")
        biome.setObjectName("subModuleButton")
        biome.setCheckable(True)
        biome.clicked.connect(self.host.open_biome_editor)
        sub_nav_layout.addWidget(clip_button, 2)
        sub_nav_layout.addWidget(biome, 3)
        sub_nav_layout.addWidget(more_button, 1)
        layout.addWidget(sub_nav)

        self.host.chunk_side_stack = QStackedWidget()
        layout.addWidget(self.host.chunk_side_stack, 1)

        clip_page = QWidget()
        clip_layout = QVBoxLayout(clip_page)
        clip_layout.setContentsMargins(0, 0, 0, 0)
        clip_layout.setSpacing(10)

        selection_group = self.host._group("选区")
        grid = QGridLayout(selection_group)
        grid.setContentsMargins(10, 10, 10, 10)
        grid.setSpacing(8)
        self.host.selection_count_value = QLabel("0")
        self.host.selection_count_value.setObjectName("metricValue")
        grid.addWidget(QLabel("已选区块"), 0, 0)
        grid.addWidget(self.host.selection_count_value, 1, 0)
        self.host.selection_size_value = QLabel("0x0")
        self.host.selection_size_value.setObjectName("metricValue")
        grid.addWidget(QLabel("选区尺寸"), 0, 1)
        grid.addWidget(self.host.selection_size_value, 1, 1)
        clip_layout.addWidget(selection_group)

        self.host.plugin_actions_group = self.host._group("插件功能")
        self.host.plugin_actions_layout = QVBoxLayout(self.host.plugin_actions_group)
        self.host.plugin_actions_layout.setContentsMargins(10, 10, 10, 10)
        self.host.plugin_actions_layout.setSpacing(8)
        self.host.plugin_actions_group.setVisible(False)
        clip_layout.addWidget(self.host.plugin_actions_group)

        self.host.load_chunk_map_button = self.host._action_button("加载区块地图", self.host.load_chunk_map, primary=True)
        self.host.export_button = QToolButton()
        self.host.export_button.setText("导出图像")
        self.host.export_button.setObjectName("panelButton")
        self.host.export_button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.host.export_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.host.export_menu = QMenu(self.host.export_button)
        self.host.export_fill_blank = QCheckBox("透明区域显示为草方块色")
        fill_action = QWidgetAction(self.host.export_menu)
        fill_action.setDefaultWidget(self.host.export_fill_blank)
        self.host.export_menu.addAction(fill_action)
        self.host.export_menu.addSeparator()
        self.host.export_menu.addAction(self.host.export_png_action)
        self.host.export_button.setMenu(self.host.export_menu)
        self.host.copy_button = self.host._action_button("复制到区块库", self.host.copy_selection, primary=True)
        self.host.paste_button = self.host._action_button("粘贴", self.host.paste_current_package, primary=True)
        self.host.delete_selection_button = self.host._action_button("删除选区", self.host.delete_selection)
        self.host.clear_selection_button = self.host._action_button("清除选择", self.host.clear_all_selection_state)
        clip_layout.addWidget(self.host.load_chunk_map_button)
        clip_layout.addWidget(self.host._separator())
        clip_layout.addWidget(self.host.copy_button)
        clip_layout.addWidget(self.host.paste_button)
        clip_layout.addWidget(self.host.delete_selection_button)
        clip_layout.addWidget(self.host.clear_selection_button)

        clip_layout.addWidget(self.host._section_note("从右侧区块库选择区块包后会进入粘贴模式。"))
        clip_layout.addSpacing(12)
        options = self.host._group("粘贴内容")
        options_layout = QVBoxLayout(options)
        options_layout.setContentsMargins(10, 10, 10, 10)
        self.host.include_biomes = QCheckBox("粘贴生物群系")
        self.host.include_biomes.setChecked(True)
        self.host.include_block_entities = QCheckBox("粘贴方块实体")
        self.host.include_block_entities.setChecked(True)
        self.host.include_entities = QCheckBox("粘贴实体（未完全验证）")
        self.host.include_entities.setChecked(False)
        self.host.include_entities.setEnabled(False)
        self.host.include_entities.setToolTip("实体复制暂未启用；粘贴时会保留目标区域原有实体记录，不复制区块包里的实体。")
        options_layout.addWidget(self.host.include_biomes)
        options_layout.addWidget(self.host.include_block_entities)
        options_layout.addWidget(self.host.include_entities)
        clip_layout.addWidget(options)
        clip_layout.addStretch(1)
        clip_layout.addWidget(self.host._separator())
        clip_layout.addWidget(self.host.export_button)

        self.host.chunk_side_stack.addWidget(clip_page)
        self.host.chunk_side_stack.addWidget(self.host._build_biome_side_page())
        self.host.chunk_clip_button = clip_button
        self.host.chunk_more_button = more_button
        clip_button.clicked.connect(self.host.switch_to_chunk_clip)
        return page
