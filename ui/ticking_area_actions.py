from __future__ import annotations

from io import BytesIO
from uuid import uuid4

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QTreeWidgetItem

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, NamedTag, StringTag
from core.scoreboard_tools import parse_scoreboard_key, scoreboard_key_text
from core.world_tools import DbRecord, put_record
from ui.nbt_tree import apply_tree_item_edit


class TickingAreaActionsMixin:
    def add_ticking_area_record(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法添加", "请先打开一个存档。")
            return
        key = f"tickingarea_{uuid4()}".encode("utf-8")
        named_tag = self._default_ticking_area_tag("new_area")
        value = self._serialize_named_tag(named_tag)
        record = DbRecord(key, scoreboard_key_text(key), "ticking_area", len(value), value, named_tag, "")
        records = list(self.ticking_area_table.property("records") or [])
        original_keys = list(self.ticking_area_table.property("original_keys") or [record.key for record in records])
        records.append(record)
        original_keys.append(None)
        self.ticking_area_table.setProperty("records", records)
        self.ticking_area_table.setProperty("original_keys", original_keys)
        self.populate_record_table(self.ticking_area_table, records)
        row = len(records) - 1
        self._area_pending.add(row)
        self.ticking_area_table.selectRow(row)
        self.show_selected_category_record("ticking_area")
        self.status.showMessage("已添加常加载区域草稿，编辑后点击保存写入当前存档")

    def save_selected_ticking_area_record(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法保存", "请先打开一个存档。")
            return
        table = self.ticking_area_table
        records = list(table.property("records") or [])
        row = table.currentRow()
        if row < 0 or row >= len(records):
            QMessageBox.information(self, "未选择记录", "请先选择一条常加载区域记录。")
            return
        record = records[row]
        try:
            original_keys = list(table.property("original_keys") or [])
            old_key = original_keys[row] if row < len(original_keys) else record.key
            value = self._serialize_named_tag(record.nbt) if record.nbt is not None else record.value
            self.session.close_for_raw_access()
            put_record(self.session.info.world_path, record.key, value, old_key)
            self._area_pending.discard(row)
            if self._area_pending:
                original_keys[row] = record.key
                table.setProperty("original_keys", original_keys)
            else:
                self.scan_category_records("ticking_area", show_progress=False)
            self.status.showMessage("常加载区域" + self.write_result())
        except Exception as exc:
            QMessageBox.critical(self, "保存失败", str(exc))

    def open_ticking_area_context_menu(self, pos: QPoint) -> None:
        item = self.ticking_area_table.itemAt(pos)
        if item is not None and not item.isSelected():
            self.ticking_area_table.selectRow(item.row())
        menu = QMenu(self)
        rename_action = menu.addAction("修改 Key")
        delete_action = menu.addAction("删除选中常加载区域")
        action = menu.exec(self.ticking_area_table.viewport().mapToGlobal(pos))
        if action == rename_action:
            self.rename_selected_ticking_area_key()
        elif action == delete_action:
            self.delete_selected_category_records("ticking_area")

    def rename_selected_ticking_area_key(self) -> None:
        table = self.ticking_area_table
        records = list(table.property("records") or [])
        row = table.currentRow()
        if row < 0 or row >= len(records):
            return
        record = records[row]
        text, ok = QInputDialog.getText(self, "修改常加载区域 Key", "LevelDB Key（普通文本或 0x 十六进制）：", text=scoreboard_key_text(record.key))
        if not ok or not text.strip():
            return
        try:
            new_key = parse_scoreboard_key(text)
        except Exception as exc:
            QMessageBox.warning(self, "Key 无效", str(exc))
            return
        if new_key == record.key:
            return
        records[row] = DbRecord(new_key, scoreboard_key_text(new_key), record.category, record.size, record.value, record.nbt, record.error)
        table.setProperty("records", records)
        self.populate_record_table(table, records)
        table.selectRow(row)
        self._area_pending.add(row)
        self.status.showMessage("常加载区域 Key 已修改，点击保存后写入" + self.write_target())

    def on_ticking_area_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if apply_tree_item_edit(self.ticking_area_tree, item, column):
            self._area_pending.add(self.ticking_area_table.currentRow())
            self.status.showMessage("常加载区域字段已修改，点击保存后写入" + self.write_target())

    def _default_ticking_area_tag(self, name: str) -> NamedTag:
        return NamedTag(
            CompoundTag(
                {
                    "Dimension": IntTag(0),
                    "IsCircle": ByteTag(0),
                    "MaxX": IntTag(15),
                    "MaxZ": IntTag(15),
                    "MinX": IntTag(0),
                    "MinZ": IntTag(0),
                    "Name": StringTag(name),
                }
            )
        )

    def _serialize_named_tag(self, named_tag: NamedTag) -> bytes:
        buffer = BytesIO()
        named_tag.save_to(buffer, compressed=False, little_endian=True)
        return buffer.getvalue()


