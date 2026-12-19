from __future__ import annotations

from pathlib import Path
from typing import Callable, TypeVar

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QTableWidget, QTableWidgetItem

from ui.host_tasks import run_io
from core.world_tools import CATEGORY_LABELS, DbRecord, delete_records, export_records_json, hex_preview, record_summary, scan_db_records, storage_health_report
from ui.nbt_tree import populate_nbt_tree


T = TypeVar("T")


class WorldToolsActionsMixin:
    def _run_world_tool_with_progress(self, title: str, message: str, operation: Callable[[], T]) -> T:
        dialog = self._show_modal_progress(title, message)
        dialog.setRange(0, 0)
        QApplication.processEvents()
        try:
            return operation()
        finally:
            dialog.close()
            dialog.deleteLater()
            QApplication.processEvents()

    def run_storage_health(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法体检", "请先打开一个存档。")
            return

        def operation() -> None:
            self.session.close_for_raw_access()
            path = self.session.info.world_path
            stats = run_io(self, "正在体检存档", lambda: storage_health_report(path))
            lines = ["存档体检报告", ""]
            stat_labels = {
                "total_records": "总记录",
                "total_bytes": "总字节",
                "map_art": "地图画",
                "player": "玩家",
                "ticking_area": "常加载区域",
                "village": "村庄数据",
                "scoreboard": "计分板",
                "portal_cache": "传送门缓存",
                "nbt_records": "可解析 NBT",
                "raw_records": "不可解析/原始",
            }
            for key, value in stats.items():
                label = stat_labels.get(key, key)
                if key == "total_bytes":
                    lines.append(f"{label}: {value:,} bytes")
                else:
                    lines.append(f"{label}: {value}")
            self.health_report_text.setPlainText("\n".join(lines))
            self.status.showMessage("存档体检完成")

        try:
            operation()
            self._failed_views.discard("health")
            self._scanned_views.add("health")
        except Exception as exc:
            self._failed_views.add("health")
            QMessageBox.critical(self, "体检失败", str(exc))
        self.sync_status()

    def scan_db_browser_records(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法扫描", "请先打开一个存档。")
            return

        def operation() -> None:
            self.session.close_for_raw_access()
            category = self.db_category_combo.currentData()
            path = self.session.info.world_path
            self.world_tool_records = run_io(self, "正在扫描数据记录", lambda: scan_db_records(path, category=category, limit=2000))
            self.populate_record_table(self.db_record_table, self.world_tool_records)
            self.db_record_tree.clear()
            self.db_record_hex.clear()
            self.status.showMessage(f"已读取 {len(self.world_tool_records)} 条记录")

        try:
            operation()
            self._failed_views.discard("browser")
            self._scanned_views.add("browser")
        except Exception as exc:
            self._failed_views.add("browser")
            QMessageBox.critical(self, "扫描失败", str(exc))
        self.sync_status()

    def show_selected_db_record(self) -> None:
        row = self.db_record_table.currentRow()
        if row < 0 or row >= len(self.world_tool_records):
            return
        record = self.world_tool_records[row]
        self.db_record_tree.clear()
        self.db_record_hex.clear()
        if record.nbt is not None:
            populate_nbt_tree(self.db_record_tree, record.key_text, record.nbt.compound, max_depth=4)
        else:
            self.db_record_hex.setPlainText(hex_preview(record.value))

    def scan_category_records(self, category: str, show_progress: bool = True) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法扫描", "请先打开一个存档。")
            return

        if category == "ticking_area" and self._area_pending and not self.confirm_reload("常加载区域"):
            return

        def operation() -> None:
            self.session.close_for_raw_access()
            path = self.session.info.world_path
            title = f"正在扫描{CATEGORY_LABELS.get(category, category)}"
            records = run_io(self, title, lambda: scan_db_records(path, category=category))
            table = self._category_table(category)
            table.setProperty("records", records)
            if category == "ticking_area":
                self._area_pending.clear()
                table.setProperty("original_keys", [record.key for record in records])
            self.populate_record_table(table, records)
            self.status.showMessage(f"{CATEGORY_LABELS.get(category, category)}：{len(records)} 条记录")

        try:
            operation()
            self._failed_views.discard(category)
            self._scanned_views.add(category)
        except Exception as exc:
            self._failed_views.add(category)
            QMessageBox.critical(self, "扫描失败", str(exc))
        self.sync_status()

    def populate_record_table(self, table: QTableWidget, records: list[DbRecord]) -> None:
        table.setRowCount(len(records))
        for row, record in enumerate(records):
            values = [record.key_text, record.category_label, str(record.size), record.parse_status, record_summary(record)]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, record.key)
                if record.error:
                    item.setToolTip(record.error)
                table.setItem(row, column, item)
        table.resizeColumnsToContents()

    def delete_selected_category_records(self, category: str) -> None:
        table = self._category_table(category)
        records = self._selected_table_records(table)
        if not records:
            QMessageBox.information(self, "未选择记录", "请先选择要删除的记录。")
            return
        label = CATEGORY_LABELS.get(category, category)
        result = QMessageBox.question(self, f"删除{label}", f"确定删除选中的 {len(records)} 条{label}记录吗？{self.write_notice()}")
        if result != QMessageBox.StandardButton.Yes:
            return
        self._delete_category_records(category, records)

    def clear_category_records(self, category: str) -> None:
        table = self._category_table(category)
        records = list(table.property("records") or [])
        if not records:
            self.scan_category_records(category)
            records = list(table.property("records") or [])
        if not records:
            QMessageBox.information(self, "没有记录", f"当前没有 {CATEGORY_LABELS.get(category, category)} 记录。")
            return
        label = CATEGORY_LABELS.get(category, category)
        result = QMessageBox.question(self, f"清空{label}", f"确定清空全部 {len(records)} 条{label}记录吗？{self.write_notice()}")
        if result != QMessageBox.StandardButton.Yes:
            return
        self._delete_category_records(category, records)

    def _delete_category_records(self, category: str, records: list[DbRecord]) -> None:
        if category == "ticking_area" and self._area_pending:
            QMessageBox.information(self, "尚有草稿", "请先保存已编辑的区域，或重新扫描放弃草稿。")
            return
        if not self.session or not self.session.info:
            return
        try:
            self.session.close_for_raw_access()
            deleted = delete_records(self.session.info.world_path, [record.key for record in records])
            self.scan_category_records(category, show_progress=False)
            self.status.showMessage(f"已删除 {deleted} 条{CATEGORY_LABELS.get(category, category)}记录，{self.write_result()}")
        except Exception as exc:
            QMessageBox.critical(self, "删除失败", str(exc))

    def export_category_records(self, category: str) -> None:
        table = self._category_table(category)
        records = list(table.property("records") or [])
        if not records:
            self.scan_category_records(category)
            records = list(table.property("records") or [])
        if not records:
            QMessageBox.information(self, "没有记录", f"当前没有 {CATEGORY_LABELS.get(category, category)} 记录。")
            return
        label = CATEGORY_LABELS.get(category, category)
        result = QMessageBox.question(self, f"导出{label}", f"确定导出 {len(records)} 条{label}记录列表吗？")
        if result != QMessageBox.StandardButton.Yes:
            return
        default_path = Path(self._dialog_directory("world_tools_export_dir")) / f"{label}.json"
        path, _ = QFileDialog.getSaveFileName(self, f"导出{label}", str(default_path), "JSON 文件 (*.json)")
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        self._remember_dialog_path("world_tools_export_dir", path)
        try:
            export_records_json(Path(path), records)
            self.status.showMessage(f"已导出{label}记录列表")
        except Exception as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    def _selected_table_records(self, table: QTableWidget) -> list[DbRecord]:
        records = list(table.property("records") or [])
        rows = sorted({index.row() for index in table.selectedIndexes()})
        return [records[row] for row in rows if 0 <= row < len(records)]

    def show_selected_category_record(self, category: str) -> None:
        table = self._category_table(category)
        records = list(table.property("records") or [])
        row = table.currentRow()
        tree = getattr(self, f"{self._category_attr(category)}_tree")
        tree.clear()
        hex_view = getattr(self, f"{self._category_attr(category)}_hex", None)
        if hex_view is not None:
            hex_view.clear()
        if row < 0 or row >= len(records):
            return
        record = records[row]
        if record.nbt is not None:
            populate_nbt_tree(tree, record.key_text, record.nbt.compound, max_depth=5)
        else:
            if hex_view is not None:
                hex_view.setPlainText(hex_preview(record.value))

    def _category_table(self, category: str) -> QTableWidget:
        return getattr(self, f"{self._category_attr(category)}_table")

    def _category_attr(self, category: str) -> str:
        return {
            "ticking_area": "ticking_area",
            "scoreboard": "scoreboard",
            "village": "village",
        }.get(category, "records")
