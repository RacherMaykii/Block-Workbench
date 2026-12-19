from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidgetItem, QMenu, QMessageBox

from core.player_data import PlayerEntry, clear_players, delete_player, scan_players
from ui.host_tasks import run_io
from ui.player_dialog import PlayerDialog


class PlayerActionsMixin:
    def load_players(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法读取", "请先打开一个存档。")
            return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再读取玩家。")
                return
            self.rendering = False
        try:
            self.session.close_for_raw_access()
            path = self.session.info.world_path
            self.player_entries = run_io(self, "正在读取玩家", lambda: scan_players(path))
            self.populate_player_list()
            self.status.showMessage(f"已读取 {len(self.player_entries)} 个玩家记录")
        except Exception as exc:
            self.player_count_label.setText("读取失败")
            QMessageBox.critical(self, "读取玩家失败", str(exc))
        self.update_actions()

    def populate_player_list(self) -> None:
        self.player_list.clear()
        local_players = [player for player in self.player_entries if player.is_local]
        other_players = [player for player in self.player_entries if not player.is_local]
        if local_players:
            self.player_list.addItem(self._player_header_item("Local Player"))
            for player in local_players:
                self.player_list.addItem(self._player_item(player))
        if other_players:
            self.player_list.addItem(self._player_header_item("其他玩家"))
            for player in other_players:
                self.player_list.addItem(self._player_item(player))
        self.player_count_label.setText(f"{len(self.player_entries)} 个")

    def _player_header_item(self, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setData(Qt.ItemDataRole.UserRole, None)
        return item

    def _player_item(self, player: PlayerEntry) -> QListWidgetItem:
        status = "可解析" if player.parsed else "无法解析"
        inv = f"{len(player.inventory)} 件物品" if player.parsed else "无详情"
        item = QListWidgetItem(f"{player.key_text}\n{status} | {inv}")
        item.setData(Qt.ItemDataRole.UserRole, player.key)
        return item

    def _selected_player(self, item: QListWidgetItem | None = None) -> PlayerEntry | None:
        row = item or self.player_list.currentItem()
        if row is None:
            return None
        key = row.data(Qt.ItemDataRole.UserRole)
        if key is None:
            return None
        return next((player for player in self.player_entries if player.key == key), None)

    def open_player_dialog(self, item: QListWidgetItem) -> None:
        if not self.session or not self.session.info:
            return
        player = self._selected_player(item)
        if player is None:
            return
        if player.parsed and not self.resource_pack_panel.prompt_if_needed():
            return
        from core.player_data import restore_player_from_raw
        editable = restore_player_from_raw(player) if player.parsed else player
        dialog = PlayerDialog(self.session.info.world_path, editable, self)
        dialog.exec()
        if dialog.written:
            self.load_players()
        self.update_actions()

    def show_player_context_menu(self, pos) -> None:
        player = self._selected_player(self.player_list.itemAt(pos))
        if player is None or not self.session or not self.session.info:
            return
        menu = QMenu(self)
        delete_action = menu.addAction("删除选中玩家")
        chosen = menu.exec(self.player_list.mapToGlobal(pos))
        if chosen != delete_action:
            return
        result = QMessageBox.question(self, "删除玩家", f"确定删除玩家记录“{player.key_text}”吗？{self.write_notice()}")
        if result != QMessageBox.StandardButton.Yes:
            return
        try:
            self.session.close_for_raw_access()
            delete_player(self.session.info.world_path, player.key)
            self.load_players()
            self.status.showMessage(f"已删除玩家 {player.key_text}")
        except Exception as exc:
            QMessageBox.critical(self, "删除失败", str(exc))

    def clear_all_players(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法清空", "请先打开一个存档。")
            return
        result = QMessageBox.question(self, "清空玩家", f"确定删除所有玩家记录吗？包括 local player。{self.write_notice()}")
        if result != QMessageBox.StandardButton.Yes:
            return
        try:
            self.session.close_for_raw_access()
            count = clear_players(self.session.info.world_path)
            self.player_entries = []
            self.populate_player_list()
            self.status.showMessage(f"已清空 {count} 个玩家记录")
        except Exception as exc:
            QMessageBox.critical(self, "清空失败", str(exc))


