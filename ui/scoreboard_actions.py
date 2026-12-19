from __future__ import annotations

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, Qt
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QMenu, QMessageBox, QTableWidgetItem

from core.bedrock_nbt import StringTag
from core.scoreboard_tools import (
    DEFAULT_SCOREBOARD_KEY,
    add_rule,
    add_subject,
    clear_entries_by_kind,
    clear_entries_for_scoreboard_id,
    clear_objective_scores_by_kind,
    criteria_list,
    display_objectives_list,
    entries_list,
    load_scoreboard,
    objective_score_entries,
    objectives_list,
    orphan_subject_indexes,
    remove_list_indexes,
    remove_objective_score_indexes,
    remove_subject_indexes_and_scores,
    remove_subjects_and_scores_by_ids,
    save_scoreboard,
    set_compound_value,
    subject_kind,
    subject_name,
    tag_to_text,
)


class ScoreboardActionsMixin:
    def load_scoreboard_tool(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法读取", "请先打开一个存档。")
            return

        if self._score_pending and not self.confirm_reload("计分板"):
            return

        def operation() -> None:
            from ui.host_tasks import run_io
            self.session.close_for_raw_access()
            path = self.session.info.world_path
            self.scoreboard_data = run_io(self, "正在读取计分板", lambda: load_scoreboard(path, DEFAULT_SCOREBOARD_KEY))
            self._score_pending = False
            self.scoreboard_original_key = self.scoreboard_data.key
            self.populate_scoreboard_tables()
            self.status.showMessage("计分板已读取")

        try:
            operation()
            self._failed_views.difference_update(("subjects", "rules"))
        except Exception as exc:
            self._failed_views.update(("subjects", "rules"))
            QMessageBox.critical(self, "读取计分板失败", str(exc))
        self.sync_status()

    def populate_scoreboard_tables(self) -> None:
        self.scoreboard_syncing = True
        try:
            self.scoreboard_subject_table.setRowCount(0)
            self.scoreboard_rule_table.setRowCount(0)
            if hasattr(self, "scoreboard_rule_score_table"):
                self.scoreboard_rule_score_table.setRowCount(0)
            if not self.scoreboard_data:
                return
            self.populate_scoreboard_subjects()
            self.populate_scoreboard_rules()
        finally:
            self.scoreboard_syncing = False
        self.populate_selected_scoreboard_rule_scores()
        self.update_actions()

    def populate_scoreboard_subjects(self) -> None:
        root = self.scoreboard_data.root
        entries = entries_list(root)
        self.scoreboard_subject_table.setRowCount(len(entries))
        fields = ["IdentityType", "PlayerId", "EntityId", "FakePlayerName", "ScoreboardId"]
        for row, entry in enumerate(entries):
            values = [str(row), subject_kind(entry), subject_name(entry)]
            values.extend(tag_to_text(entry.get(field)) if hasattr(entry, "get") else "" for field in fields)
            for column, text in enumerate(values):
                item = QTableWidgetItem(str(text))
                if column < 3:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                else:
                    item.setData(Qt.ItemDataRole.UserRole, {"kind": "entry", "index": row, "field": fields[column - 3]})
                self.scoreboard_subject_table.setItem(row, column, item)
        self.scoreboard_subject_table.resizeColumnsToContents()

    def populate_scoreboard_rules(self) -> None:
        root = self.scoreboard_data.root
        rows: list[tuple[str, int, object]] = []
        rows.extend(("Objectives", index, item) for index, item in enumerate(objectives_list(root)))
        rows.extend(("Criteria", index, item) for index, item in enumerate(criteria_list(root)))
        rows.extend(("DisplayObjectives", index, item) for index, item in enumerate(display_objectives_list(root)))
        self.scoreboard_rule_table.setRowCount(len(rows))
        for row, (list_name, index, item) in enumerate(rows):
            if not hasattr(item, "get"):
                values = [list_name, str(index), "", "", "", ""]
                fields = ["", "", "", ""]
            elif list_name == "Objectives":
                scores = item.get("Scores")
                score_count = f"{len(scores)} scores" if hasattr(scores, "__len__") else ""
                fields = ["Name", "DisplayName", "Criteria", ""]
                values = [list_name, str(index), tag_to_text(item.get("Name")), tag_to_text(item.get("DisplayName")), tag_to_text(item.get("Criteria")), score_count]
            elif list_name == "DisplayObjectives":
                fields = ["ObjectiveName", "DisplaySlot", "SortOrder", "ScoreboardId"]
                values = [list_name, str(index), tag_to_text(item.get("ObjectiveName")), tag_to_text(item.get("DisplaySlot")), tag_to_text(item.get("SortOrder")), tag_to_text(item.get("ScoreboardId"))]
            else:
                fields = ["Name", "DisplayName", "CriteriaName", "ScoreboardId"]
                values = [list_name, str(index), tag_to_text(item.get("Name")), tag_to_text(item.get("DisplayName")), tag_to_text(item.get("CriteriaName")), tag_to_text(item.get("ScoreboardId"))]
            for column, text in enumerate(values):
                cell = QTableWidgetItem(str(text))
                if column < 2 or (list_name == "Objectives" and column == 5) or not fields[column - 2]:
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                else:
                    cell.setData(Qt.ItemDataRole.UserRole, {"kind": "rule", "list": list_name, "index": index, "field": fields[column - 2]})
                self.scoreboard_rule_table.setItem(row, column, cell)
        self.scoreboard_rule_table.resizeColumnsToContents()

    def populate_selected_scoreboard_rule_scores(self) -> None:
        if not hasattr(self, "scoreboard_rule_score_table"):
            return
        self.scoreboard_rule_score_table.setRowCount(0)
        if self.scoreboard_syncing or not self.scoreboard_data:
            return
        row = self.scoreboard_rule_table.currentRow()
        if row < 0:
            return
        kind_item = self.scoreboard_rule_table.item(row, 0)
        index_item = self.scoreboard_rule_table.item(row, 1)
        if not kind_item or not index_item or kind_item.text() != "Objectives":
            return
        try:
            objective = objectives_list(self.scoreboard_data.root)[int(index_item.text())]
            rows = objective_score_entries(self.scoreboard_data.root, objective)
        except Exception as exc:
            self.status.showMessage(f"计分板规则分数读取失败：{exc}")
            return
        self.scoreboard_rule_score_table.setRowCount(len(rows))
        for score_row, entry in enumerate(rows):
            values = [
                entry.kind,
                entry.name,
                "" if entry.scoreboard_id is None else str(entry.scoreboard_id),
                "" if entry.score is None else str(entry.score),
                entry.player_id,
                entry.entity_id,
                entry.fake_player_name,
            ]
            for column, text in enumerate(values):
                item = QTableWidgetItem(str(text))
                item.setData(Qt.ItemDataRole.UserRole, {"score_index": entry.score_index, "scoreboard_id": entry.scoreboard_id})
                self.scoreboard_rule_score_table.setItem(score_row, column, item)
        self.scoreboard_rule_score_table.resizeColumnsToContents()

    def current_scoreboard_objective(self):
        if not self.scoreboard_data:
            return None
        row = self.scoreboard_rule_table.currentRow()
        if row < 0:
            return None
        kind_item = self.scoreboard_rule_table.item(row, 0)
        index_item = self.scoreboard_rule_table.item(row, 1)
        if not kind_item or not index_item or kind_item.text() != "Objectives":
            return None
        try:
            return objectives_list(self.scoreboard_data.root)[int(index_item.text())]
        except Exception:
            return None

    def open_scoreboard_rule_score_menu(self, pos: QPoint) -> None:
        if not self.scoreboard_data:
            return
        objective = self.current_scoreboard_objective()
        if objective is None:
            return
        menu = QMenu(self)
        unlink_action = menu.addAction("断开当前规则链接")
        delete_subject_action = menu.addAction("删除关联主体")
        menu.addSeparator()
        clear_players_action = menu.addAction("清空当前规则玩家链接")
        clear_non_players_action = menu.addAction("清空当前规则非玩家链接")
        action = menu.exec(self.scoreboard_rule_score_table.viewport().mapToGlobal(pos))
        if action == unlink_action:
            self.delete_selected_scoreboard_rule_scores()
        elif action == delete_subject_action:
            self.delete_selected_scoreboard_linked_subjects()
        elif action == clear_players_action:
            self.clear_selected_rule_subjects(True, False)
        elif action == clear_non_players_action:
            self.clear_selected_rule_subjects(False, True)

    def delete_selected_scoreboard_rule_scores(self) -> None:
        if not self.scoreboard_data:
            return
        objective = self.current_scoreboard_objective()
        if objective is None:
            return
        indexes: list[int] = []
        for row in sorted({index.row() for index in self.scoreboard_rule_score_table.selectedIndexes()}):
            item = self.scoreboard_rule_score_table.item(row, 0)
            meta = item.data(Qt.ItemDataRole.UserRole) if item else None
            if isinstance(meta, dict) and isinstance(meta.get("score_index"), int):
                indexes.append(meta["score_index"])
            elif isinstance(meta, int):
                indexes.append(meta)
        if not indexes:
            return
        if QMessageBox.question(self, "断开规则链接", f"确定从当前规则中断开选中的 {len(indexes)} 条主体链接吗？主体仍会保留在 Entries 中。") != QMessageBox.StandardButton.Yes:
            return
        remove_objective_score_indexes(objective, indexes)
        self._score_pending = True
        self.populate_scoreboard_tables()
        self.status.showMessage(f"已从当前规则断开 {len(indexes)} 条主体链接，点击保存后写入存档")

    def delete_selected_scoreboard_linked_subjects(self) -> None:
        if not self.scoreboard_data:
            return
        ids: set[int] = set()
        for row in sorted({index.row() for index in self.scoreboard_rule_score_table.selectedIndexes()}):
            item = self.scoreboard_rule_score_table.item(row, 0)
            meta = item.data(Qt.ItemDataRole.UserRole) if item else None
            if isinstance(meta, dict) and isinstance(meta.get("scoreboard_id"), int):
                ids.add(meta["scoreboard_id"])
        if not ids:
            return
        message = f"确定删除 {len(ids)} 个关联主体吗？这会删除 Entries 中的主体，并清理所有规则中引用它们的分数记录。"
        if QMessageBox.question(self, "删除关联主体", message) != QMessageBox.StandardButton.Yes:
            return
        removed_subjects, removed_scores = remove_subjects_and_scores_by_ids(self.scoreboard_data.root, ids)
        self._score_pending = True
        self.populate_scoreboard_tables()
        self.status.showMessage(f"已删除 {removed_subjects} 个主体并清理 {removed_scores} 条规则链接，点击保存后写入存档")

    def on_scoreboard_subject_item_changed(self, item: QTableWidgetItem) -> None:
        if self.scoreboard_syncing or not self.scoreboard_data:
            return
        meta = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(meta, dict):
            return
        try:
            entry = entries_list(self.scoreboard_data.root)[int(meta["index"])]
            set_compound_value(entry, str(meta["field"]), item.text())
            self._score_pending = True
            self.populate_scoreboard_tables()
        except Exception as exc:
            self.status.showMessage(f"计分板主体修改未应用：{exc}")
            self.populate_scoreboard_tables()

    def on_scoreboard_rule_item_changed(self, item: QTableWidgetItem) -> None:
        if self.scoreboard_syncing or not self.scoreboard_data:
            return
        meta = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(meta, dict):
            return
        try:
            list_name = str(meta["list"])
            if list_name == "DisplayObjectives":
                items = display_objectives_list(self.scoreboard_data.root)
            elif list_name == "Objectives":
                items = objectives_list(self.scoreboard_data.root)
            else:
                items = criteria_list(self.scoreboard_data.root)
            set_compound_value(items[int(meta["index"])], str(meta["field"]), item.text())
            self._score_pending = True
            self.populate_scoreboard_tables()
        except Exception as exc:
            self.status.showMessage(f"计分板规则修改未应用：{exc}")
            self.populate_scoreboard_tables()

    def add_scoreboard_subject(self) -> None:
        if not self.scoreboard_data:
            self.load_scoreboard_tool()
        if not self.scoreboard_data:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("添加计分板主体")
        layout = QFormLayout(dialog)
        type_combo = QComboBox()
        type_combo.addItem("假名/虚拟玩家（FakePlayerName）", "假名/虚拟玩家")
        type_combo.addItem("玩家（PlayerId）", "玩家")
        type_combo.addItem("实体/盔甲架（EntityId）", "实体/盔甲架等")
        value_edit = QLineEdit()
        value_label = QLabel("主体名称")
        layout.addRow("主体类型", type_combo)
        layout.addRow(value_label, value_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addRow(buttons)

        def update_subject_label() -> None:
            data = type_combo.currentData()
            value_label.setText("主体名称" if data == "假名/虚拟玩家" else "数字 ID")
            value_edit.setPlaceholderText("例如 orange_shi" if data == "假名/虚拟玩家" else "例如 -10389525889023")

        type_combo.currentIndexChanged.connect(update_subject_label)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        update_subject_label()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        kind = str(type_combo.currentData())
        value = value_edit.text().strip()
        if not value:
            QMessageBox.information(self, "缺少主体值", "请填写主体名称或数字 ID。")
            return
        try:
            add_subject(self.scoreboard_data.root, kind, value)
            self._score_pending = True
            self.populate_scoreboard_tables()
        except Exception as exc:
            QMessageBox.warning(self, "添加失败", str(exc))

    def delete_scoreboard_subjects(self) -> None:
        if not self.scoreboard_data:
            return
        rows = sorted({index.row() for index in self.scoreboard_subject_table.selectedIndexes()})
        if not rows:
            return
        if QMessageBox.question(self, "删除主体", f"确定删除选中的 {len(rows)} 个计分板主体吗？这会同时清理所有规则中引用它们的分数记录。") != QMessageBox.StandardButton.Yes:
            return
        removed_subjects, removed_scores = remove_subject_indexes_and_scores(self.scoreboard_data.root, rows)
        self._score_pending = True
        self.populate_scoreboard_tables()
        self.status.showMessage(f"已删除 {removed_subjects} 个主体并清理 {removed_scores} 条规则链接，点击保存后写入存档")

    def scan_scoreboard_orphan_subjects(self) -> None:
        if not self.scoreboard_data:
            self.load_scoreboard_tool()
        if not self.scoreboard_data:
            return

        def operation() -> list[int]:
            indexes = orphan_subject_indexes(self.scoreboard_data.root)
            self.scoreboard_subject_table.clearSelection()
            selection_model = self.scoreboard_subject_table.selectionModel()
            selection = QItemSelection()
            for row in indexes:
                if selection_model and 0 <= row < self.scoreboard_subject_table.rowCount():
                    left = self.scoreboard_subject_table.model().index(row, 0)
                    right = self.scoreboard_subject_table.model().index(row, self.scoreboard_subject_table.columnCount() - 1)
                    selection.select(left, right)
            if selection_model and not selection.isEmpty():
                selection_model.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows)
                self.scoreboard_subject_table.scrollTo(self.scoreboard_subject_table.model().index(indexes[0], 0))
            return indexes

        try:
            indexes = self._run_world_tool_with_progress("扫描无关联主体", "正在检查计分板主体关联...", operation)
        except Exception as exc:
            QMessageBox.critical(self, "扫描失败", str(exc))
            return
        if indexes:
            QMessageBox.information(self, "扫描完成", f"找到 {len(indexes)} 个没有任何规则链接的主体，已在主体表中选中。它们可能是无效残留，也可能是地图预留数据。")
        else:
            QMessageBox.information(self, "扫描完成", "没有找到无规则关联主体。")

    def clear_scoreboard_subjects(self, players: bool, non_players: bool) -> None:
        if not self.scoreboard_data:
            return
        label = "玩家主体" if players and not non_players else "非玩家主体" if non_players and not players else "主体"
        if QMessageBox.question(self, f"清空{label}", f"确定清空全部{label}吗？") != QMessageBox.StandardButton.Yes:
            return
        removed = clear_entries_by_kind(self.scoreboard_data.root, players, non_players)
        self._score_pending = True
        self.populate_scoreboard_tables()
        self.status.showMessage(f"已移除 {removed} 个{label}，点击保存后写入存档")

    def add_scoreboard_rule(self) -> None:
        if not self.scoreboard_data:
            self.load_scoreboard_tool()
        if not self.scoreboard_data:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("添加计分板规则")
        layout = QFormLayout(dialog)
        type_combo = QComboBox()
        type_combo.addItem("计分板规则（Objectives，记录分数）", "Objectives")
        type_combo.addItem("显示槽（DisplayObjectives，显示某条规则）", "DisplayObjectives")
        type_combo.addItem("旧版条件（Criteria）", "Criteria")
        name_edit = QLineEdit()
        display_edit = QLineEdit()
        extra_edit = QLineEdit()
        extra_label = QLabel("条件名称")
        layout.addRow("规则类型", type_combo)
        layout.addRow("内部名称", name_edit)
        layout.addRow("显示名称", display_edit)
        layout.addRow(extra_label, extra_edit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addRow(buttons)

        def update_rule_form() -> None:
            list_name = str(type_combo.currentData())
            if list_name == "DisplayObjectives":
                name_edit.setPlaceholderText("要显示的 ObjectiveName")
                display_edit.setPlaceholderText("此类型通常不使用")
                extra_label.setText("显示槽")
                extra_edit.setPlaceholderText("sidebar / list / belowname")
            elif list_name == "Objectives":
                name_edit.setPlaceholderText("例如 snow_list_page")
                display_edit.setPlaceholderText("玩家可见名称，可留空")
                extra_label.setText("条件名称")
                extra_edit.setPlaceholderText("通常为 dummy")
            else:
                name_edit.setPlaceholderText("旧版规则名称")
                display_edit.setPlaceholderText("显示名称，可留空")
                extra_label.setText("条件名称")
                extra_edit.setPlaceholderText("通常为 dummy")

        type_combo.currentIndexChanged.connect(update_rule_form)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        update_rule_form()
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        list_name = str(type_combo.currentData())
        name = name_edit.text().strip()
        if not name:
            QMessageBox.information(self, "缺少内部名称", "请填写计分板规则的内部名称。")
            return
        item = add_rule(self.scoreboard_data.root, list_name, name)
        display_name = display_edit.text().strip()
        extra = extra_edit.text().strip()
        if list_name == "Objectives":
            item["DisplayName"] = StringTag(display_name or name)
            item["Criteria"] = StringTag(extra or "dummy")
        elif list_name == "DisplayObjectives":
            item["DisplaySlot"] = StringTag(extra or "sidebar")
        else:
            item["DisplayName"] = StringTag(display_name or name)
            item["CriteriaName"] = StringTag(extra or "dummy")
        self._score_pending = True
        self.populate_scoreboard_tables()

    def delete_scoreboard_rules(self) -> None:
        if not self.scoreboard_data:
            return
        selected: dict[str, list[int]] = {"Objectives": [], "Criteria": [], "DisplayObjectives": []}
        for row in sorted({index.row() for index in self.scoreboard_rule_table.selectedIndexes()}):
            kind_item = self.scoreboard_rule_table.item(row, 0)
            index_item = self.scoreboard_rule_table.item(row, 1)
            if kind_item and index_item:
                selected.setdefault(kind_item.text(), []).append(int(index_item.text()))
        count = sum(len(values) for values in selected.values())
        if not count:
            return
        if QMessageBox.question(self, "删除规则", f"确定删除选中的 {count} 条计分板规则/显示规则吗？") != QMessageBox.StandardButton.Yes:
            return
        remove_list_indexes(objectives_list(self.scoreboard_data.root), selected.get("Objectives", []))
        remove_list_indexes(criteria_list(self.scoreboard_data.root), selected.get("Criteria", []))
        remove_list_indexes(display_objectives_list(self.scoreboard_data.root), selected.get("DisplayObjectives", []))
        self._score_pending = True
        self.populate_scoreboard_tables()

    def clear_selected_rule_subjects(self, players: bool, non_players: bool) -> None:
        if not self.scoreboard_data:
            return
        row = self.scoreboard_rule_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "未选择规则", "请先选择一条包含 ScoreboardId 的规则。")
            return
        id_item = self.scoreboard_rule_table.item(row, 5)
        kind_item = self.scoreboard_rule_table.item(row, 0)
        index_item = self.scoreboard_rule_table.item(row, 1)
        if kind_item and index_item and kind_item.text() == "Objectives":
            try:
                objective = objectives_list(self.scoreboard_data.root)[int(index_item.text())]
                removed = clear_objective_scores_by_kind(self.scoreboard_data.root, objective, players, non_players)
                self._score_pending = True
                self.populate_scoreboard_tables()
                self.status.showMessage(f"已清空当前规则下 {removed} 条分数记录，点击保存后写入存档")
            except Exception as exc:
                QMessageBox.warning(self, "清空失败", str(exc))
            return
        try:
            scoreboard_id = int((id_item.text() if id_item else "").strip())
        except ValueError:
            QMessageBox.information(self, "无法清空", "当前规则没有可识别的 ScoreboardId。")
            return
        removed = clear_entries_for_scoreboard_id(self.scoreboard_data.root, scoreboard_id, players, non_players)
        self._score_pending = True
        self.populate_scoreboard_tables()
        self.status.showMessage(f"已移除当前规则下 {removed} 个主体，点击保存后写入存档")

    def save_scoreboard_tool(self) -> None:
        if not self.session or not self.session.info or not self.scoreboard_data:
            return
        if QMessageBox.question(self, "保存计分板", "确定保存计分板？" + self.write_notice()) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.session.close_for_raw_access()
            key = self.scoreboard_data.key or DEFAULT_SCOREBOARD_KEY
            save_scoreboard(self.session.info.world_path, self.scoreboard_data, key, self.scoreboard_original_key)
            self.scoreboard_original_key = key
            self._score_pending = False
            self.status.showMessage("计分板" + self.write_result())
        except Exception as exc:
            QMessageBox.critical(self, "保存计分板失败", str(exc))

    def reset_scoreboard_tool(self) -> None:
        self.load_scoreboard_tool()


