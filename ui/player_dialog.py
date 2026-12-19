from __future__ import annotations

from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QVBoxLayout,
    QWidget,
)

from core import diagnostics
from core.item_icons import icon_for_item
from core.map_art import create_map_art, load_map_art_image, replace_map_art
from core.map_art_flags import item_locator_enabled, set_item_locator
from core.player_data import (
    InventoryItem,
    PlayerEntry,
    add_filled_map_to_player,
    clear_inventory_item,
    map_key_candidates,
    restore_player_from_raw,
    save_player,
)
from ui.add_map_art_dialog import AddMapArtDialog
from ui.map_art_dialog import MapArtDialog
from ui.nbt_tree import apply_tree_item_edit, begin_tree_value_edit, populate_nbt_tree


class PlayerDialog(QDialog):
    def __init__(self, world_path: Path, player: PlayerEntry, parent=None) -> None:
        super().__init__(parent)
        self.world_path = world_path
        self.player = player
        started = perf_counter()
        operation_id = diagnostics.log_operation_start(
            "player_read",
            {
                "world_path": world_path,
                "player_id_hash": diagnostics.hash_bytes(player.key),
                "display_name_safe": player.key_text if len(player.key_text) < 64 else "<long>",
                "is_local_player": player.is_local,
            },
            "player",
        )
        self.setWindowTitle(f"玩家 - {player.key_text}")
        self.resize(1120, 680)

        root = QVBoxLayout(self)
        title = QLabel(player.key_text)
        title.setObjectName("panelTitle")
        root.addWidget(title)
        if not player.parsed:
            diagnostics.log_operation_summary(
                operation_id,
                False,
                perf_counter() - started,
                {
                    "player_id_hash": diagnostics.hash_bytes(player.key),
                    "is_local_player": player.is_local,
                    "local_player_decode_failed": player.is_local,
                    "fallback": "raw_read_only",
                    "ui_state": "not_editable",
                },
                errors=[player.error],
                module="player",
            )
            error = QLabel(f"该玩家记录无法解析：{player.error}")
            error.setWordWrap(True)
            root.addWidget(error)
            return
        diagnostics.log_operation_summary(
            operation_id,
            True,
            perf_counter() - started,
            {
                "player_id_hash": diagnostics.hash_bytes(player.key),
                "is_local_player": player.is_local,
                "inventory_items_count": len(player.inventory),
                "ender_chest_items_count": sum(1 for item in player.inventory if item.source == "EnderChestInventory"),
                "position_dimension": "unknown",
                "position_chunk": "unknown",
                "game_mode": "unknown",
                "decode_warnings": [],
            },
            module="player",
        )

        body = QHBoxLayout()
        root.addLayout(body, 1)
        self.detail_tree = QTreeWidget()
        self.detail_tree.setObjectName("levelTree")
        self.detail_tree.setHeaderLabels(["字段", "值"])
        self.detail_tree.itemChanged.connect(self.on_tree_item_changed)
        self.detail_tree.itemDoubleClicked.connect(lambda item, column: begin_tree_value_edit(self.detail_tree, item, column))
        body.addWidget(self.detail_tree, 1)

        right = QVBoxLayout()
        body.addLayout(right, 1)
        inv_title = QLabel("物品栏")
        inv_title.setObjectName("panelTitle")
        right.addWidget(inv_title)
        self.inventory_list = QListWidget()
        self.inventory_list.setObjectName("inventoryGrid")
        self.inventory_list.setViewMode(QListView.ViewMode.IconMode)
        self.inventory_list.setIconSize(QSize(36, 36))
        self.inventory_list.setGridSize(QSize(56, 56))
        self.inventory_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.inventory_list.setMovement(QListView.Movement.Static)
        self.inventory_list.itemClicked.connect(self.open_inventory_item)
        self.inventory_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.inventory_list.customContextMenuRequested.connect(self.show_inventory_menu)
        right.addWidget(self.inventory_list, 2)

        item_title = QLabel("物品详情")
        item_title.setObjectName("panelTitle")
        right.addWidget(item_title)
        self.item_tree = QTreeWidget()
        self.item_tree.setObjectName("levelTree")
        self.item_tree.setHeaderLabels(["字段", "值"])
        self.item_tree.itemChanged.connect(self.on_tree_item_changed)
        self.item_tree.itemDoubleClicked.connect(lambda item, column: begin_tree_value_edit(self.item_tree, item, column))
        right.addWidget(self.item_tree, 1)

        button_row = QHBoxLayout()
        self.restore_button = QPushButton("恢复默认")
        self.restore_button.setObjectName("panelButton")
        self.restore_button.clicked.connect(self.restore_defaults)
        self.save_button = QPushButton("保存玩家")
        self.save_button.setObjectName("primaryButton")
        self.save_button.clicked.connect(self.save_player_changes)
        button_row.addWidget(self.restore_button)
        button_row.addWidget(self.save_button)
        root.addLayout(button_row)

        self.populate_all()

    def populate_all(self) -> None:
        if self.player.root is not None:
            populate_nbt_tree(self.detail_tree, f"{self.player.key_text} [{len(self.player.root)} entries]", self.player.root, max_depth=3)
        self.populate_inventory()
        self.item_tree.clear()

    def populate_inventory(self) -> None:
        self.inventory_list.clear()
        for index, item in enumerate(self.player.inventory):
            icon_path = icon_for_item(item.name, item.damage)
            row = QListWidgetItem("")
            row.setSizeHint(QSize(56, 56))
            row.setToolTip(f"{item.name}\n{item.source} #{item.slot}\n数量: {item.count}\nDamage: {item.damage}")
            row.setData(Qt.ItemDataRole.UserRole, index)
            self.inventory_list.addItem(row)
            self.inventory_list.setItemWidget(row, self._inventory_cell(icon_path, str(item.count) if item.count > 1 else ""))
        add_row = QListWidgetItem("")
        add_row.setSizeHint(QSize(56, 56))
        add_row.setToolTip("添加物品")
        add_row.setData(Qt.ItemDataRole.UserRole, "add")
        self.inventory_list.addItem(add_row)
        self.inventory_list.setItemWidget(add_row, self._inventory_cell(None, "", add=True))

    def _inventory_cell(self, icon_path: Path | None, count_text: str, add: bool = False) -> QWidget:
        cell = QFrame()
        cell.setObjectName("inventoryCell")
        cell.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QGridLayout(cell)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        icon_label = QLabel("+" if add else "")
        icon_label.setObjectName("inventoryAddIcon" if add else "inventoryIcon")
        icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if icon_path:
            icon_label.setPixmap(
                QPixmap(str(icon_path)).scaled(
                    32,
                    32,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
            )
        layout.addWidget(icon_label, 0, 0, 2, 2)
        if count_text:
            count = QLabel(count_text)
            count.setObjectName("inventoryCount")
            count.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
            count.setMinimumWidth(22)
            layout.addWidget(count, 1, 1)
            count.raise_()
        return cell

    def on_tree_item_changed(self, item, column: int) -> None:
        tree = self.sender()
        if isinstance(tree, QTreeWidget):
            if apply_tree_item_edit(tree, item, column):
                self._dirty = True

    def open_inventory_item(self, row: QListWidgetItem) -> None:
        data = row.data(Qt.ItemDataRole.UserRole)
        if data == "add":
            self.show_add_item_menu(row)
            return
        item = self.player.inventory[int(data)]
        if item.is_map:
            self.open_inventory_map(item)
            return
        if item.name == "minecraft:empty_map":
            QMessageBox.information(self, "空地图", "这是空白地图，还没有地图画内容；请先用“添加地图画”生成一张。")
            return
        populate_nbt_tree(self.item_tree, item.name, item.raw, max_depth=4)

    def open_inventory_map(self, item: InventoryItem) -> None:
        for key in map_key_candidates(item):
            try:
                image, _ = load_map_art_image(self.world_path, key)
            except Exception:
                continue
            self.edit_inventory_map(item, key, image)
            return
        QMessageBox.information(self, "未找到地图画", "没有在当前存档中找到该物品对应的 map_* 地图画数据。")

    def edit_inventory_map(self, item: InventoryItem, key: bytes, image: QImage) -> None:
        dialog = MapArtDialog(key.decode("utf-8", errors="replace"), image, self, item=item)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.replacement_colors is None or dialog.replacement_image is None:
            return
        try:
            replace_map_art(self.world_path, key, dialog.replacement_colors, lock_map=dialog.lock_map)
        except Exception as exc:
            QMessageBox.critical(self, "替换失败", str(exc))
            return
        locator_changed = item_locator_enabled(item.raw) != dialog.locator_map
        if locator_changed:
            set_item_locator(item.raw, dialog.locator_map)
            self._dirty = True
        self.notify_map_art_replaced(key, dialog.replacement_image)
        if locator_changed:
            self.populate_all()
        lock_text = "已锁定" if dialog.lock_map else "未锁定"
        locator_text = "定位" if dialog.locator_map else "非定位"
        QMessageBox.information(
            self, "替换完成", f"地图画已替换（{lock_text}，{locator_text}）；定位标记需保存玩家后生效。"
        )

    def notify_map_art_replaced(self, key: bytes, image: QImage) -> None:
        parent = self.parent()
        handler = getattr(parent, "on_map_art_replaced", None)
        if callable(handler):
            handler(key, image)

    def show_inventory_menu(self, pos) -> None:
        row = self.inventory_list.itemAt(pos)
        if row is None:
            return
        data = row.data(Qt.ItemDataRole.UserRole)
        if data == "add":
            self.show_add_item_menu(row)
            return
        item = self.player.inventory[int(data)]
        menu = QMenu(self)
        delete_action = menu.addAction("删除该物品")
        chosen = menu.exec(self.inventory_list.mapToGlobal(pos))
        if chosen != delete_action:
            return
        clear_inventory_item(item)
        self._dirty = True
        self.populate_inventory()
        self.item_tree.clear()

    def show_add_item_menu(self, row: QListWidgetItem) -> None:
        menu = QMenu(self)
        map_action = menu.addAction("地图画")
        rect = self.inventory_list.visualItemRect(row)
        chosen = menu.exec(self.inventory_list.viewport().mapToGlobal(rect.bottomLeft()))
        if chosen == map_action:
            self.add_map_art_item()

    _dirty = False
    written = False

    def reject(self):
        if self._dirty:
            choice = QMessageBox.StandardButton
            if QMessageBox.question(self, "玩家修改未保存", "放弃尚未保存的玩家修改？",
                                    choice.Yes | choice.No, choice.No) != choice.Yes:
                return
        super().reject()

    def add_map_art_item(self) -> None:
        if self._dirty:
            QMessageBox.information(self, "玩家修改未保存", "请先保存玩家修改，再添加地图画。")
            return
        dialog = AddMapArtDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.colors is None:
            return
        try:
            map_id, _ = create_map_art(self.world_path, dialog.colors)
            self.player = add_filled_map_to_player(self.world_path, self.player.key, map_id)
            self.written = True
            self.populate_all()
            QMessageBox.information(self, "添加完成", "地图画已创建，并已加入目标玩家物品栏。")
        except Exception as exc:
            QMessageBox.critical(self, "添加失败", str(exc))

    def _dialog_directory(self, field_name: str) -> str:
        parent = self.parent()
        helper = getattr(parent, "_dialog_directory", None)
        if callable(helper):
            return helper(field_name)
        return str(Path.cwd())

    def _remember_dialog_path(self, field_name: str, path: str | Path) -> None:
        parent = self.parent()
        helper = getattr(parent, "_remember_dialog_path", None)
        if callable(helper):
            helper(field_name, path)

    def restore_defaults(self) -> None:
        try:
            self.player = restore_player_from_raw(self.player)
            self._dirty = True
            self.populate_all()
        except Exception as exc:
            QMessageBox.critical(self, "恢复失败", str(exc))

    def save_player_changes(self) -> None:
        try:
            save_player(self.world_path, self.player)
            self.written = True
            self._dirty = False
            result = getattr(self.parent(), "write_result", lambda: "已保存")
            QMessageBox.information(self, "保存完成", "玩家记录" + result())
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
