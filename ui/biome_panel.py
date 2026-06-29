from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)


class BiomePanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_right_panel(self) -> QWidget:
        page = self.host._panel_page("生物群系工具")
        layout = page.layout()
        layout.addWidget(self.host._section_note("这里是生物群系画笔、颜料和视图控件。"))

        display_group = self.host._group("视图")
        display_layout = QFormLayout(display_group)
        display_layout.setContentsMargins(10, 10, 10, 10)
        self.host.biome_show_background_checkbox = QCheckBox("显示地形背景")
        self.host.biome_show_background_checkbox.setChecked(True)
        self.host.biome_show_background_checkbox.toggled.connect(self.host.biome_view.set_background_visible)
        display_layout.addRow("", self.host.biome_show_background_checkbox)
        self.host.biome_show_overlay_checkbox = QCheckBox("显示生物群系层")
        self.host.biome_show_overlay_checkbox.setChecked(True)
        self.host.biome_show_overlay_checkbox.toggled.connect(self.host.biome_view.set_biome_overlay_visible)
        display_layout.addRow("", self.host.biome_show_overlay_checkbox)
        self.host.biome_opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.host.biome_opacity_slider.setRange(0, 100)
        self.host.biome_opacity_slider.setValue(self.host.settings.biome_opacity)
        self.host.biome_opacity_slider.valueChanged.connect(self.host.on_biome_opacity_changed)
        self.host.biome_opacity_label = QLabel(f"{self.host.settings.biome_opacity}%")
        opacity_row = QHBoxLayout()
        opacity_row.addWidget(self.host.biome_opacity_slider, 1)
        opacity_row.addWidget(self.host.biome_opacity_label)
        display_layout.addRow("透明度", opacity_row)
        self.host.biome_filter_combo = QComboBox()
        self.host.biome_filter_combo.addItem("全部显示", None)
        self.host.biome_filter_combo.currentIndexChanged.connect(self.host.on_biome_filter_changed)
        display_layout.addRow("过滤", self.host.biome_filter_combo)
        layout.addWidget(display_group)

        tool_group = self.host._group("工具")
        tool_layout = QVBoxLayout(tool_group)
        tool_layout.setContentsMargins(10, 10, 10, 10)
        self.host.biome_tool_buttons = {}
        for key, text, icon_text in (
            ("point", "点按", "pencil"),
            ("box", "方形框选", "box"),
            ("circle", "圆形笔刷", "circle"),
            ("bucket", "油漆桶", "bucket"),
            ("eyedropper", "吸管", "eyedropper"),
        ):
            button = QPushButton(text)
            button.setObjectName("subModuleButton")
            button.setCheckable(True)
            button.setIcon(self.host._tool_icon(icon_text))
            button.clicked.connect(lambda checked=False, tool=key: self.host.set_biome_tool(tool))
            self.host.biome_tool_buttons[key] = button
            tool_layout.addWidget(button)
        self.host.biome_tool_buttons.get(
            self.host.settings.biome_tool, self.host.biome_tool_buttons["point"]
        ).setChecked(True)
        self.host.biome_brush_combo = QComboBox()
        for size in (1, 2, 4, 8, 16):
            self.host.biome_brush_combo.addItem(f"{size} 像素", size)
        for index in range(self.host.biome_brush_combo.count()):
            if int(self.host.biome_brush_combo.itemData(index)) == self.host.settings.biome_brush_size:
                self.host.biome_brush_combo.setCurrentIndex(index)
                break
        self.host.biome_brush_combo.currentIndexChanged.connect(self.host.on_biome_setting_changed)
        tool_layout.addWidget(QLabel("笔刷大小"))
        tool_layout.addWidget(self.host.biome_brush_combo)
        undo_row = QHBoxLayout()
        self.host.biome_undo_button = self.host._action_button("撤销", self.host.undo_biome_edit)
        self.host.biome_redo_button = self.host._action_button("重做", self.host.redo_biome_edit)
        self.host.biome_undo_button.setIcon(self.host._tool_icon("undo"))
        self.host.biome_redo_button.setIcon(self.host._tool_icon("redo"))
        self.host._set_button_available(self.host.biome_undo_button, False, "当前没有可撤销的生物群系编辑。")
        self.host._set_button_available(self.host.biome_redo_button, False, "当前没有可重做的生物群系编辑。")
        undo_row.addWidget(self.host.biome_undo_button)
        undo_row.addWidget(self.host.biome_redo_button)
        tool_layout.addLayout(undo_row)
        layout.addWidget(tool_group)

        paint_group = self.host._group("颜料")
        paint_layout = QVBoxLayout(paint_group)
        paint_layout.setContentsMargins(10, 10, 10, 10)
        self.host.biome_primary_button = self.host._biome_paint_button("", self.host.settings.biome_primary)
        self.host.biome_primary_button.clicked.connect(lambda: self.host.select_biome_paint_slot("primary"))
        self.host.biome_secondary_button = self.host._biome_paint_button("", self.host.settings.biome_secondary)
        self.host.biome_secondary_button.clicked.connect(lambda: self.host.select_biome_paint_slot("secondary"))
        paint_layout.addWidget(self.host.biome_primary_button)
        paint_layout.addWidget(self.host.biome_secondary_button)
        layout.addWidget(paint_group)
        layout.addStretch(1)
        self.host._refresh_biome_paint_buttons()
        self.host.on_biome_background_toggled(self.host.settings.biome_load_chunk_background, persist=False)
        return page

    def build_side_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        layout.addWidget(
            self.host._section_note("生物群系修改是独立工具。左侧负责加载、草稿和应用写入；画笔和视图控件在右侧画布顶部。")
        )
        self.host.load_biome_button = self.host._action_button("加载生物群系", self.host.load_biome_preview, primary=True)
        layout.addWidget(self.host.load_biome_button)
        self.host.biome_load_background_checkbox = QCheckBox("同时加载区块地图作为背景")
        self.host.biome_load_background_checkbox.setChecked(self.host.settings.biome_load_chunk_background)
        self.host.biome_load_background_checkbox.toggled.connect(self.host.on_biome_background_toggled)
        layout.addWidget(self.host.biome_load_background_checkbox)

        form = self.host._group("加载设置")
        form_layout = QFormLayout(form)
        form_layout.setContentsMargins(10, 10, 10, 10)
        self.host.biome_precision_combo = QComboBox()
        self.host.biome_precision_combo.addItem("1x1 方块/像素（编辑模式）", 1)
        form_layout.addRow("精度", self.host.biome_precision_combo)
        layout.addWidget(form)

        self.host.save_biome_draft_button = self.host._action_button("保存草稿", self.host.save_biome_draft)
        self.host.reset_biome_button = self.host._action_button("重置", self.host.reset_biome_edits)
        self.host.apply_biome_button = self.host._action_button("应用更改", self.host.apply_biome_changes, primary=True)
        layout.addWidget(self.host.save_biome_draft_button)
        layout.addWidget(self.host.reset_biome_button)
        layout.addWidget(self.host.apply_biome_button)
        layout.addWidget(self.host._separator())
        layout.addStretch(1)
        return page

    def build_center_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("mapPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        bar = QFrame()
        bar.setObjectName("mapBar")
        bar_layout = QVBoxLayout(bar)
        bar_layout.setContentsMargins(12, 8, 12, 8)
        bar_layout.setSpacing(2)
        title = QLabel("生物群系修改")
        title.setObjectName("panelTitle")
        hint = QLabel("左键编辑，右键拖动画布，滚轮缩放；加载和应用在左侧栏，画笔和视图控件在右侧栏。")
        hint.setObjectName("mutedText")
        bar_layout.addWidget(title)
        bar_layout.addWidget(hint)
        layout.addWidget(bar)
        layout.addWidget(self.host.biome_view, 1)
        return page
