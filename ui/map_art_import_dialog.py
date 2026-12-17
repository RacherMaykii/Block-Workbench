from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.map_art_depot import DepotImportResult, DepotLayout, import_map_art_depot, preflight_map_art_depot
from core.map_art_package import MapArtPackage, load_map_art_package


class _ImportWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, task: Callable[[], object]) -> None:
        super().__init__()
        self.task = task

    @Slot()
    def run(self) -> None:
        try:
            self.finished.emit(self.task())
        except Exception as exc:
            self.failed.emit(str(exc))


class MapArtPackageImportDialog(QDialog):
    def __init__(self, world_path: Path, dimension: str, initial_directory: str = "", parent=None) -> None:
        super().__init__(parent)
        self.world_path = Path(world_path)
        self.dimension = dimension
        self.initial_directory = initial_directory
        self.package: MapArtPackage | None = None
        self.import_result: DepotImportResult | None = None
        self._preflight_signature: tuple | None = None
        self._thread: QThread | None = None
        self._worker: _ImportWorker | None = None
        self._task_complete: Callable[[object], None] | None = None
        self._task_failed: Callable[[str], None] | None = None
        self._accept_after_task = False

        self.setWindowTitle("导入地图画包并生成箱子")
        self.setMinimumWidth(680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)

        title = QLabel("地图画导入包")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        intro = QLabel("只接受站序图生成器导出的严格 128×128 地图画包。导入将在指定坐标生成若干互不相连的单箱，每箱最多 27 张已锁定并命名的地图。")
        intro.setWordWrap(True)
        intro.setObjectName("mutedText")
        layout.addWidget(intro)

        file_row = QHBoxLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setReadOnly(True)
        self.file_edit.setPlaceholderText("尚未选择 .zip 地图画包")
        self.choose_button = QPushButton("选择导入包")
        self.choose_button.clicked.connect(self.choose_package)
        file_row.addWidget(self.file_edit, 1)
        file_row.addWidget(self.choose_button)
        layout.addLayout(file_row)

        self.package_summary = QLabel("选择后将检查清单、图片尺寸和像素哈希。")
        self.package_summary.setWordWrap(True)
        self.package_summary.setObjectName("mutedText")
        layout.addWidget(self.package_summary)

        form_host = QWidget()
        form = QFormLayout(form_host)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        coord_row = QHBoxLayout()
        self.x_spin = self._coordinate_spin()
        self.y_spin = self._coordinate_spin()
        self.z_spin = self._coordinate_spin()
        self.y_spin.setValue(64)
        coord_row.addWidget(QLabel("X"))
        coord_row.addWidget(self.x_spin)
        coord_row.addWidget(QLabel("Y"))
        coord_row.addWidget(self.y_spin)
        coord_row.addWidget(QLabel("Z"))
        coord_row.addWidget(self.z_spin)
        form.addRow("第一个箱子坐标", coord_row)

        self.direction_combo = QComboBox()
        self.direction_combo.addItem("沿 X 正方向", "+x")
        self.direction_combo.addItem("沿 X 负方向", "-x")
        self.direction_combo.addItem("沿 Z 正方向", "+z")
        self.direction_combo.addItem("沿 Z 负方向", "-z")
        form.addRow("箱子排列方向", self.direction_combo)
        self.spacing_spin = QSpinBox()
        self.spacing_spin.setRange(2, 64)
        self.spacing_spin.setValue(2)
        self.spacing_spin.setSuffix(" 格")
        form.addRow("单箱间距", self.spacing_spin)
        layout.addWidget(form_host)

        for widget in (self.x_spin, self.y_spin, self.z_spin, self.spacing_spin):
            widget.valueChanged.connect(self.invalidate_preflight)
        self.direction_combo.currentIndexChanged.connect(self.invalidate_preflight)

        self.preflight_status = QLabel("尚未检查目标位置。")
        self.preflight_status.setWordWrap(True)
        self.preflight_status.setObjectName("mutedText")
        layout.addWidget(self.preflight_status)

        button_row = QHBoxLayout()
        self.preflight_button = QPushButton("检查目标位置")
        self.preflight_button.clicked.connect(self.run_preflight)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.reject)
        self.import_button = QPushButton("导入并生成箱子")
        self.import_button.setObjectName("primaryButton")
        self.import_button.setEnabled(False)
        self.import_button.clicked.connect(self.run_import)
        button_row.addWidget(self.preflight_button)
        button_row.addStretch(1)
        button_row.addWidget(self.cancel_button)
        button_row.addWidget(self.import_button)
        layout.addLayout(button_row)

    @staticmethod
    def _coordinate_spin() -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(-30_000_000, 30_000_000)
        spin.setMinimumWidth(120)
        return spin

    def choose_package(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择方块工坊地图画导入包",
            self.initial_directory,
            "地图画导入包 (*.zip)",
        )
        if not path:
            return
        try:
            package = load_map_art_package(Path(path))
        except Exception as exc:
            QMessageBox.critical(self, "导入包检查失败", str(exc))
            return
        self.package = package
        self.file_edit.setText(path)
        line = f" · {package.source_line}" if package.source_line else ""
        self.package_summary.setText(
            f"格式检查通过{line}：{package.logical_count} 个用途，像素去重后 {package.unique_count} 张，将使用 {package.chest_count} 个单箱。"
        )
        self.invalidate_preflight()

    def _layout_value(self) -> DepotLayout:
        return DepotLayout(
            self.x_spin.value(),
            self.y_spin.value(),
            self.z_spin.value(),
            str(self.direction_combo.currentData()),
            self.spacing_spin.value(),
        )

    def _signature(self) -> tuple:
        layout = self._layout_value()
        return (self.file_edit.text(), layout.x, layout.y, layout.z, layout.direction, layout.spacing)

    def invalidate_preflight(self, *_args) -> None:
        self._preflight_signature = None
        self.import_button.setEnabled(False)
        self.preflight_status.setText("坐标或导入包已变化，请重新检查目标位置。")

    def run_preflight(self) -> None:
        if self.package is None:
            QMessageBox.information(self, "尚未选择导入包", "请先选择地图画导入包。")
            return
        package = self.package
        layout = self._layout_value()
        signature = self._signature()
        self.preflight_status.setText("正在扫描目标区块、箱子模板和方块实体…")

        def complete(preview) -> None:
            positions = "、".join(f"({x}, {y}, {z})" for x, y, z in preview.positions[:4])
            if len(preview.positions) > 4:
                positions += f" 等 {len(preview.positions)} 处"
            self._preflight_signature = signature
            self.import_button.setEnabled(True)
            self.preflight_status.setText(f"预检通过：将写入 {preview.map_count} 张地图和 {preview.chest_count} 个单箱；坐标 {positions}。")

        def failed(message: str) -> None:
            self.preflight_status.setText(f"预检未通过：{message}")
            QMessageBox.warning(self, "目标位置不可写入", message)

        self._start_task(lambda: preflight_map_art_depot(self.world_path, self.dimension, package, layout), complete, failed)

    def run_import(self) -> None:
        if self.package is None or self._preflight_signature != self._signature():
            self.invalidate_preflight()
            return
        result = QMessageBox.question(
            self,
            "确认导入地图画包",
            f"将一次性写入 {self.package.unique_count} 条地图记录并生成 {self.package.chest_count} 个箱子。继续吗？",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        package = self.package
        layout = self._layout_value()
        self.preflight_status.setText("正在原子写入地图记录、箱子方块和箱内物品…")

        def complete(import_result: DepotImportResult) -> None:
            self.import_result = import_result
            self._accept_after_task = True

        def failed(message: str) -> None:
            QMessageBox.critical(self, "导入失败", message)
            self.invalidate_preflight()

        self._start_task(lambda: import_map_art_depot(self.world_path, self.dimension, package, layout), complete, failed)

    def _start_task(self, task: Callable[[], object], complete: Callable[[object], None], failed: Callable[[str], None]) -> None:
        if self._thread is not None:
            return
        self._set_busy(True)
        thread = QThread(self)
        worker = _ImportWorker(task)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        self._task_complete = complete
        self._task_failed = failed
        worker.finished.connect(self._on_task_success)
        worker.failed.connect(self._on_task_failure)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._task_finished)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot(object)
    def _on_task_success(self, result: object) -> None:
        if self._task_complete is not None:
            self._task_complete(result)

    @Slot(str)
    def _on_task_failure(self, message: str) -> None:
        if self._task_failed is not None:
            self._task_failed(message)

    @Slot()
    def _task_finished(self) -> None:
        should_accept = self._accept_after_task
        self._thread = None
        self._worker = None
        self._task_complete = None
        self._task_failed = None
        self._accept_after_task = False
        self._set_busy(False)
        if should_accept:
            if self.import_result and self.import_result.cache_warning:
                QMessageBox.warning(self, "已导入，区块缓存未刷新", self.import_result.cache_warning)
            self.accept()

    def _set_busy(self, busy: bool) -> None:
        self.choose_button.setEnabled(not busy)
        self.preflight_button.setEnabled(not busy)
        self.cancel_button.setEnabled(not busy)
        self.x_spin.setEnabled(not busy)
        self.y_spin.setEnabled(not busy)
        self.z_spin.setEnabled(not busy)
        self.direction_combo.setEnabled(not busy)
        self.spacing_spin.setEnabled(not busy)
        if busy:
            self.import_button.setEnabled(False)
        elif self._preflight_signature == self._signature():
            self.import_button.setEnabled(True)

    def reject(self) -> None:
        if self._thread is not None:
            QMessageBox.information(self, "任务正在进行", "请等待当前预检或导入任务完成。")
            return
        super().reject()
