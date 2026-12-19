from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QStyledItemDelegate,
    QTableWidget,
    QToolButton,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from core.level_dat import DIFFICULTIES, GAME_TYPES
from ui.nbt_tree import begin_tree_value_edit


class NoWheelComboBox(QComboBox):
    def wheelEvent(self, event) -> None:
        event.ignore()


class LevelCommonValueDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        meta = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(meta, dict):
            return None
        editor_type = meta.get("editor")
        if editor_type == "bool":
            combo = NoWheelComboBox(parent)
            combo.addItem("开启", True)
            combo.addItem("关闭", False)
            return combo
        if editor_type == "enum":
            combo = NoWheelComboBox(parent)
            for option_value, option_text in meta.get("options", []):
                combo.addItem(option_text, option_value)
            return combo
        if editor_type in {"string", "int", "long"}:
            return QLineEdit(parent)
        return None

    def setEditorData(self, editor, index) -> None:
        meta = index.data(Qt.ItemDataRole.UserRole)
        if isinstance(editor, QComboBox) and isinstance(meta, dict):
            value = meta.get("value")
            found = editor.findData(value)
            if found >= 0:
                editor.setCurrentIndex(found)
            return
        if isinstance(editor, QLineEdit):
            editor.setText(str(index.data(Qt.ItemDataRole.DisplayRole) or ""))

    def setModelData(self, editor, model, index) -> None:
        if isinstance(editor, QComboBox):
            model.setData(index, editor.currentText(), Qt.ItemDataRole.EditRole)
            return
        if isinstance(editor, QLineEdit):
            model.setData(index, editor.text(), Qt.ItemDataRole.EditRole)


class ArchivePanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_page(self) -> QWidget:
        page = self.host._panel_page("存档")
        layout = page.layout()
        self.host.open_button = self.host._action_button("打开存档", self.host.open_world, primary=True)
        self.host.save_button = self.host._action_button("保存回原存档", self.host.save_world)
        self.host.save_as_button = self.host._action_button("另存为", self.host.save_world_as)
        self.host.new_world_button = self.host._action_button("新建存档", self.host.new_world)
        self.host.new_world_button.setToolTip("新建空白存档  Ctrl+N")
        layout.addWidget(self.host.open_button)
        layout.addWidget(self.host.new_world_button)
        self.host.close_world_button = self.host._action_button("关闭存档", self.host.close_world)
        layout.addWidget(self.host.close_world_button)

        self.host.safe_operation_checkbox = QCheckBox("安全模式：编辑临时副本")
        self.host.safe_operation_checkbox.setChecked(self.host.settings.safe_operation_mode)
        self.host.safe_operation_checkbox.toggled.connect(self.host.on_safe_operation_mode_toggled)
        layout.addWidget(self.host.safe_operation_checkbox)

        self.host.cache_write_checkbox = QCheckBox("启用地图预览缓存写入")
        self.host.cache_write_checkbox.setChecked(self.host.settings.cache_write_enabled)
        self.host.cache_write_checkbox.toggled.connect(self.host.on_cache_write_toggled)
        layout.addWidget(self.host.cache_write_checkbox)

        layout.addSpacing(12)
        layout.addWidget(
            self.host._section_note(
                "安全模式开启时，当前存档会先复制到临时工作区；关闭时会直接修改原存档。开关对下一次打开生效。"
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
        title = QLabel("存档信息")
        title.setObjectName("panelTitle")
        hint = self.host.archive_hint = QLabel()
        hint.setObjectName("mutedText")
        title_block.addWidget(title)
        title_block.addWidget(hint)

        header_layout.addLayout(title_block)
        header_layout.addStretch(1)
        layout.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        layout.addLayout(body, 1)

        info_area = QFrame()
        info_area.setObjectName("panelGroup")
        info_layout = QVBoxLayout(info_area)
        info_layout.setContentsMargins(12, 12, 12, 12)
        info_layout.setSpacing(10)

        common_header = QHBoxLayout()
        common_title = QLabel("常用存档信息")
        common_title.setObjectName("panelTitle")
        common_header.addWidget(common_title)
        common_header.addStretch(1)
        info_layout.addLayout(common_header)

        self.host.level_common_table = QTableWidget()
        self.host.level_common_table.setObjectName("levelCommonTable")
        self.host.level_common_table.setColumnCount(3)
        self.host.level_common_table.setHorizontalHeaderLabels(["分组", "项目", "值"])
        self.host.level_common_table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        self.host.level_common_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.host.level_common_table.setAlternatingRowColors(True)
        self.host.level_common_table.verticalHeader().setVisible(False)
        self.host.level_common_table.horizontalHeader().setStretchLastSection(True)
        self.host.level_common_table.setColumnWidth(0, 92)
        self.host.level_common_table.setColumnWidth(1, 150)
        self.host.level_common_table.setMinimumHeight(240)
        self.host.level_common_delegate = LevelCommonValueDelegate(self.host.level_common_table)
        self.host.level_common_table.setItemDelegateForColumn(2, self.host.level_common_delegate)
        self.host.level_common_table.itemChanged.connect(self.host.on_level_common_item_changed)
        info_layout.addWidget(self.host.level_common_table, 2)

        raw_header = QHBoxLayout()
        self.host.raw_level_toggle = QToolButton()
        self.host.raw_level_toggle.setText("展开原始 level.dat 数据")
        self.host.raw_level_toggle.setCheckable(True)
        self.host.raw_level_toggle.setObjectName("panelButton")
        self.host.raw_level_toggle.toggled.connect(self.host.toggle_raw_level_tree)
        raw_header.addWidget(self.host.raw_level_toggle)
        raw_header.addStretch(1)
        info_layout.addLayout(raw_header)

        self.host.raw_level_container = QFrame()
        raw_layout = QVBoxLayout(self.host.raw_level_container)
        raw_layout.setContentsMargins(0, 0, 0, 0)
        raw_layout.setSpacing(8)
        raw_warning = QLabel(
            "警告：这里显示的是 level.dat 原始字段。除非你明确知道 key 的含义和取值范围，否则不要修改；错误修改可能导致存档无法打开或游戏规则异常。"
        )
        raw_warning.setObjectName("warningText")
        raw_warning.setWordWrap(True)
        raw_layout.addWidget(raw_warning)
        self.host.level_tree = QTreeWidget()
        self.host.level_tree.setObjectName("levelTree")
        self.host.level_tree.setHeaderLabels(["字段", "值"])
        self.host.level_tree.itemChanged.connect(self.host.on_level_tree_item_changed)
        self.host.level_tree.itemDoubleClicked.connect(
            lambda item, column: begin_tree_value_edit(self.host.level_tree, item, column)
        )
        raw_layout.addWidget(self.host.level_tree, 1)
        self.host.raw_level_container.setVisible(False)
        info_layout.addWidget(self.host.raw_level_container, 3)
        body.addWidget(info_area, 1)

        editor = QFrame()
        editor.setObjectName("panelGroup")
        form = QFormLayout(editor)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)

        self.host.level_name_edit = QLineEdit()
        self.host.game_type_combo = QComboBox()
        for value, text in GAME_TYPES.items():
            self.host.game_type_combo.addItem(text, value)
        self.host.difficulty_combo = QComboBox()
        for value, text in DIFFICULTIES.items():
            self.host.difficulty_combo.addItem(text, value)
        self.host.seed_edit = QLineEdit()
        self.host.spawn_x_spin = self._world_spinbox()
        self.host.spawn_y_spin = self._world_spinbox()
        self.host.spawn_z_spin = self._world_spinbox()
        self.host.cheats_check = QCheckBox("允许作弊")
        self.host.commands_check = QCheckBox("允许命令")
        self.host.daylight_check = QCheckBox("昼夜循环")
        self.host.apply_level_button = self.host._action_button(
            "应用到临时存档", self.host.apply_level_dat_changes, primary=True
        )
        self.host.restore_level_button = self.host._action_button("恢复默认", self.host.restore_level_defaults)
        self.host.level_name_edit.editingFinished.connect(self.host.on_level_editor_changed)
        self.host.game_type_combo.currentIndexChanged.connect(self.host.on_level_editor_changed)
        self.host.difficulty_combo.currentIndexChanged.connect(self.host.on_level_editor_changed)
        self.host.seed_edit.editingFinished.connect(self.host.on_level_editor_changed)
        self.host.spawn_x_spin.valueChanged.connect(self.host.on_level_editor_changed)
        self.host.spawn_y_spin.valueChanged.connect(self.host.on_level_editor_changed)
        self.host.spawn_z_spin.valueChanged.connect(self.host.on_level_editor_changed)
        self.host.cheats_check.toggled.connect(self.host.on_level_editor_changed)
        self.host.commands_check.toggled.connect(self.host.on_level_editor_changed)
        self.host.daylight_check.toggled.connect(self.host.on_level_editor_changed)

        form.addRow("存档名称", self.host.level_name_edit)
        form.addRow("游戏模式", self.host.game_type_combo)
        form.addRow("难度", self.host.difficulty_combo)
        form.addRow("种子", self.host.seed_edit)
        form.addRow("出生点 X", self.host.spawn_x_spin)
        form.addRow("出生点 Y", self.host.spawn_y_spin)
        form.addRow("出生点 Z", self.host.spawn_z_spin)
        form.addRow("", self.host.cheats_check)
        form.addRow("", self.host.commands_check)
        form.addRow("", self.host.daylight_check)


        editor_scroll = QScrollArea()
        editor_scroll.setObjectName("sideScrollArea")
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setFrameShape(QFrame.NoFrame)
        editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        editor_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        editor_scroll.setFixedWidth(320)
        editor_scroll.setWidget(editor)
        actions = QVBoxLayout()
        actions.addWidget(editor_scroll, 1)
        actions.addWidget(self.host.restore_level_button)
        actions.addWidget(self.host.apply_level_button)
        body.addLayout(actions)
        return page

    def _world_spinbox(self) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(-30000000, 30000000)
        return spin
