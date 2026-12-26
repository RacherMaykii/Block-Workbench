"""Session guards shared by navigation, close, save, and drag/drop."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from core.session import WorldSession
from core.settings import save_settings
from core.world_changes import revision
from core.world_save_paths import world_targets
from ui.host_tasks import run_io


class SessionActions:
    _io_busy = False
    _saved_revision = None
    _saved_once = False
    _biome_pending = False
    _score_pending = False
    _level_pending = False

    def session_info(self):
        return self.session.info if self.session else None

    def write_target(self):
        info = self.session_info()
        return "原存档" if info and not info.safe_operation_mode else "临时副本"

    def write_notice(self):
        if self.write_target() == "原存档":
            return "直接模式：立即写入原存档，关闭窗口不会撤销。"
        return "修改临时副本，保存后才写回原存档。"

    def write_result(self):
        return "已直接写入原存档" if self.write_target() == "原存档" else "已写入临时副本，尚未写回原存档"

    def unsaved_world(self):
        info = self.session_info()
        return bool(info and info.safe_operation_mode and getattr(info, "world_path", None) and revision(info.world_path) != self._saved_revision)

    def confirm_reload(self, title):
        choice = QMessageBox.StandardButton
        return QMessageBox.question(self, "重新读取" + title, "重新读取将放弃未应用的编辑，是否继续？",
                                    choice.Yes | choice.No, choice.No) == choice.Yes

    def pending_pages(self):
        names = []
        if self._level_pending:
            names.append("存档信息")
        if self._score_pending:
            names.append("计分板")
        if self._area_pending:
            names.append("常加载区域")
        if self._biome_pending:
            names.append("生物群系")
        bridge = getattr(self, "mcp_bridge", None)
        if bridge and self.session_info() and bridge.edits.draft_path().is_file():
            names.append("外部控制（MCP 编辑草稿）")
        return names

    def content_busy(self):
        if getattr(getattr(self, "mcp_bridge", None), "job", None) is not None:
            return True
        return self._io_busy or self.loading or any(self._thread_is_running(thread) for thread in (
            self.map_art_thread, self.map_art_cleanup_thread, self.portal_thread,
            self.biome_load_thread, self.biome_draft_save_thread, self.biome_apply_thread,
            self.chunk_copy_thread, self.chunk_paste_thread, self.chunk_delete_thread,
        ))

    def check_page_edits(self):
        if self._biome_pending and self.biome_result and not self.biome_view.has_changes():
            self._biome_pending = False
        return self.pending_pages()

    def can_replace_session(self, action):
        if self.content_busy() or self._plugin_tasks_pending():
            self.status.showMessage("请等待当前任务完成。", 4000)
            return False
        if not self.session_info():
            return True
        focus = QApplication.focusWidget()
        if focus and self.isAncestorOf(focus):
            focus.clearFocus()
        pending = self.check_page_edits()
        dirty = self.unsaved_world()
        if not pending and not dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle(action)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"{self.session.info.original_path.name} 有未完成的修改")
        details = []
        if dirty:
            details.append("临时副本有修改尚未保存回原存档。")
        if pending:
            details.append("、".join(pending) + " 有未应用的编辑。请返回相应页面处理，全局保存不包含这些编辑。")
        details.append(f"放弃后将{action}。已经写入原存档的内容不会撤销。")
        box.setInformativeText("\n".join(details))
        save = None
        if dirty and not pending:
            save = box.addButton("保存并继续", QMessageBox.ButtonRole.AcceptRole)
        drop = box.addButton("放弃未保存修改", QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("返回编辑", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if save is not None and box.clickedButton() is save:
            return bool(self.save_world())
        return box.clickedButton() is drop and not self.content_busy()

    def close_world(self):
        if not self.session_info() or not self.can_replace_session("关闭存档"):
            return
        if not self.stop_worker():
            return
        self.biome_autosave_timer.stop()
        try:
            run_io(self, "正在关闭存档", lambda: self.session.clear_temporary_session(include_caches=False))
        except Exception as exc:
            QMessageBox.critical(self, "关闭失败", str(exc))
            return
        self.session = None
        self.rendering = False
        self.progress.hide()
        self.reset_session_content_state()
        self.coord_label.setText("未打开存档")
        self.switch_module(0)
        self.refresh_recent()

    def new_world(self):
        from core.world_creation import create_world
        from ui.new_world_dialog import NewWorldDialog

        if self.content_busy() or self.rendering:
            self.status.showMessage("请等待当前任务完成。", 4000)
            return
        dialog = NewWorldDialog(self, self._dialog_directory("new_world_dir"))
        try:
            while dialog.exec():
                parent, options = dialog.directory, dialog.options
                try:
                    path = run_io(self, "正在创建并验证存档", lambda: create_world(parent, options))
                except Exception as exc:
                    QMessageBox.critical(self, "创建存档失败", str(exc))
                    continue
                self._remember_dialog_path("new_world_dir", parent)
                self.remember_world(path)
                self.refresh_recent()
                self.status.showMessage(f"已创建存档：{path}", 8000)
                if dialog.auto_open.isChecked():
                    self.open_session_only(path)
                    if self.session_info() and self.session.info.original_path == path:
                        self.switch_module(1)
                        self._start_chunk_preview()
                return
        finally:
            dialog.deleteLater()

    def browse_world(self):
        if self.session_info():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.session.info.original_path)))

    def remember_world(self, path):
        path = Path(path)
        self.settings.recent_worlds = [str(path)] + [
            p for p in self.settings.recent_worlds if Path(p) != path][:7]
        self.persist_workspace()

    def persist_workspace(self):
        try:
            save_settings(self.settings)
        except OSError as exc:
            self.status.showMessage(f"无法保存偏好：{exc}", 5000)

    def open_session_only(self, world: Path) -> None:
        if not (world / "level.dat").is_file() or not (world / "db").is_dir():
            QMessageBox.warning(self, "无法打开", "未找到有效存档，请检查目录。")
            return
        safe = self.settings.safe_operation_mode
        if not safe and QMessageBox.question(
            self, "直接编辑原存档", f"将直接修改以下存档，关闭不会撤销修改。请确认已备份。\n{world}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        ) != QMessageBox.StandardButton.Yes:
            return
        if not self.can_replace_session("切换存档") or not self.stop_worker():
            return
        self.rendering = False
        self.progress.hide()
        self.biome_autosave_timer.stop()
        self.set_loading(True, "正在打开存档")
        session = WorldSession()
        try:
            method = session.open_world_copy if safe else session.open_world_direct
            _, dimension = run_io(self, "正在复制并验证存档" if safe else "正在打开原存档", lambda: method(world))
            self.session, self.dimension = session, dimension
            self._saved_revision = revision(session.info.world_path)
            self.reset_session_content_state(world.name)
            self.remember_world(session.info.original_path)
            self.load_level_dat_info(reset_default=True)
        except Exception as exc:
            QMessageBox.critical(self, "打开失败", str(exc))
            if self.biome_draft_dirty and self.settings.biome_auto_save_draft:
                self.biome_autosave_timer.start()
            return
        finally:
            self.set_loading(False)
        self.status.showMessage(self.write_notice(), 6000)

    def save_world(self):
        return self._save_session(False)

    def save_world_as(self):
        return self._save_session(True)

    def _save_session(self, export):
        info = self.session_info()
        if not info or self._plugin_tasks_pending():
            return False
        if self.content_busy():
            self.status.showMessage("请等待当前任务完成后再保存。", 4000)
            return False
        if not export and not info.safe_operation_mode:
            self.status.showMessage("直接模式下无需保存回原存档。", 4000)
            return False
        focus = QApplication.focusWidget()
        if focus and self.isAncestorOf(focus):
            focus.clearFocus()
        pending = self.check_page_edits()
        if pending:
            QMessageBox.information(self, "还有未应用的编辑", "请先处理以下页面的编辑：\n" + "、".join(pending))
            return False
        title = "另存为" if export else "保存回原存档"
        if export:
            path = QFileDialog.getExistingDirectory(self, "选择新存档的父目录", self._dialog_directory("save_as_dir"))
            if not path:
                return False
            parent = Path(path)
            target = next(world_targets(info.original_path, parent))
            note = "后续保存将写入新存档。" if info.safe_operation_mode else "完成后仍直接编辑原存档。"
            if QMessageBox.question(self, title, f"将在以下位置新建文件夹：\n{target}\n\n遇到重名会自动编号。{note}",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return False
            self._remember_dialog_path("save_as_dir", path)
        if not self._confirm_save_with_db_size_warning(title):
            return False
        if not self.stop_worker():
            return False
        self.rendering = False
        self.set_loading(True, title)
        try:
            if export:
                saved = run_io(self, "正在创建存档副本", lambda: self.session.save_as(parent))
            else:
                run_io(self, "正在校验并保存原存档", self.session.save_to_original)
        except Exception as exc:
            self.set_loading(False)
            if export:
                QMessageBox.critical(self, "另存为失败", str(exc))
            elif QMessageBox.question(self, "保存失败", f"{exc}\n是否另存为？") == QMessageBox.StandardButton.Yes:
                return self.save_world_as()
            return False
        self._saved_revision = revision(info.world_path)
        self._saved_once = True
        if export:
            self.mcp_bridge.reset_world()
            self.remember_world(saved)
        self.set_loading(False)
        self.more_functions_page.broadcast("on_world_saved")
        if export:
            QMessageBox.information(self, "另存为完成", f"已新建：{saved}\n{note}")
        else:
            self.status.showMessage("已保存回原存档", 5000)
        return True
