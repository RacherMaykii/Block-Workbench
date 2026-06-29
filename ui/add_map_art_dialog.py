from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QLabel, QPushButton, QVBoxLayout

from core.map_art import image_to_rgba_colors
from core.settings import default_dialog_directory


class AddMapArtDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("添加地图画")
        self.resize(420, 520)
        self.image: QImage | None = None
        self.colors: bytes | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        title = QLabel("地图画预览")
        title.setObjectName("panelTitle")
        root.addWidget(title)

        self.preview = QLabel("尚未导入图像")
        self.preview.setObjectName("imagePreview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(360, 360)
        root.addWidget(self.preview, 1)

        import_button = QPushButton("导入图像")
        import_button.setObjectName("primaryButton")
        import_button.clicked.connect(self.import_image)
        root.addWidget(import_button)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("添加到玩家")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    def import_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择地图画图像",
            self._dialog_directory("map_art_import_dir"),
            "图像文件 (*.png *.jpg *.jpeg *.bmp *.webp)",
        )
        if not path:
            return
        self._remember_dialog_path("map_art_import_dir", path)
        image, colors = image_to_rgba_colors(Path(path))
        self.image = image
        self.colors = colors
        self.preview.setPixmap(
            QPixmap.fromImage(image).scaled(
                360,
                360,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)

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
