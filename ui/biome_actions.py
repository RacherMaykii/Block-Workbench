from __future__ import annotations

from array import array

from PySide6.QtCore import QThread, QTimer
from PySide6.QtWidgets import QMessageBox

from core import biome_editor
from core import diagnostics
from core.cache_manager import invalidate_position_tiles
from core.settings import save_settings
from ui.workers import BiomeApplyWorker, BiomeDraftSaveWorker, BiomeLoadWorker


class BiomeActionsMixin:
    def open_biome_editor(self) -> None:
        if hasattr(self, "chunk_center_stack"):
            self.chunk_center_stack.setCurrentIndex(1)
        if hasattr(self, "chunk_side_stack"):
            self.chunk_side_stack.setCurrentIndex(1)
        if hasattr(self, "chunk_clip_button"):
            self.chunk_clip_button.setChecked(False)
        if hasattr(self, "chunk_more_button"):
            self.chunk_more_button.setChecked(False)
        if hasattr(self, "right_stack"):
            self.right_stack.setVisible(True)
            self.right_stack.setCurrentIndex(1)
        self.status.showMessage("\u5df2\u8fdb\u5165\u751f\u7269\u7fa4\u7cfb\u4fee\u6539\u5de5\u5177")
        self.update_actions()


    def switch_to_chunk_clip(self) -> None:
        if self.biome_view.has_changes():
            self.save_biome_draft(quiet=True)
        if hasattr(self, "chunk_center_stack"):
            self.chunk_center_stack.setCurrentIndex(0)
        if hasattr(self, "chunk_side_stack"):
            self.chunk_side_stack.setCurrentIndex(0)
        if hasattr(self, "chunk_clip_button"):
            self.chunk_clip_button.setChecked(True)
        if hasattr(self, "chunk_more_button"):
            self.chunk_more_button.setChecked(False)
        if hasattr(self, "right_stack"):
            self.right_stack.setVisible(self.center_stack.currentIndex() == 1)
            self.right_stack.setCurrentIndex(0)
        self.update_actions()

    def close_biome_editor(self) -> None:
        self.switch_to_chunk_clip()


    def on_biome_background_toggled(self, enabled: bool, persist: bool = True) -> None:
        self.settings.biome_load_chunk_background = bool(enabled)
        if hasattr(self, "biome_opacity_slider"):
            self.biome_opacity_slider.setEnabled(enabled)
            if not enabled:
                self.biome_opacity_slider.blockSignals(True)
                self.biome_opacity_slider.setValue(100)
                self.biome_opacity_slider.blockSignals(False)
                self.biome_opacity_label.setText("100%")
                self.biome_view.set_opacity(100)
            else:
                self.biome_opacity_slider.setValue(self.settings.biome_opacity)
                self.biome_opacity_label.setText(f"{self.settings.biome_opacity}%")
                self.biome_view.set_opacity(self.settings.biome_opacity)
        biome_result = getattr(self, "biome_result", None)
        if biome_result is not None:
            background = getattr(biome_result, "background", None)
            has_background = bool(background is not None and not background.isNull())
            if hasattr(self, "biome_show_background_checkbox"):
                self.biome_show_background_checkbox.setEnabled(bool(enabled and has_background))
                if enabled and has_background:
                    self.biome_show_background_checkbox.blockSignals(True)
                    self.biome_show_background_checkbox.setChecked(True)
                    self.biome_show_background_checkbox.blockSignals(False)
                self.biome_view.set_background_visible(bool(enabled and has_background and self.biome_show_background_checkbox.isChecked()))
        if persist:
            save_settings(self.settings)

    def on_biome_opacity_changed(self, value: int) -> None:
        if not self.biome_load_background_checkbox.isChecked():
            return
        self.settings.biome_opacity = int(value)
        save_settings(self.settings)
        self.biome_opacity_label.setText(f"{value}%")
        self.biome_view.set_opacity(value)

    def on_biome_setting_changed(self) -> None:
        if hasattr(self, "biome_precision_combo"):
            self.settings.biome_render_step = int(self.biome_precision_combo.currentData())
        if hasattr(self, "biome_brush_combo"):
            self.settings.biome_brush_size = int(self.biome_brush_combo.currentData())
            self.biome_view.set_brush_size(self.settings.biome_brush_size)
        save_settings(self.settings)

    def on_biome_filter_changed(self) -> None:
        if not hasattr(self, "biome_filter_combo"):
            return
        value = self.biome_filter_combo.currentData()
        self.biome_view.set_filter_biome(None if value is None else int(value))

    def populate_biome_filter(self, preserve_selection: bool = False) -> None:
        if not hasattr(self, "biome_filter_combo") or not self.biome_result:
            return
        current_value = self.biome_filter_combo.currentData() if preserve_selection else None
        values = sorted({int(value) for value in self.biome_result.current_pixels if int(value) != biome_editor.NO_BIOME})
        self.biome_filter_combo.blockSignals(True)
        self.biome_filter_combo.clear()
        self.biome_filter_combo.addItem("全部显示", None)
        selected_index = 0
        for biome_id in values:
            self.biome_filter_combo.addItem(biome_editor.biome_label(biome_id), biome_id)
            if current_value is not None and int(current_value) == biome_id:
                selected_index = self.biome_filter_combo.count() - 1
        self.biome_filter_combo.setCurrentIndex(selected_index)
        self.biome_filter_combo.blockSignals(False)
        selected_data = self.biome_filter_combo.currentData()
        new_filter = None if selected_index == 0 or selected_data is None else int(selected_data)
        if self.biome_view.filter_biome != new_filter:
            self.biome_view.set_filter_biome(new_filter)

    def undo_biome_edit(self) -> None:
        if not hasattr(self, "center_stack") or not hasattr(self, "chunk_center_stack"):
            return
        if self.center_stack.currentIndex() != 1 or self.chunk_center_stack.currentIndex() != 1:
            return
        self.biome_view.undo()

    def redo_biome_edit(self) -> None:
        if not hasattr(self, "center_stack") or not hasattr(self, "chunk_center_stack"):
            return
        if self.center_stack.currentIndex() != 1 or self.chunk_center_stack.currentIndex() != 1:
            return
        self.biome_view.redo()

    def on_biome_undo_state_changed(self, can_undo: bool, can_redo: bool) -> None:
        if hasattr(self, "biome_undo_button"):
            self._set_button_available(self.biome_undo_button, can_undo, "当前没有可撤销的生物群系编辑。")
        if hasattr(self, "biome_redo_button"):
            self._set_button_available(self.biome_redo_button, can_redo, "当前没有可重做的生物群系编辑。")

    def set_biome_tool(self, tool: str) -> None:
        self.settings.biome_tool = tool
        save_settings(self.settings)
        for key, button in self.biome_tool_buttons.items():
            button.setChecked(key == tool)
        self.biome_view.set_tool(tool)

    def select_biome_paint_slot(self, slot: str) -> None:
        self.active_biome_slot = slot
        button = self.biome_primary_button if slot == "primary" else self.biome_secondary_button
        biome_id = int(button.property("biome_id") or 0)
        self.biome_view.set_active_biome(max(0, biome_id), restore=biome_id < 0)
        self._refresh_biome_paint_buttons()
        self.status.showMessage("当前生物群系颜料：" + ("还原笔刷" if biome_id < 0 else biome_editor.biome_label(biome_id)))

    def load_biome_preview(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法加载", "请先打开一个存档。")
            return
        if self._thread_is_running(self.biome_load_thread):
            return
        if self.biome_view.has_changes():
            result = QMessageBox.question(self, "重新加载生物群系", "当前有未应用的草稿，重新加载前会保存草稿。继续吗？")
            if result != QMessageBox.StandardButton.Yes:
                return
            self.save_biome_draft(quiet=True)
        try:
            self.session.close_for_raw_access()
        except Exception as exc:
            QMessageBox.critical(self, "准备失败", str(exc))
            return
        self._failed_views.discard("biome")
        self.biome_result = None
        self.biome_view.reset()
        self.set_loading(True, "正在加载生物群系")
        self.biome_load_thread = QThread(self)
        self.biome_load_worker = BiomeLoadWorker(
            self.session,
            self.dimension,
            1,
            self.biome_load_background_checkbox.isChecked(),
            self.map_cache_namespace,
        )
        self.biome_load_worker.moveToThread(self.biome_load_thread)
        self.biome_load_thread.started.connect(self.biome_load_worker.run)
        self.biome_load_worker.progress.connect(self.on_biome_progress)
        self.biome_load_worker.finished.connect(self.on_biome_loaded)
        self.biome_load_worker.failed.connect(self.on_biome_failed)
        self.biome_load_worker.finished.connect(self.biome_load_thread.quit)
        self.biome_load_worker.failed.connect(self.biome_load_thread.quit)
        self.biome_load_thread.finished.connect(self.biome_load_worker.deleteLater)
        self.biome_load_thread.finished.connect(self.biome_load_thread.deleteLater)
        self.biome_load_thread.finished.connect(lambda: setattr(self, "biome_load_thread", None))
        self.biome_load_thread.finished.connect(lambda: setattr(self, "biome_load_worker", None))
        self.biome_load_thread.finished.connect(self.update_actions)
        self.biome_load_thread.start()

    def on_biome_progress(self, percent: int, message: str) -> None:
        self.progress.setValue(percent)
        self.status.showMessage(message)

    def on_biome_loaded(self, result: object) -> None:
        self.biome_result = result
        self.biome_draft_revision = 0
        self.biome_draft_dirty = bool(getattr(result, "draft_loaded", False))
        self._biome_pending = self.biome_draft_dirty
        self.biome_draft_save_pending = None
        if hasattr(self, "chunk_center_stack"):
            self.chunk_center_stack.setCurrentIndex(1)
        if hasattr(self, "right_stack"):
            self.right_stack.setVisible(True)
            self.right_stack.setCurrentIndex(1)
        if hasattr(self, "biome_show_overlay_checkbox"):
            self.biome_show_overlay_checkbox.blockSignals(True)
            self.biome_show_overlay_checkbox.setChecked(True)
            self.biome_show_overlay_checkbox.blockSignals(False)
        load_background = self.biome_load_background_checkbox.isChecked()
        opacity = self.settings.biome_opacity if load_background else 100
        self.biome_view.set_result(result, opacity=opacity)
        if hasattr(self, "biome_show_background_checkbox"):
            has_background = bool(getattr(result, "background", None) is not None and not result.background.isNull())
            can_show_background = bool(load_background and has_background)
            self.biome_show_background_checkbox.setEnabled(can_show_background)
            self.biome_show_background_checkbox.blockSignals(True)
            self.biome_show_background_checkbox.setChecked(can_show_background)
            self.biome_show_background_checkbox.blockSignals(False)
            self.biome_view.set_background_visible(can_show_background)
        if hasattr(self, "biome_opacity_slider"):
            self.biome_opacity_slider.setEnabled(load_background)
            self.biome_opacity_slider.blockSignals(True)
            self.biome_opacity_slider.setValue(opacity)
            self.biome_opacity_slider.blockSignals(False)
            self.biome_opacity_label.setText(f"{opacity}%")
        self.biome_view.set_biome_overlay_visible(True)
        self.biome_view.set_tool(self.settings.biome_tool)
        self.biome_view.set_brush_size(self.settings.biome_brush_size)
        self.populate_biome_filter()
        self.select_biome_paint_slot("primary")
        self.set_loading(False)
        self.status.showMessage(
            f"生物群系加载完成：可编辑 {len(result.editable_chunks)} 个区块，其中新版3D {len(result.data3d_chunks)} 个；跳过 {len(result.unsupported_chunks)} 个未知格式区块"
        )
        QTimer.singleShot(0, self.update_actions)

    def on_biome_failed(self, message: str) -> None:
        self._failed_views.add("biome")
        self.set_loading(False)
        QMessageBox.critical(self, "生物群系加载失败", message)
        self.update_actions()

    def on_biome_hover(self, cx: int, cz: int, px: int, py: int, biome_id: int) -> None:
        label = "不支持/透明" if biome_id == biome_editor.NO_BIOME else biome_editor.biome_label(biome_id)
        mode = ""
        if self.biome_result is not None and (cx, cz) in getattr(self.biome_result, "data3d_chunks", set()):
            mode = " | 新版3D"
        self.coord_label.setText(f"生物群系 区块 {cx}, {cz} | 像素 {px}, {py} | {label}{mode}")

    def on_biome_draft_changed(self) -> None:
        self.biome_draft_dirty = True
        self._biome_pending = True
        self.biome_draft_revision += 1
        if hasattr(self, "biome_filter_refresh_timer"):
            self.biome_filter_refresh_timer.start()
        if self.settings.biome_auto_save_draft:
            self.biome_autosave_timer.start()
        self.update_actions()

    def save_biome_draft(self, quiet: bool = False) -> None:
        if not self.biome_result:
            return
        if not quiet:
            result = QMessageBox.question(self, "保存生物群系草稿", "确定保存当前未应用的生物群系草稿吗？这不会写入存档。")
            if result != QMessageBox.StandardButton.Yes:
                return
        self._start_biome_draft_save(quiet=quiet)

    def _start_biome_draft_save(self, quiet: bool = True) -> None:
        if not self.biome_result:
            return
        if self._thread_is_running(self.biome_draft_save_thread):
            self.biome_draft_save_pending = (quiet, self.biome_draft_revision)
            if not quiet:
                self.status.showMessage("草稿保存正在进行，已排队保存最新草稿")
            return
        result = self.biome_result
        revision = self.biome_draft_revision
        original_pixels = array("H", result.original_pixels)
        current_pixels = array("H", result.current_pixels)
        self.biome_draft_save_thread = QThread(self)
        self.biome_draft_save_worker = BiomeDraftSaveWorker(
            result.namespace,
            result.dimension,
            result.step,
            result.fingerprint,
            result.image.width(),
            result.image.height(),
            original_pixels,
            current_pixels,
            revision,
            quiet,
        )
        self.biome_draft_save_worker.moveToThread(self.biome_draft_save_thread)
        self.biome_draft_save_thread.started.connect(self.biome_draft_save_worker.run)
        self.biome_draft_save_worker.finished.connect(self.on_biome_draft_save_finished)
        self.biome_draft_save_worker.failed.connect(self.on_biome_draft_save_failed)
        self.biome_draft_save_worker.finished.connect(self.biome_draft_save_thread.quit)
        self.biome_draft_save_worker.failed.connect(self.biome_draft_save_thread.quit)
        self.biome_draft_save_thread.finished.connect(self.biome_draft_save_worker.deleteLater)
        self.biome_draft_save_thread.finished.connect(self.biome_draft_save_thread.deleteLater)
        self.biome_draft_save_thread.finished.connect(self.on_biome_draft_save_thread_finished)
        self.biome_draft_save_thread.start()
        if not quiet:
            self.status.showMessage("正在后台保存生物群系草稿...")

    def on_biome_draft_save_finished(self, count: int, revision: int, quiet: bool, namespace: str) -> None:
        diagnostics.log(f"生物群系草稿已保存: changed_pixels={count}")
        current_namespace = getattr(self.biome_result, "namespace", None) if self.biome_result else None
        if namespace == current_namespace and revision == self.biome_draft_revision:
            self.biome_draft_dirty = False
            self._biome_pending = bool(count)
        if not quiet:
            self.status.showMessage(f"已保存生物群系草稿：{count} 个像素")
        self.update_actions()

    def on_biome_draft_save_failed(self, message: str, _revision: int, quiet: bool, _namespace: str) -> None:
        diagnostics.log(f"生物群系草稿保存失败: {message}")
        if not quiet:
            QMessageBox.warning(self, "保存草稿失败", message)
        self.status.showMessage("生物群系草稿保存失败")
        self.update_actions()

    def on_biome_draft_save_thread_finished(self) -> None:
        self.biome_draft_save_thread = None
        self.biome_draft_save_worker = None
        pending = self.biome_draft_save_pending
        self.biome_draft_save_pending = None
        if pending and self.biome_result:
            QTimer.singleShot(0, lambda: self._start_biome_draft_save(quiet=pending[0]))

    def _draft_write_active(self):
        if self._thread_is_running(self.biome_draft_save_thread) or self.biome_draft_save_pending:
            self.status.showMessage("正在保存生物群系草稿，请稍后再试。", 4000)
            return True
        return False

    def reset_biome_edits(self) -> None:
        if self._draft_write_active():
            return
        if not self.biome_result:
            return
        result = QMessageBox.question(self, "重置生物群系草稿", "确定重置回加载存档时的生物群系状态吗？")
        if result != QMessageBox.StandardButton.Yes:
            return
        self.biome_autosave_timer.stop()
        dialog = self._show_modal_progress("重置生物群系草稿", "正在重置生物群系草稿...")
        dialog.setRange(0, 100)
        try:
            self.biome_view.reset_edits(
                progress=lambda percent, message: (
                    dialog.setValue(percent),
                    dialog.setLabelText(message),
                    self.status.showMessage(message),
                )
            )
            self.biome_autosave_timer.stop()
            biome_editor.clear_biome_draft(self.biome_result.namespace, self.biome_result.dimension, self.biome_result.step)
            self.biome_draft_dirty = False
            self._biome_pending = False
            self.status.showMessage("生物群系草稿已重置")
        finally:
            dialog.close()
        self.update_actions()

    def apply_biome_changes(self) -> None:
        if self._draft_write_active():
            return
        if not self.session or not self.session.info or not self.biome_result:
            QMessageBox.warning(self, "无法应用", "请先打开存档并加载生物群系。")
            return
        if not self.biome_view.has_changes():
            self.status.showMessage("没有需要应用的生物群系更改")
            return
        result = QMessageBox.question(self, "应用生物群系更改", "确定应用生物群系草稿？" + self.write_notice())
        if result != QMessageBox.StandardButton.Yes:
            return
        self.biome_autosave_timer.stop()
        self.biome_operation_dialog = self._show_modal_progress("应用生物群系更改", "正在写入生物群系...")
        self.biome_apply_thread = QThread(self)
        self.biome_apply_worker = BiomeApplyWorker(self.session, self.dimension, self.biome_result)
        self.biome_apply_worker.moveToThread(self.biome_apply_thread)
        self.biome_apply_thread.started.connect(self.biome_apply_worker.run)
        self.biome_apply_worker.progress.connect(self.on_biome_apply_progress)
        self.biome_apply_worker.finished.connect(self.on_biome_apply_finished)
        self.biome_apply_worker.failed.connect(self.on_biome_apply_failed)
        self.biome_apply_worker.finished.connect(self.biome_apply_thread.quit)
        self.biome_apply_worker.failed.connect(self.biome_apply_thread.quit)
        self.biome_apply_thread.finished.connect(self.biome_apply_worker.deleteLater)
        self.biome_apply_thread.finished.connect(self.biome_apply_thread.deleteLater)
        self.biome_apply_thread.finished.connect(lambda: setattr(self, "biome_apply_thread", None))
        self.biome_apply_thread.finished.connect(lambda: setattr(self, "biome_apply_worker", None))
        self.biome_apply_thread.start()

    def on_biome_apply_progress(self, percent: int, message: str) -> None:
        dialog = self.biome_operation_dialog
        if dialog is not None:
            dialog.setValue(percent)
            dialog.setLabelText(message)
        self.status.showMessage(message)

    def on_biome_apply_finished(self, written: int, skipped: int, changed: object) -> None:
        if self.biome_operation_dialog is not None:
            self.biome_operation_dialog.close()
            self.biome_operation_dialog = None
        self.biome_draft_dirty = False
        self._biome_pending = bool(skipped and self.biome_view.has_changes())
        changed_chunks = set(changed or [])
        invalidate_position_tiles(self.map_cache_namespace, self.dimension, changed_chunks)
        self.status.showMessage(f"生物群系已应用：写入 {written} 个区块，跳过 {skipped} 个区块")
        self.update_actions()

    def on_biome_apply_failed(self, message: str) -> None:
        if self.biome_operation_dialog is not None:
            self.biome_operation_dialog.close()
            self.biome_operation_dialog = None
        if self.biome_draft_dirty and self.settings.biome_auto_save_draft:
            self.biome_autosave_timer.start()
        QMessageBox.critical(self, "应用失败", message)
        self.update_actions()


