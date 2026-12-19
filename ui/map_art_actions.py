from __future__ import annotations

from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QSize, QThread, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QInputDialog, QListWidgetItem, QMenu, QMessageBox

from core import diagnostics
from core.cache_manager import invalidate_position_tiles
from core.map_art import MapArtCleanupPlan, MapArtEntry, delete_map_art_records, load_map_art_image, replace_map_art
from core.player_data import PlayerEntry, add_filled_map_to_player, scan_players
from ui.map_art_cleanup_dialog import MapArtCleanupDialog
from ui.map_art_dialog import MapArtDialog
from ui.map_art_import_dialog import MapArtPackageImportDialog
from ui.workers import MapArtCleanupWorker, MapArtScanWorker


class MapArtActionsMixin:
    def import_map_art_package(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法导入", "请先打开一个存档。")
            return
        try:
            self.session.close_for_raw_access()
        except Exception as exc:
            QMessageBox.critical(self, "准备失败", str(exc))
            return
        dialog = MapArtPackageImportDialog(
            self.session.info.world_path,
            self.dimension,
            self._dialog_directory("map_art_package_import_dir"),
            self,
        )
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.import_result is None:
            return
        if dialog.file_edit.text():
            self._remember_dialog_path("map_art_package_import_dir", dialog.file_edit.text())
        result = dialog.import_result
        changed_chunks = set(result.changed_chunks)
        invalidate_position_tiles(self.map_cache_namespace, self.dimension, changed_chunks)
        for cx, cz in changed_chunks:
            self.map_view.remove_tile(cx, cz)
        self.status.showMessage(
            f"已导入 {len(result.map_ids)} 张锁定地图并生成 {len(result.chest_positions)} 个箱子；{self.write_result()}"
        )
        self.start_map_art_scan()

    def start_map_art_scan(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法读取", "请先打开一个存档。")
            return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再读取地图画。")
                return
            self.rendering = False
        try:
            self.session.close_for_raw_access()
        except Exception as exc:
            QMessageBox.critical(self, "准备失败", str(exc))
            return
        self.map_art_list.clear()
        self.map_art_entries = []
        self.map_art_count_label.setText("读取中")
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.status.showMessage("正在读取地图画")
        self.map_art_thread = QThread(self)
        self.map_art_worker = MapArtScanWorker(self.session.info.world_path, include_empty=self.show_empty_map_art.isChecked())
        self.map_art_worker.moveToThread(self.map_art_thread)
        self.map_art_thread.started.connect(self.map_art_worker.run)
        self.map_art_worker.progress.connect(self.on_map_art_progress)
        self.map_art_worker.finished.connect(self.on_map_art_loaded)
        self.map_art_worker.failed.connect(self.on_map_art_failed)
        self.map_art_worker.finished.connect(self.map_art_thread.quit)
        self.map_art_worker.failed.connect(self.map_art_thread.quit)
        self.map_art_thread.finished.connect(lambda: setattr(self, "map_art_thread", None))
        self.map_art_thread.finished.connect(self.map_art_thread.deleteLater)
        self.map_art_thread.start()
        self.update_actions()

    def on_map_art_progress(self, percent: int, message: str) -> None:
        self.progress.setVisible(True)
        self.progress.setValue(percent)
        self.status.showMessage(message)

    def on_map_art_loaded(self, entries: object) -> None:
        self.map_art_entries = list(entries)
        self.progress.setVisible(False)
        self.map_art_count_label.setText(f"{len(self.map_art_entries)} 张")
        self.populate_map_art_list()
        self.status.showMessage(f"已读取 {len(self.map_art_entries)} 张地图画")
        self.update_actions()

    def on_map_art_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.map_art_count_label.setText("读取失败")
        self.status.showMessage("")
        QMessageBox.critical(self, "读取地图画失败", message)
        self.update_actions()

    def populate_map_art_list(self) -> None:
        self.update_map_art_icon_size()
        self.map_art_list.clear()
        query = self.map_art_search.text().strip().lower() if hasattr(self, "map_art_search") else ""
        for index, entry in enumerate(self.map_art_entries):
            if query and query not in entry.key_text.lower():
                continue
            item = QListWidgetItem(entry.key_text)
            item.setIcon(QIcon(QPixmap.fromImage(entry.image).scaled(
                self.map_art_list.iconSize(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )))
            item.setData(Qt.ItemDataRole.UserRole, index)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            item.setSizeHint(QSize(self.map_art_list.gridSize().width(), self.map_art_list.gridSize().height()))
            self.map_art_list.addItem(item)
        self.update_actions()

    def open_map_art_dialog(self, item: QListWidgetItem) -> None:
        if getattr(self, "map_art_batch_mode", None) and self.map_art_batch_mode.isChecked():
            self.update_actions()
            return
        if not self.session or not self.session.info:
            return
        index = int(item.data(Qt.ItemDataRole.UserRole))
        entry = self.map_art_entries[index]
        image, color_length = load_map_art_image(self.session.info.world_path, entry.key)
        dialog = MapArtDialog(entry.key_text, image, self)
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.replacement_colors is None or dialog.replacement_image is None:
            return
        try:
            self.session.close_for_raw_access()
            replace_map_art(self.session.info.world_path, entry.key, dialog.replacement_colors, lock_map=dialog.lock_map)
            self.map_art_entries[index] = MapArtEntry(entry.key, entry.key_text, dialog.replacement_image, color_length)
            self.populate_map_art_list()
            lock_text = "已锁定" if dialog.lock_map else "未锁定"
            self.status.showMessage(f"已替换 {entry.key_text}（{lock_text}），{self.write_result()}")
        except Exception as exc:
            QMessageBox.critical(self, "替换失败", str(exc))

    def on_map_art_replaced(self, key: bytes, image: object) -> None:
        """Refresh the cached thumbnail when another dialog replaces a map record."""
        for index, entry in enumerate(self.map_art_entries):
            if entry.key != key:
                continue
            self.map_art_entries[index] = MapArtEntry(entry.key, entry.key_text, image, entry.color_length)
            self.populate_map_art_list()
            break
        self.status.showMessage(f"已替换 {key.decode('utf-8', errors='replace')}，{self.write_result()}")

    def on_map_art_batch_mode_changed(self, checked: bool) -> None:
        self.map_art_list.clearSelection()
        self.map_art_list.setSelectionMode(
            QAbstractItemView.SelectionMode.MultiSelection if checked else QAbstractItemView.SelectionMode.SingleSelection
        )
        self.update_actions()

    def selected_map_art_entries(self) -> list[MapArtEntry]:
        entries: list[MapArtEntry] = []
        for item in self.map_art_list.selectedItems():
            index = item.data(Qt.ItemDataRole.UserRole)
            if index is None:
                continue
            try:
                entries.append(self.map_art_entries[int(index)])
            except Exception:
                pass
        return entries

    def show_map_art_context_menu(self, pos) -> None:
        item = self.map_art_list.itemAt(pos)
        if item is None:
            return
        if not (self.map_art_batch_mode.isChecked() and item.isSelected()):
            self.map_art_list.clearSelection()
            item.setSelected(True)
            self.map_art_list.setCurrentItem(item)
        menu = QMenu(self)
        send_action = menu.addAction("发送到玩家背包")
        menu.addSeparator()
        delete_action = menu.addAction("删除地图画")
        self.more_functions_page.extend_menu(menu, "map_art.context_menu")
        chosen = menu.exec(self.map_art_list.viewport().mapToGlobal(pos))
        if chosen == send_action:
            self.send_selected_map_art_to_player()
        elif chosen == delete_action:
            self.delete_selected_map_art()

    def send_selected_map_art_to_player(self) -> None:
        if not self.session or not self.session.info:
            return
        entries = self.selected_map_art_entries()
        if not entries:
            QMessageBox.information(self, "未选择地图画", "请先选择要发送的地图画。")
            return
        if len(entries) != 1:
            QMessageBox.information(self, "只能发送一张", "请只选择一张地图画发送到玩家背包。")
            return
        entry = entries[0]
        map_id = self._map_art_id(entry)
        if map_id is None:
            QMessageBox.warning(self, "无法发送", f"无法从 {entry.key_text} 解析地图 ID。")
            return
        try:
            from ui.host_tasks import run_io
            path = self.session.info.world_path
            players = run_io(self, "正在读取目标玩家", lambda: scan_players(path))
        except Exception as exc:
            QMessageBox.critical(self, "读取玩家失败", str(exc))
            return
        available_players = [player for player in players if player.parsed]
        if not available_players:
            QMessageBox.information(self, "没有可用玩家", "当前存档没有可解析的玩家记录。")
            return
        labels = [self._player_choice_label(player) for player in available_players]
        choice, ok = QInputDialog.getItem(self, "发送到玩家背包", "选择目标玩家：", labels, 0, False)
        if not ok or not choice:
            return
        player = available_players[labels.index(choice)]
        try:
            player = add_filled_map_to_player(self.session.info.world_path, player.key, map_id)
            self.player_entries = players
            for index, existing in enumerate(self.player_entries):
                if existing.key == player.key:
                    self.player_entries[index] = player
                    break
            self.populate_player_list()
            self.status.showMessage(f"已将 {entry.key_text} 发送到 {player.key_text} 的背包")
        except Exception as exc:
            QMessageBox.critical(self, "发送失败", str(exc))

    def _map_art_id(self, entry: MapArtEntry) -> int | None:
        for text in (entry.key_text, entry.key.decode("utf-8", errors="ignore")):
            if text.startswith("map_"):
                try:
                    return int(text.split("_", 1)[1])
                except ValueError:
                    continue
        return None

    def _player_choice_label(self, player: PlayerEntry) -> str:
        prefix = "Local Player" if player.is_local else "玩家"
        return f"{prefix} | {player.key_text}"

    def export_selected_map_art(self) -> None:
        if not self.session or not self.session.info:
            return
        entries = self.selected_map_art_entries()
        if not entries:
            QMessageBox.information(self, "未选择地图画", "请先选择要导出的地图画。")
            return
        result = QMessageBox.question(self, "导出地图画", f"确定导出选中的 {len(entries)} 张地图画吗？")
        if result != QMessageBox.StandardButton.Yes:
            return
        folder = QFileDialog.getExistingDirectory(self, "选择导出文件夹", self._dialog_directory("map_art_export_dir"))
        if not folder:
            return
        self._remember_dialog_path("map_art_export_dir", folder)
        target_dir = Path(folder)
        exported = 0
        failed: list[str] = []
        started = perf_counter()
        operation_id = diagnostics.log_operation_start(
            "map_art_export",
            {
                "selected_map_ids_count": len(entries),
                "export_format": "png",
                "output_path_hash": diagnostics.hash_text(str(target_dir)),
            },
            "map_art",
        )
        try:
            self.session.close_for_raw_access()
            for entry in entries:
                image, _ = load_map_art_image(self.session.info.world_path, entry.key)
                name = self._safe_export_name(entry.key_text)
                if image.save(str(target_dir / f"{name}.png"), "PNG"):
                    exported += 1
                else:
                    failed.append(entry.key_text)
            diagnostics.log_operation_summary(
                operation_id,
                True,
                perf_counter() - started,
                {"images_exported": exported, "failed_map_ids": failed, "selected_map_ids_count": len(entries)},
                module="map_art",
            )
            self.status.showMessage(f"已导出 {exported} 张地图画")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def delete_selected_map_art(self) -> None:
        if not self.session or not self.session.info:
            return
        entries = self.selected_map_art_entries()
        if not entries:
            QMessageBox.information(self, "未选择地图画", "请先选择要删除的地图画。")
            return
        result = QMessageBox.question(self, "删除地图画", f"确定删除选中的 {len(entries)} 条 map_* 地图画记录吗？{self.write_notice()}")
        if result != QMessageBox.StandardButton.Yes:
            return
        try:
            self.session.close_for_raw_access()
            keys = [entry.key for entry in entries]
            deleted = delete_map_art_records(self.session.info.world_path, keys, compact=True)
            key_set = set(keys)
            self.map_art_entries = [entry for entry in self.map_art_entries if entry.key not in key_set]
            self.populate_map_art_list()
            self.map_art_count_label.setText(f"{len(self.map_art_entries)} 张")
            self.status.showMessage(f"已删除 {deleted} 张地图画，{self.write_result()}")
        except Exception as exc:
            QMessageBox.critical(self, "删除失败", str(exc))

    def start_map_art_cleanup(self, mode: str) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法检测", "请先打开一个存档。")
            return
        if self._thread_is_running(self.map_art_cleanup_thread):
            return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再检测地图画。")
                return
            self.rendering = False
        try:
            self.session.close_for_raw_access()
        except Exception as exc:
            QMessageBox.critical(self, "准备失败", str(exc))
            return
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.status.showMessage("正在检测地图画")
        self.map_art_cleanup_thread = QThread(self)
        self.map_art_cleanup_worker = MapArtCleanupWorker(self.session.info.world_path, mode)
        self.map_art_cleanup_worker.moveToThread(self.map_art_cleanup_thread)
        self.map_art_cleanup_thread.started.connect(self.map_art_cleanup_worker.run)
        self.map_art_cleanup_worker.progress.connect(self.on_map_art_progress)
        self.map_art_cleanup_worker.finished.connect(self.on_map_art_cleanup_ready)
        self.map_art_cleanup_worker.failed.connect(self.on_map_art_cleanup_failed)
        self.map_art_cleanup_worker.finished.connect(self.map_art_cleanup_thread.quit)
        self.map_art_cleanup_worker.failed.connect(self.map_art_cleanup_thread.quit)
        self.map_art_cleanup_thread.finished.connect(lambda: setattr(self, "map_art_cleanup_thread", None))
        self.map_art_cleanup_thread.finished.connect(self.map_art_cleanup_thread.deleteLater)
        self.map_art_cleanup_thread.start()
        self.update_actions()

    def on_map_art_cleanup_ready(self, plan: MapArtCleanupPlan) -> None:
        self.progress.setVisible(False)
        self.update_actions()
        if not self.session or not self.session.info:
            return
        if not plan.candidates:
            QMessageBox.information(
                self,
                "没有可删除地图画",
                f"没有找到空白地图。\n"
                f"全部地图：{plan.total_maps} 张；空白：{plan.blank_maps} 张。",
            )
            self.status.showMessage("地图画清理检测完成，没有可删除项")
            return
        dialog = MapArtCleanupDialog(plan, self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            self.status.showMessage("已取消地图画清理")
            return
        try:
            self.session.close_for_raw_access()
            list_was_loaded = bool(self.map_art_entries)
            keys = [entry.key for entry in plan.candidates]
            deleted = delete_map_art_records(self.session.info.world_path, keys, compact=True)
            key_set = set(keys)
            self.map_art_entries = [entry for entry in self.map_art_entries if entry.key not in key_set]
            self.populate_map_art_list()
            self.map_art_count_label.setText(f"{len(self.map_art_entries)} 张" if list_was_loaded else "清理完成")
            self.status.showMessage(f"已删除 {deleted} 张地图画，{self.write_result()}")
        except Exception as exc:
            QMessageBox.critical(self, "删除失败", str(exc))

    def on_map_art_cleanup_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        self.status.showMessage("")
        QMessageBox.critical(self, "检测失败", message)
        self.update_actions()

    def _safe_export_name(self, name: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)
        return safe or "map_art"

    def update_map_art_icon_size(self) -> None:
        if not hasattr(self, "map_art_list"):
            return
        width = 164
        self.map_art_list.setIconSize(QSize(width, width))
        self.map_art_list.setGridSize(QSize(width + 30, width + 52))

