from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
)

from core.map_art import MapArtCleanupPlan


class MapArtCleanupDialog(QDialog):
    def __init__(self, plan: MapArtCleanupPlan, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("确认删除地图画")
        self.resize(760, 560)

        layout = QVBoxLayout(self)
        title = QLabel("即将删除的地图画")
        title.setObjectName("panelTitle")
        layout.addWidget(title)

        summary = QLabel(
            f"类型：空白地图  |  将删除：{len(plan.candidates)} 张  |  "
            f"全部地图：{plan.total_maps} 张  |  空白：{plan.blank_maps} 张"
        )
        summary.setObjectName("mutedText")
        summary.setWordWrap(True)
        layout.addWidget(summary)

        note = QLabel(
            "这个操作只按地图颜色数据判断空白，不检查是否被展示框、玩家或父子链使用。"
            "确认后会删除下方所有空白 map_* 记录。"
        )
        note.setObjectName("mutedText")
        note.setWordWrap(True)
        layout.addWidget(note)

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(separator)

        self.list_widget = QListWidget()
        self.list_widget.setViewMode(QListView.ViewMode.IconMode)
        self.list_widget.setResizeMode(QListView.ResizeMode.Adjust)
        self.list_widget.setMovement(QListView.Movement.Static)
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list_widget.setIconSize(QSize(96, 96))
        self.list_widget.setGridSize(QSize(136, 136))
        for entry in plan.candidates:
            item = QListWidgetItem(entry.key_text)
            item.setIcon(QIcon(QPixmap.fromImage(entry.image).scaled(
                self.list_widget.iconSize(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            item.setSizeHint(self.list_widget.gridSize())
            self.list_widget.addItem(item)
        layout.addWidget(self.list_widget, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.delete_button = buttons.addButton("确认删除", QDialogButtonBox.ButtonRole.AcceptRole)
        self.delete_button.setEnabled(bool(plan.candidates))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(buttons)
        layout.addLayout(button_row)
