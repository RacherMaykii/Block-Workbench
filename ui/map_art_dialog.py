from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from core.map_art import MAP_SIZE, image_to_rgba_colors
from core.settings import default_dialog_directory


class MapArtDialog(QDialog):
    def __init__(self, key_text: str, image: QImage, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"地图画 - {key_text}")
        self.resize(760, 460)
        self.original_image = image
        self.replacement_image: QImage | None = None
        self.replacement_colors: bytes | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        title = QLabel(key_text)
        title.setObjectName("panelTitle")
        root.addWidget(title)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(12)
        self.original_label = self._preview_panel("原图", image)
        self.replacement_label = self._preview_panel("替换后", None)
        preview_row.addWidget(self.original_label)
        preview_row.addWidget(self.replacement_label)
        root.addLayout(preview_row, 1)

        button_row = QHBoxLayout()
        export_button = QPushButton("导出地图画")
        export_button.setObjectName("panelButton")
        export_button.clicked.connect(self.export_image)
        upload_button = QPushButton("上传替换图像")
        upload_button.setObjectName("primaryButton")
        upload_button.clicked.connect(self.upload_image)
        button_row.addWidget(export_button)
        button_row.addWidget(upload_button)
        root.addLayout(button_row)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确认更改")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    def _preview_panel(self, title: str, image: QImage | None) -> QFrame:
        panel = QFrame()
        panel.setObjectName("previewPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        label = QLabel(title)
        label.setObjectName("panelTitle")
        layout.addWidget(label)
        image_label = QLabel()
        image_label.setMinimumSize(300, 300)
        image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        image_label.setObjectName("imagePreview")
        layout.addWidget(image_label, 1)
        panel.image_label = image_label
        if image is not None:
            self._set_preview(image_label, image)
        else:
            image_label.setText("选择图像后预览")
        return panel

    def _set_preview(self, label: QLabel, image: QImage) -> None:
        pixmap = QPixmap.fromImage(image).scaled(
            320,
            320,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        label.setPixmap(pixmap)

    def upload_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择替换图像",
            self._dialog_directory("map_art_import_dir"),
            "图像文件 (*.png *.jpg *.jpeg *.bmp *.webp)",
        )
        if not path:
            return
        self._remember_dialog_path("map_art_import_dir", path)
        image, colors = image_to_rgba_colors(Path(path))
        self.replacement_image = image
        self.replacement_colors = colors
        self._set_preview(self.replacement_label.image_label, image)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)

    def export_image(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出地图画 PNG", str(Path(self._dialog_directory("map_art_export_dir")) / "map_art.png"), "PNG 图像 (*.png)")
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        self._remember_dialog_path("map_art_export_dir", path)
        self.original_image.save(path, "PNG")

    def _dialog_directory(self, field_name: str) -> str:
        parent = self.parent()
        helper = getattr(parent, "_dialog_directory", None)
        if callable(helper):
            return helper(field_name)
        return default_dialog_directory()

    def _remember_dialog_path(self, field_name: str, path: str | Path) -> None:
        parent = self.parent()
        helper = getattr(parent, "_remember_dialog_path", None)
        if callable(helper):
            helper(field_name, path)
