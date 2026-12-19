from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QMessageBox, QSpinBox, QTableWidgetItem, QTreeWidgetItem

from core.level_dat import (
    DIFFICULTIES,
    GAME_TYPES,
    get_bool,
    get_int,
    get_long,
    get_string,
    read_level_dat,
    set_bool,
    set_int,
    set_long,
    set_string,
    tag_display_value,
    write_level_dat,
)
from ui.nbt_tree import apply_tree_item_edit, populate_nbt_tree


class ArchiveActionsMixin:
    def load_level_dat_info(self, reset_default: bool = False) -> None:
        if not self.session or not self.session.info:
            self.level_info = None
            self.level_info_default_bytes = None
            self.level_tree.clear()
            if hasattr(self, "level_common_table"):
                self.level_common_table.setRowCount(0)
            return
        try:
            self.level_info = read_level_dat(self.session.info.world_path)
            if reset_default or self.level_info_default_bytes is None:
                self.level_info_default_bytes = self.level_info.raw_bytes
            self.populate_level_common_table()
            self.populate_level_tree()
            self.populate_level_editor()
        except Exception as exc:
            self.level_info = None
            self.level_info_default_bytes = None
            self.level_tree.clear()
            if hasattr(self, "level_common_table"):
                self.level_common_table.setRowCount(0)
            QMessageBox.warning(self, "读取存档信息失败", str(exc))
        self.update_actions()

    def toggle_raw_level_tree(self, checked: bool) -> None:
        if hasattr(self, "raw_level_container"):
            self.raw_level_container.setVisible(checked)
        if hasattr(self, "raw_level_toggle"):
            self.raw_level_toggle.setText("隐藏原始 level.dat 数据" if checked else "展开原始 level.dat 数据")

    def populate_level_tree(self) -> None:
        if not self.level_info:
            self.level_tree.clear()
            return
        populate_nbt_tree(self.level_tree, f"level.dat [{len(self.level_info.root)} entries]", self.level_info.root, max_depth=3)

    def populate_level_common_table(self) -> None:
        if not self.level_info or not hasattr(self, "level_common_table"):
            return
        self.level_common_table.blockSignals(True)
        rows = self._level_common_rows()
        self.level_common_table.setRowCount(len(rows))
        for row, (group, label, value, meta) in enumerate(rows):
            self.level_common_table.removeCellWidget(row, 2)
            for column, text in enumerate((group, label, value)):
                item = QTableWidgetItem(str(text))
                if column == 2 and meta is not None:
                    item.setData(Qt.ItemDataRole.UserRole, meta)
                else:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if column == 0:
                    item.setForeground(QColor("#687780"))
                self.level_common_table.setItem(row, column, item)
        self.level_common_table.resizeRowsToContents()
        self.level_common_table.blockSignals(False)

    def _level_common_rows(self) -> list[tuple[str, str, str, dict | None]]:
        info = self.level_info
        if not info:
            return []
        rows: list[tuple[str, str, str, dict | None]] = []

        def add(group: str, label: str, value: object, meta: dict | None = None) -> None:
            rows.append((group, label, str(value), meta))

        def raw(key: str, default: str = "未记录") -> str:
            tag = info.root.get(key)
            return self._level_tag_summary(tag) if tag is not None else default

        def bool_value(key: str, default: bool = False) -> str:
            if key not in info.root:
                return "未记录"
            return "开启" if get_bool(info, key, default) else "关闭"

        def bool_meta(key: str, default: bool = False, storage: str = "byte") -> dict:
            return {"key": key, "editor": "bool", "storage": storage, "value": get_bool(info, key, default)}

        def int_meta(key: str) -> dict:
            return {"key": key, "editor": "int"}

        def long_meta(key: str) -> dict:
            return {"key": key, "editor": "long"}

        def string_meta(key: str) -> dict:
            return {"key": key, "editor": "string"}

        def enum_meta(key: str, options: dict[int, str]) -> dict:
            return {"key": key, "editor": "enum", "value": get_int(info, key, 0), "options": list(options.items())}

        add("基本信息", "存档名称", get_string(info, "LevelName", ""), string_meta("LevelName"))
        add("基本信息", "level.dat 头版本", info.header_version)
        add("基本信息", "最后打开版本", raw("lastOpenedWithVersion", raw("LastOpenedWithVersion")))
        add("基本信息", "最低兼容版本", raw("MinimumCompatibleClientVersion"))
        add("基本信息", "存档格式版本", raw("StorageVersion"))
        add("基本信息", "游戏模式", GAME_TYPES.get(get_int(info, "GameType", 0), raw("GameType")), enum_meta("GameType", GAME_TYPES))
        add("基本信息", "难度", DIFFICULTIES.get(get_int(info, "Difficulty", 2), raw("Difficulty")), enum_meta("Difficulty", DIFFICULTIES))
        add("基本信息", "世界种子", get_long(info, "RandomSeed", 0), long_meta("RandomSeed"))
        add("基本信息", "当前 Tick", raw("currentTick"), long_meta("currentTick") if "currentTick" in info.root else None)

        add("世界位置", "出生点 X", get_int(info, "SpawnX", 0), int_meta("SpawnX"))
        add("世界位置", "出生点 Y", get_int(info, "SpawnY", 64), int_meta("SpawnY"))
        add("世界位置", "出生点 Z", get_int(info, "SpawnZ", 0), int_meta("SpawnZ"))
        add("世界位置", "中心地图到原点", bool_value("CenterMapsToOrigin", False), bool_meta("CenterMapsToOrigin", False))

        add("游戏规则", "允许作弊", bool_value("cheatsEnabled", False), bool_meta("cheatsEnabled", False))
        add("游戏规则", "允许命令", bool_value("commandsEnabled", False), bool_meta("commandsEnabled", False))
        add("游戏规则", "昼夜循环", "开启" if get_int(info, "daylightCycle", 1) else "关闭", bool_meta("daylightCycle", True, "int"))
        add("游戏规则", "火焰蔓延", bool_value("dofiretick", True), bool_meta("dofiretick", True))
        add("游戏规则", "生物生成", bool_value("domobspawning", True), bool_meta("domobspawning", True))
        add("游戏规则", "立即重生", bool_value("doimmediaterespawn", False), bool_meta("doimmediaterespawn", False))
        add("游戏规则", "天气循环", bool_value("doweathercycle", True), bool_meta("doweathercycle", True))
        add("游戏规则", "死亡不掉落", bool_value("keepinventory", False), bool_meta("keepinventory", False))
        add("游戏规则", "TNT 爆炸", bool_value("tntexplodes", True), bool_meta("tntexplodes", True))

        add("世界设置", "实验玩法", raw("experiments"))
        add("世界设置", "教育版功能", bool_value("educationFeaturesEnabled", False), bool_meta("educationFeaturesEnabled", False))
        add("世界设置", "奖励箱已生成", bool_value("bonusChestSpawned", False), bool_meta("bonusChestSpawned", False))
        add("世界设置", "命令方块", bool_value("commandblocksenabled", True), bool_meta("commandblocksenabled", True))
        return rows

    def _level_tag_summary(self, tag, depth: int = 0, max_items: int = 12) -> str:
        if tag is None:
            return "未记录"
        if hasattr(tag, "py_str") or hasattr(tag, "py_int") or hasattr(tag, "py_float"):
            return tag_display_value(tag)
        if hasattr(tag, "items"):
            try:
                items = list(tag.items())
            except Exception:
                return tag_display_value(tag)
            if not items:
                return "无"
            if depth >= 2:
                return tag_display_value(tag)
            parts = [f"{key}: {self._level_tag_summary(value, depth + 1, max_items)}" for key, value in items[:max_items]]
            if len(items) > max_items:
                parts.append(f"…另 {len(items) - max_items} 项")
            return "；".join(parts)
        try:
            values = list(tag)
        except Exception:
            return tag_display_value(tag)
        if not values:
            return "无"
        if all(hasattr(child, "py_int") for child in values):
            return ".".join(tag_display_value(child) for child in values)
        parts = [self._level_tag_summary(child, depth + 1, max_items) for child in values[:max_items]]
        if len(values) > max_items:
            parts.append(f"…另 {len(values) - max_items} 项")
        return "；".join(parts)

    def on_level_common_item_changed(self, item: QTableWidgetItem) -> None:
        if self.level_info_syncing or item.column() != 2 or not self.level_info:
            return
        meta = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(meta, dict):
            return
        try:
            self.apply_level_common_value(meta, item.text())
            self.write_level_dat_live(refresh_tree=True, refresh_editor=True)
        except ValueError:
            self.status.showMessage("这个字段需要整数，当前修改未应用")
            self.populate_level_common_table()
        except Exception as exc:
            self.status.showMessage(f"常用信息同步失败：{exc}")
            self.populate_level_common_table()

    def apply_level_common_value(self, meta: dict, value: object) -> None:
        if not self.level_info:
            return
        key = str(meta.get("key", ""))
        editor = meta.get("editor")
        if not key:
            return
        if editor == "string":
            set_string(self.level_info, key, str(value).strip() or "World")
        elif editor == "int":
            set_int(self.level_info, key, int(str(value).strip() or "0"))
        elif editor == "long":
            set_long(self.level_info, key, int(str(value).strip() or "0"))
        elif editor == "bool":
            if isinstance(value, str):
                enabled = value.strip() in {"开启", "1", "true", "True", "是", "yes", "on"}
            else:
                enabled = bool(value)
            if meta.get("storage") == "int":
                set_int(self.level_info, key, 1 if enabled else 0)
            else:
                set_bool(self.level_info, key, enabled)
        elif editor == "enum":
            if isinstance(value, str):
                matched = next((option_value for option_value, option_text in meta.get("options", []) if option_text == value), None)
                if matched is None:
                    matched = int(value)
                set_int(self.level_info, key, int(matched))
            else:
                set_int(self.level_info, key, int(value))

    def on_level_tree_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self.level_info_syncing:
            return
        if not apply_tree_item_edit(self.level_tree, item, column):
            return
        self.write_level_dat_live(refresh_tree=False)

    def _add_tag_tree_item(self, parent: QTreeWidgetItem, key: str, tag, depth: int) -> None:
        item = QTreeWidgetItem([str(key), tag_display_value(tag)])
        parent.addChild(item)
        if depth >= 2:
            return
        if hasattr(tag, "items"):
            for child_key, child_tag in tag.items():
                self._add_tag_tree_item(item, str(child_key), child_tag, depth + 1)

    def populate_level_editor(self) -> None:
        if not self.level_info:
            return
        self.level_info_syncing = True
        self.level_name_edit.setText(get_string(self.level_info, "LevelName", ""))
        self._set_combo_value(self.game_type_combo, get_int(self.level_info, "GameType", 0))
        self._set_combo_value(self.difficulty_combo, get_int(self.level_info, "Difficulty", 2))
        self.seed_edit.setText(str(get_long(self.level_info, "RandomSeed", 0)))
        self.spawn_x_spin.setValue(get_int(self.level_info, "SpawnX", 0))
        self.spawn_y_spin.setValue(get_int(self.level_info, "SpawnY", 64))
        self.spawn_z_spin.setValue(get_int(self.level_info, "SpawnZ", 0))
        self.cheats_check.setChecked(get_bool(self.level_info, "cheatsEnabled", False))
        self.commands_check.setChecked(get_bool(self.level_info, "commandsEnabled", False))
        self.daylight_check.setChecked(bool(get_int(self.level_info, "daylightCycle", 1)))
        self.level_info_syncing = False

    def _set_combo_value(self, combo: QComboBox, value: int) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def apply_level_dat_changes(self) -> None:
        if not self.level_info:
            return
        if self.commit_level_editor_changes(refresh_tree=True):
            self.status.showMessage("存档信息" + self.write_result())

    def on_level_editor_changed(self, *args) -> None:
        if self.level_info_syncing or not self.level_info:
            return
        self.commit_level_editor_changes(refresh_tree=True, quiet=True)

    def commit_level_editor_changes(self, refresh_tree: bool = True, quiet: bool = False) -> bool:
        if not self.level_info:
            return False
        try:
            self._level_pending = True
            seed = int(self.seed_edit.text().strip() or "0")
            if not -(1 << 63) <= seed < 1 << 63:
                raise ValueError
            set_string(self.level_info, "LevelName", self.level_name_edit.text().strip() or "World")
            set_int(self.level_info, "GameType", int(self.game_type_combo.currentData()))
            set_int(self.level_info, "Difficulty", int(self.difficulty_combo.currentData()))
            set_long(self.level_info, "RandomSeed", seed)
            set_int(self.level_info, "SpawnX", self.spawn_x_spin.value())
            set_int(self.level_info, "SpawnY", self.spawn_y_spin.value())
            set_int(self.level_info, "SpawnZ", self.spawn_z_spin.value())
            set_bool(self.level_info, "cheatsEnabled", self.cheats_check.isChecked())
            set_bool(self.level_info, "commandsEnabled", self.commands_check.isChecked())
            set_int(self.level_info, "daylightCycle", 1 if self.daylight_check.isChecked() else 0)
            self.write_level_dat_live(refresh_tree=refresh_tree, refresh_editor=False)
            self._level_pending = False
            return True
        except ValueError:
            self.status.showMessage("种子必须是整数，当前修改未应用")
            if not quiet:
                QMessageBox.warning(self, "无法应用", "种子必须是整数。")
        except Exception as exc:
            if quiet:
                self.status.showMessage(f"存档信息同步失败：{exc}")
            else:
                QMessageBox.critical(self, "应用失败", str(exc))
        return False

    def write_level_dat_live(self, refresh_tree: bool = False, refresh_editor: bool = True) -> None:
        if not self.level_info:
            return
        write_level_dat(self.level_info)
        self.level_info_syncing = True
        try:
            self.populate_level_common_table()
            if refresh_tree:
                self.populate_level_tree()
            if refresh_editor:
                self.populate_level_editor()
        finally:
            self.level_info_syncing = False
        self.status.showMessage("存档信息" + self.write_result())

    def restore_level_defaults(self) -> None:
        if not self.level_info or self.level_info_default_bytes is None:
            return
        try:
            from core.world_changes import changed
            self.level_info.path.write_bytes(self.level_info_default_bytes)
            changed(self.level_info.path.parent)
            self._level_pending = False
            self.load_level_dat_info()
            self.status.showMessage("存档信息已恢复到打开时的默认值")
        except Exception as exc:
            QMessageBox.critical(self, "恢复失败", str(exc))

    def reset_level_dat_widgets(self) -> None:
        self.level_info = None
        self.level_info_default_bytes = None
        self.level_info_syncing = True
        try:
            if hasattr(self, "level_common_table"):
                self.level_common_table.setRowCount(0)
            if hasattr(self, "level_tree"):
                self.level_tree.clear()
            if hasattr(self, "raw_level_toggle"):
                self.raw_level_toggle.blockSignals(True)
                self.raw_level_toggle.setChecked(False)
                self.raw_level_toggle.setText("展开原始 level.dat 数据")
                self.raw_level_toggle.blockSignals(False)
            if hasattr(self, "raw_level_container"):
                self.raw_level_container.setVisible(False)
            for line_edit in ("level_name_edit", "seed_edit"):
                widget = getattr(self, line_edit, None)
                if isinstance(widget, QLineEdit):
                    widget.clear()
            for combo_name in ("game_type_combo", "difficulty_combo"):
                widget = getattr(self, combo_name, None)
                if isinstance(widget, QComboBox) and widget.count():
                    widget.setCurrentIndex(0)
            for spin_name in ("spawn_x_spin", "spawn_y_spin", "spawn_z_spin"):
                widget = getattr(self, spin_name, None)
                if isinstance(widget, QSpinBox):
                    widget.setValue(0)
            for check_name in ("cheats_check", "commands_check", "daylight_check"):
                widget = getattr(self, check_name, None)
                if isinstance(widget, QCheckBox):
                    widget.setChecked(False)
        finally:
            self.level_info_syncing = False
