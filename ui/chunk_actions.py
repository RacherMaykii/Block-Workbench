from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, QThread, QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QFileDialog, QInputDialog, QListWidgetItem, QMenu, QMessageBox

from core import chunk_package
from core.cache_manager import invalidate_position_tiles
from ui.workers import ChunkCopyWorker, ChunkDeleteWorker, ChunkPasteWorker


class ChunkActionsMixin:
    def refresh_library(self) -> None:
        self.library_list.clear()
        self.update_library_icon_size()
        packages = chunk_package.list_packages()
        self.library_count_label.setText(f"{len(packages)} 个")
        for package in packages:
            name = package.metadata.get("name", package.path.name)
            if package.metadata.get("incomplete"):
                package_mb = package.metadata.get("package_size_bytes", 0) / (1024 * 1024)
                name = f"{name}（保存中断/不完整）"
                size = f"{package_mb:.2f} MB，可右键删除"
            else:
                size = f"{package.metadata.get('width_chunks', 0)} x {package.metadata.get('depth_chunks', 0)} 区块"
            if not package.metadata.get("incomplete") and not chunk_package.is_compatible_package(package):
                name = f"{name}（旧格式不兼容）"
            item = QListWidgetItem(f"{name}\n{size}")
            thumb = package.path / package.metadata.get("thumbnail", "thumbnail.png")
            if thumb.exists():
                pixmap = QPixmap(str(thumb))
                if not pixmap.isNull():
                    item.setIcon(
                        QIcon(
                            pixmap.scaled(
                                self.library_list.iconSize(),
                                Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.FastTransformation,
                            )
                        )
                    )
            item.setData(Qt.ItemDataRole.UserRole, str(package.path))
            if package.metadata.get("incomplete"):
                item.setToolTip(f"不完整区块包：{package.path}\n可能是保存过程中程序中断留下的目录。右键可删除整个目录。")
            else:
                item.setToolTip(str(package.path))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            item.setSizeHint(self.library_list.gridSize())
            self.library_list.addItem(item)
        self.library_list.viewport().update()

    def select_package(self, item: QListWidgetItem) -> None:
        package_path = Path(item.data(Qt.ItemDataRole.UserRole))
        if self.current_package and self.current_package.path == package_path:
            self.current_package = None
            self.library_list.clearSelection()
            self.map_view.clear_paste_preview()
            self.status.showMessage("已取消区块库选择")
            self.update_actions()
            return
        self.current_package = chunk_package.load_package(package_path)
        if not chunk_package.is_compatible_package(self.current_package):
            QMessageBox.warning(self, "旧区块包不兼容", "这是旧格式区块包，请重新复制生成 raw v2 区块包。")
            self.current_package = None
            self.library_list.clearSelection()
            self.map_view.clear_paste_preview()
            self.update_actions()
            return
        thumb = self.current_package.path / self.current_package.metadata.get("thumbnail", "thumbnail.png")
        self.map_view.clear_selection()
        self.map_view.set_paste_preview(
            thumb,
            self.current_package.metadata.get("width_chunks", 0),
            self.current_package.metadata.get("depth_chunks", 0),
        )
        self.switch_module(1)
        self.status.showMessage("已进入粘贴模式，点击地图选择位置")
        self.update_actions()

    def clear_all_selection_state(self) -> None:
        self.map_view.clear_selection()
        self.map_view.clear_paste_preview()
        self.current_package = None
        self.library_list.clearSelection()
        self.status.showMessage("已清除选择")
        self.update_actions()

    def update_library_icon_size(self) -> None:
        if not hasattr(self, "library_list"):
            return
        view = self.library_list
        # Keep row height independent of whether the vertical scrollbar is visible.
        gutter = max(20, view.verticalScrollBar().sizeHint().width())
        width = max(116, view.maximumViewportSize().width() - gutter - 16)
        grid = QSize(width + 16, max(150, int(width * 0.78)))
        if view.gridSize() == grid:
            return
        view.setIconSize(QSize(width, max(86, int(width * 0.62))))
        view.setGridSize(grid)
        for row in range(view.count()):
            view.item(row).setSizeHint(grid)

    def show_library_context_menu(self, pos) -> None:
        item = self.library_list.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        delete_action = menu.addAction("删除区块包")
        chosen = menu.exec(self.library_list.mapToGlobal(pos))
        if chosen != delete_action:
            return
        package = chunk_package.load_package(Path(item.data(Qt.ItemDataRole.UserRole)))
        result = QMessageBox.question(
            self,
            "删除区块包",
            f"确定删除“{package.metadata.get('name', package.path.name)}”吗？\n\n将删除整个文件夹：\n{package.path}",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        chunk_package.delete_package(package)
        if self.current_package and self.current_package.path == package.path:
            self.current_package = None
            self.map_view.clear_paste_preview()
        self.refresh_library()
        self.update_actions()

    def export_png(self) -> None:
        if self.map_view.map_bounds is None or self.map_view.empty_grid:
            QMessageBox.warning(self, "无法导出", "请先打开并加载一个存档。")
            return
        if self.rendering:
            QMessageBox.warning(self, "暂不能导出", "请等待地图加载完成后再导出图像。")
            return
        default_path = Path(self._dialog_directory("chunk_export_dir")) / "map.png"
        path, _ = QFileDialog.getSaveFileName(self, "导出地图 PNG", str(default_path), "PNG 图像 (*.png)")
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        self._remember_dialog_path("chunk_export_dir", path)
        try:
            self.map_view.export_image(Path(path), self.export_fill_blank.isChecked())
            QMessageBox.information(self, "导出完成", f"已导出到：\n{path}")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def copy_selection(self) -> None:
        if not self.session or not self.map_view.selected or self.map_view.empty_grid:
            return
        if (
            self._thread_is_running(self.chunk_copy_thread)
            or self._thread_is_running(self.chunk_paste_thread)
            or self._thread_is_running(self.chunk_delete_thread)
        ):
            return
        name, ok = QInputDialog.getText(self, "保存区块", "区块包名称：")
        if not ok or not name.strip():
            return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再复制区块。")
                return
            self.rendering = False
            self.progress.setVisible(False)
        self.set_loading(True, "正在复制选区到区块库")
        self.chunk_operation_dialog = self._show_modal_progress("复制到区块库", "正在准备复制...")
        self.chunk_operation_dialog.setRange(0, 100)
        self.chunk_operation_dialog.setValue(0)
        chunks = set(self.map_view.selected)
        thumbnail_image = self.map_view.snapshot_chunks(chunks)
        self.chunk_copy_thread = QThread(self)
        self.chunk_copy_worker = ChunkCopyWorker(self.session, self.dimension, chunks, name, self.render_step, thumbnail_image)
        self.chunk_copy_worker.moveToThread(self.chunk_copy_thread)
        self.chunk_copy_thread.started.connect(self.chunk_copy_worker.run)
        self.chunk_copy_worker.progress.connect(self.on_chunk_operation_progress)
        self.chunk_copy_worker.finished.connect(self.on_chunk_copy_finished)
        self.chunk_copy_worker.failed.connect(lambda message: self.on_chunk_operation_failed("复制失败", message))
        self.chunk_copy_worker.finished.connect(self.chunk_copy_thread.quit)
        self.chunk_copy_worker.failed.connect(self.chunk_copy_thread.quit)
        self.chunk_copy_thread.finished.connect(self.chunk_copy_worker.deleteLater)
        self.chunk_copy_thread.finished.connect(lambda: setattr(self, "chunk_copy_worker", None))
        self.chunk_copy_thread.finished.connect(lambda: setattr(self, "chunk_copy_thread", None))
        self.chunk_copy_thread.finished.connect(self.chunk_copy_thread.deleteLater)
        self.chunk_copy_thread.start()
        self.update_actions()

    def on_chunk_copy_finished(self, package: object) -> None:
        self.close_chunk_operation_dialog()
        self.set_loading(False)
        if isinstance(package, chunk_package.ChunkPackage):
            self.map_view.clear_selection()
            self.refresh_library()
            self.status.showMessage(f"已保存区块包：{package.metadata.get('name', package.path.name)}")
        else:
            self.refresh_library()
            self.status.showMessage("区块包已保存")
        QTimer.singleShot(0, self.update_actions)
        QTimer.singleShot(0, self.library_list.repaint)

    def delete_selection(self) -> None:
        if not self.session or not self.map_view.selected or self.map_view.empty_grid:
            return
        if (
            self._thread_is_running(self.chunk_copy_thread)
            or self._thread_is_running(self.chunk_paste_thread)
            or self._thread_is_running(self.chunk_delete_thread)
        ):
            return
        chunks = sorted(self.map_view.selected)
        result = QMessageBox.question(
            self,
            "删除选区",
            f"确定删除 {len(chunks)} 个已选区块吗？{self.write_notice()}",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        world_path = self.prepare_editing_operation()
        if world_path is None:
            return
        self.set_loading(True, "正在删除选区")
        self.chunk_operation_dialog = self._show_modal_progress("删除选区", "正在准备删除...")
        self.chunk_operation_dialog.setRange(0, 100)
        self.chunk_operation_dialog.setValue(0)
        self.chunk_delete_thread = QThread(self)
        self.chunk_delete_worker = ChunkDeleteWorker(self.session, self.dimension, chunks)
        self.chunk_delete_worker.moveToThread(self.chunk_delete_thread)
        self.chunk_delete_thread.started.connect(self.chunk_delete_worker.run)
        self.chunk_delete_worker.progress.connect(self.on_chunk_operation_progress)
        self.chunk_delete_worker.finished.connect(self.on_chunk_delete_finished)
        self.chunk_delete_worker.failed.connect(lambda message: self.on_chunk_operation_failed("删除失败", message))
        self.chunk_delete_worker.finished.connect(self.chunk_delete_thread.quit)
        self.chunk_delete_worker.failed.connect(self.chunk_delete_thread.quit)
        self.chunk_delete_thread.finished.connect(self.chunk_delete_worker.deleteLater)
        self.chunk_delete_thread.finished.connect(lambda: setattr(self, "chunk_delete_worker", None))
        self.chunk_delete_thread.finished.connect(lambda: setattr(self, "chunk_delete_thread", None))
        self.chunk_delete_thread.finished.connect(self.chunk_delete_thread.deleteLater)
        self.chunk_delete_thread.start()
        self.update_actions()

    def paste_current_package(self) -> None:
        if not self.session or not self.current_package or not self.map_view.paste_anchor:
            return
        if (
            self._thread_is_running(self.chunk_copy_thread)
            or self._thread_is_running(self.chunk_paste_thread)
            or self._thread_is_running(self.chunk_delete_thread)
        ):
            return
        x, z = self.map_view.paste_anchor
        entries = self.current_package.metadata.get("chunks", [])
        targets = {(x + dx, z + dz) for dx, dz in (entry["relative"] for entry in entries)}
        overlap = len(targets & self._known_chunks)
        if overlap or not self.session.info.safe_operation_mode:
            choice = QMessageBox.StandardButton
            notice = f"目标起点 ({x}, {z})，共 {len(targets)} 个区块，与已加载区块重叠 {overlap} 个。\n"
            if QMessageBox.question(self, "确认粘贴区块", notice + self.write_notice(),
                                    choice.Yes | choice.No, choice.No) != choice.Yes:
                return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再粘贴区块。")
                return
            self.rendering = False
            self.progress.setVisible(False)
        self.set_loading(True, "正在粘贴区块包")
        self.chunk_operation_dialog = self._show_modal_progress("粘贴区块包", "正在准备粘贴...")
        self.chunk_operation_dialog.setRange(0, 100)
        self.chunk_operation_dialog.setValue(0)
        self.chunk_paste_thread = QThread(self)
        self.chunk_paste_worker = ChunkPasteWorker(
            self.session,
            self.dimension,
            self.current_package,
            self.map_view.paste_anchor,
            self.render_step,
            self.include_biomes.isChecked(),
            self.include_block_entities.isChecked(),
            self.include_entities.isChecked(),
        )
        self.chunk_paste_worker.moveToThread(self.chunk_paste_thread)
        self.chunk_paste_thread.started.connect(self.chunk_paste_worker.run)
        self.chunk_paste_worker.progress.connect(self.on_chunk_operation_progress)
        self.chunk_paste_worker.finished.connect(self.on_chunk_paste_finished)
        self.chunk_paste_worker.failed.connect(lambda message: self.on_chunk_operation_failed("粘贴失败", message))
        self.chunk_paste_worker.finished.connect(self.chunk_paste_thread.quit)
        self.chunk_paste_worker.failed.connect(self.chunk_paste_thread.quit)
        self.chunk_paste_thread.finished.connect(self.chunk_paste_worker.deleteLater)
        self.chunk_paste_thread.finished.connect(lambda: setattr(self, "chunk_paste_worker", None))
        self.chunk_paste_thread.finished.connect(lambda: setattr(self, "chunk_paste_thread", None))
        self.chunk_paste_thread.finished.connect(self.chunk_paste_thread.deleteLater)
        self.chunk_paste_thread.start()
        self.update_actions()

    def on_chunk_paste_finished(self, changed: object, rendered: object) -> None:
        changed_chunks = set(changed or [])
        invalidate_position_tiles(self.map_cache_namespace, self.dimension, changed_chunks)
        for cx, cz in changed_chunks:
            self.map_view.allow_tile(cx, cz)
        for cx, cz, image in rendered or []:
            self.map_view.set_tile(cx, cz, image, protect_from_background=True)
        self.close_chunk_operation_dialog()
        self.set_loading(False)
        self._known_chunks.update(changed_chunks)
        if changed_chunks:
            self.map_view.set_scene_bounds(chunk_package.chunk_bounds(self._known_chunks))
            self.map_view.viewport().update()
            self.update_actions()
        self.status.showMessage(f"已粘贴 {len(changed_chunks)} 个区块，{self.write_result()}")

    def on_chunk_delete_finished(self, deleted: int, chunks: object) -> None:
        deleted_chunks = set(chunks or [])
        invalidate_position_tiles(self.map_cache_namespace, self.dimension, deleted_chunks)
        for cx, cz in deleted_chunks:
            self.map_view.remove_tile(cx, cz)
        self.map_view.clear_selection()
        self.close_chunk_operation_dialog()
        self.set_loading(False)
        self._known_chunks.difference_update(deleted_chunks)
        if not self._known_chunks:
            self.map_view.set_empty_grid()
            self.map_view.fit_to_map_bounds()
        self.status.showMessage(f"已删除 {len(deleted_chunks)} 个区块，移除 {deleted} 条记录，{self.write_result()}")
        self.update_actions()

    def on_chunk_operation_progress(self, percent: int, message: str) -> None:
        dialog = self.chunk_operation_dialog
        if dialog is None:
            return
        value = max(0, min(100, int(percent)))
        self.progress.setVisible(True)
        self.progress.setValue(value)
        self.status.showMessage(message)
        dialog.setLabelText(message)
        # A modal setValue processes events and may run the completion slot.
        dialog.setValue(value)

    def on_chunk_operation_failed(self, title: str, message: str) -> None:
        self.close_chunk_operation_dialog()
        self.set_loading(False)
        QMessageBox.critical(self, title, message)

    def close_chunk_operation_dialog(self) -> None:
        if self.chunk_operation_dialog is not None:
            self.chunk_operation_dialog.close()
            self.chunk_operation_dialog = None

