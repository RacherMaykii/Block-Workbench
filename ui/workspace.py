"""Shared session strip, workspace navigation and page entry states."""

from pathlib import Path
from time import monotonic

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QShortcut, QKeySequence
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                               QDialog, QDialogButtonBox, QSpinBox, QFormLayout)

from ui.recent_worlds import RecentWorlds


class _Entry(QPushButton):
    def __init__(self, view):
        super().__init__(view.viewport())
        self.setObjectName("entryAction")
        view.viewport().installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.center()
        return False

    def center(self):
        self.adjustSize()
        self.move(self.parentWidget().rect().center() - self.rect().center())


class Workspace:
    def build_home(self):
        self.history = RecentWorlds(self)
        self.recent = self.history.list
        return self.history

    def refresh_recent(self):
        self.history.search.clear()
        self.history.refresh()

    def build_workspace(self, layout):
        self.setAcceptDrops(True)
        frame = self.strip = QFrame()
        frame.setObjectName("sessionStrip")
        layout.insertWidget(1, frame)
        row = QHBoxLayout(frame)
        row.setContentsMargins(10, 3, 10, 3)
        row.setSpacing(6)

        def command(text, slot, tip=""):
            button = QPushButton(text)
            button.clicked.connect(slot)
            button.setToolTip(tip or text)
            row.addWidget(button)
            return button

        self.left_toggle = command("左栏", lambda: self.toggle_sidebar(0))
        self.session_name = QLabel()
        self.session_name.setTextFormat(Qt.TextFormat.PlainText)
        self.session_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.session_name, 1)
        self.session_state = QLabel()
        row.addWidget(self.session_state)
        self.elapsed = QLabel()
        row.addWidget(self.elapsed)
        self.cancel_preview = command("停止渲染", self.cancel_render)
        self.browse = command("目录", self.browse_world, "打开原存档文件夹")
        row.addWidget(self.save_button)
        row.addWidget(self.save_as_button)
        self.save_button.setToolTip("保存回原存档  Ctrl+S")
        self.save_as_button.setToolTip("新建存档副本  Ctrl+Shift+S")
        self.open_button.setToolTip("打开存档文件夹  Ctrl+O")
        self.zoom_out = command("−", lambda: self.zoom_map(0.8), "缩小")
        self.zoom_label = QLabel()
        self.zoom_label.setFixedWidth(54)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.zoom_label)
        self.zoom_in = command("+", lambda: self.zoom_map(1.25), "放大")
        self.locate = command("定位", self.locate_chunk, "按区块坐标定位或设置粘贴位置")
        self.fit = command("全图", self.fit_map, "适应窗口  Ctrl+0")
        self.focus_toggle = command("专注", self.toggle_focus, "切换地图专注模式  F11")
        self.right_toggle = command("右栏", lambda: self.toggle_sidebar(1))
        for b in (self.left_toggle, self.right_toggle, self.focus_toggle):
            b.setCheckable(True)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.splitterMoved.connect(self.store_widths)
        self._layout_key = None
        self._width_timer = QTimer(self)
        self._width_timer.setSingleShot(True)
        self._width_timer.timeout.connect(self.persist_workspace)
        self._started = None
        self._entries = {}
        for name, view, button in (
            ("map", self.map_view, self.load_chunk_map_button),
            ("biome", self.biome_view, self.load_biome_button),
            ("art", self.map_art_list, self.scan_map_art_button),
            ("player", self.player_list, self.scan_players_button),
            ("health", self.health_report_text, self.health_scan_button),
            ("browser", self.db_record_table, self.db_scan_button),
            ("ticking_area", self.ticking_area_table, self.ticking_area_scan_button),
            ("village", self.village_table, self.village_scan_button),
            ("subjects", self.scoreboard_subject_table, self.scoreboard_scan_button),
            ("rules", self.scoreboard_rule_table, self.scoreboard_scan_button),
            ("portal", self.portal_table, self.portal_scan_button),
        ):
            entry = self._entries[name] = _Entry(view)
            entry.clicked.connect(lambda checked=False, b=button: (b if self.session_info() else self.open_button).click())
        self.cancel_selection = QShortcut(QKeySequence("Esc"), self.map_view)
        self.cancel_selection.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.cancel_selection.activated.connect(self.clear_selection_button.click)
        self._keys = []
        for key, fn in (("Ctrl+N", self.new_world_button.click), ("Ctrl+O", self.open_button.click), ("Ctrl+S", self.save_button.click),
                        ("Ctrl+Shift+S", self.save_as_button.click), ("Ctrl+0", self.fit_map),
                        ("F11", self.toggle_focus)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(fn)
            self._keys.append(shortcut)
        self.workspace_timer = QTimer(self)
        self.workspace_timer.timeout.connect(self.sync_status)
        self.workspace_timer.start(500)

    def locate_chunk(self):
        view = self.map_view
        dialog = QDialog(self)
        dialog.setWindowTitle("设置粘贴位置" if view.paste_mode else "定位区块")
        form = QFormLayout(dialog)
        values = []
        for label, value in zip(("区块 X", "区块 Z"), view.paste_anchor or (0, 0)):
            box = QSpinBox()
            box.setRange(-1874999, 1874999)
            box.setValue(value)
            form.addRow(label, box)
            values.append(box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("定位")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            view.locate_chunk(*(box.value() for box in values))
        dialog.deleteLater()

    def store_widths(self, pos, index):
        sizes = self.splitter.sizes()
        for i, width in enumerate((sizes[0], sizes[-1])):
            if width:
                self.settings.sidebar_widths[i] = width
        self._width_timer.start(400)

    def toggle_sidebar(self, index):
        self._focus_mode = False
        values = self.settings.sidebar_hidden
        values[index] = not values[index]
        self.sync_workspace()
        self.persist_workspace()

    def toggle_focus(self):
        if self.on_map():
            self._focus_mode = not self._focus_mode
            self.sync_workspace()

    def on_map(self):
        return self.center_stack.currentIndex() == 1 and self.chunk_center_stack.currentIndex() < 2

    def zoom_map(self, factor):
        view = self.biome_view if self.chunk_center_stack.currentIndex() else self.map_view
        if 0.001 <= view.transform().m11() * factor <= 128:
            view.scale(factor, factor)
            self.sync_status()

    def fit_map(self):
        if self.on_map():
            if self.chunk_center_stack.currentIndex() == 0:
                self.map_view.fit_to_map_bounds()
            elif self.biome_result:
                self.biome_view.fitInView(self.biome_view.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def cancel_render(self):
        if self.worker and self.rendering:
            self.worker.cancel()
            self.cancel_preview.setEnabled(False)
            self.status.showMessage("正在等待当前区块渲染结束…")

    def sync_workspace(self):
        opened = bool(self.session_info())
        on_map = self.on_map()
        sub = self.chunk_center_stack.currentIndex()
        self.chunk_biome_button.setChecked(sub == 1)
        self.chunk_more_button.setChecked(sub == 2)
        if not on_map:
            self._focus_mode = False
        left, right = self.settings.sidebar_hidden
        show_left = not self._workspace and not (on_map and (left or self._focus_mode))
        show_right = on_map and not right and not self._focus_mode
        key = (show_left, show_right, self._workspace)
        self.side_stack.setVisible(show_left)
        self.right_stack.setVisible(show_right)
        if self._layout_key != key:
            self._layout_key = key
            a, b = self.settings.sidebar_widths
            self.splitter.setSizes([a, max(380, self.width()-32-a*show_left-b*show_right), b])
        self.app_header.sync()
        self.strip.setVisible(on_map or opened)
        self.cancel_selection.setEnabled(on_map and sub == 0 and not self.loading)
        self.archive_stack.setCurrentIndex(int(opened))
        self.world_write_hint.setText(self.write_notice() if opened else "请先打开存档。")
        self.archive_hint.setText("编辑后自动同步到" + self.write_target() + "。")
        self.apply_level_button.setText("应用到" + self.write_target())
        for button in (self.close_world_button, self.save_as_button, self.browse):
            button.setVisible(opened)
        self.browse.setVisible(bool(getattr(self.session_info(), "original_path", None)))
        self.save_button.setVisible(opened and self.session.info.safe_operation_mode)
        for button in (self.left_toggle, self.focus_toggle, self.right_toggle):
            button.setVisible(on_map)
        self.left_toggle.setEnabled(not self._focus_mode)
        self.right_toggle.setEnabled(not self._focus_mode)
        self.left_toggle.setChecked(show_left)
        self.right_toggle.setChecked(show_right)
        self.focus_toggle.setChecked(self._focus_mode)
        self.focus_toggle.setText("退出专注" if self._focus_mode else "专注")
        for widget in (self.zoom_out, self.zoom_label, self.zoom_in, self.fit):
            widget.setVisible(on_map and (bool(self.biome_result) if sub else self.map_view.map_bounds is not None))
        self.locate.setVisible(on_map and sub == 0 and self.map_view.map_bounds is not None)
        self.locate.setEnabled(not self.loading)
        self.cancel_preview.setVisible(on_map and sub == 0 and self.rendering)
        if not self.rendering:
            self.cancel_preview.setEnabled(True)
        for shortcut in self._keys:
            shortcut.setEnabled(not self._workspace)
        self.sync_status()

    def sync_status(self):
        info = self.session_info()
        if self._io_busy:
            return
        path = getattr(info, "original_path", None)
        name = Path(path).name if path else "当前存档" if info else "未打开存档"
        self.session_name.setText(self.session_name.fontMetrics().elidedText(
            name, Qt.TextElideMode.ElideMiddle, max(60, self.session_name.width())))
        self.session_name.setToolTip(str(path or ""))
        pending = self.pending_pages()
        state = ""
        if info:
            state = "直接写入原档" if not info.safe_operation_mode else (
                "副本未保存" if self.unsaved_world() else "副本已保存" if self._saved_once else "安全副本")
        if pending:
            state += "  ·  待应用 " + str(len(pending))
        self.session_state.setText(state)
        self.session_state.setToolTip("、".join(pending) or self.write_notice())
        style = "color:#b44a14;font-weight:bold" if pending or "未保存" in state or "直接" in state else "color:#087568"
        if self.session_state.styleSheet() != style:
            self.session_state.setStyleSheet(style)
        busy = self.rendering or self.content_busy()
        self._started = (self._started or monotonic()) if busy else None
        self.elapsed.setText(f"{monotonic()-self._started:.0f} 秒" if busy else "")
        if self.on_map():
            view = self.biome_view if self.chunk_center_stack.currentIndex() else self.map_view
            self.zoom_label.setText(f"{view.transform().m11():.0%}")
        for name, data, title, count in (
            ("map", self.map_view.map_bounds is not None, "加载区块地图", ""),
            ("biome", self.biome_result is not None, "加载生物群系", ""),
            ("player", self.player_list.count(), "读取玩家", self.player_count_label.text()),
            ("art", self.map_art_list.count(), "读取地图画", self.map_art_count_label.text()),
            ("health", not self.health_report_text.document().isEmpty(), "开始体检", ""),
            ("browser", self.db_record_table.rowCount(), "扫描记录", ""),
            ("ticking_area", self.ticking_area_table.rowCount(), "扫描常加载区域", ""),
            ("village", self.village_table.rowCount(), "扫描村庄", ""),
            ("subjects", self.scoreboard_data is not None, "读取计分板", ""),
            ("rules", self.scoreboard_data is not None, "读取计分板", ""),
            ("portal", self.portal_table.rowCount(), "扫描传送门", self.portal_count_label.text()),
        ):
            entry = self._entries[name]
            entry.setVisible(not data)
            if data:
                continue
            text = title
            if not info:
                text = "打开存档"
            elif busy:
                text = "任务进行中…"
            elif name in self._failed_views or "失败" in count:
                text = "读取失败，点击重试"
            elif count.startswith("0 ") or name in self._scanned_views or "：0 个" in count:
                text = "暂无记录，重新读取"
            if entry.text() != text:
                entry.setText(text)
                entry.center()
            entry.setEnabled(not busy)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and not self.content_busy():
            path = Path(urls[0].toLocalFile())
            if path.is_dir() or path.suffix.lower() == ".bwplugin":
                event.setDropAction(Qt.DropAction.CopyAction)
                event.accept()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile() or self.content_busy():
            return
        path = Path(urls[0].toLocalFile())
        if path.is_dir():
            self.open_session_only(path)
        elif path.suffix.lower() == ".bwplugin":
            self.more_functions_page._import(filename=str(path))
        else:
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
