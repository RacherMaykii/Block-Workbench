from __future__ import annotations

from io import BytesIO
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from PySide6.QtCore import QEvent, QPoint, QTimer, QSize, QThread, Qt, QUrl
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import biome_editor
from core import diagnostics
from core.cache_manager import enforce_cache_limit, reset_cache_index
from core.constants import APP_DIR, APP_VERSION, BIOME_CACHE, CHUNK_LIBRARY, ISSUES_URL, ITEM_ICONS_CACHE, DIAGNOSTIC_DIR, LOG_DIR, MAP_CACHE, REPOSITORY_URL, RESOURCES, directory_size_bytes, ensure_app_dirs
from core.leveldb_backend import detect_backend
from core.level_dat import (
    DIFFICULTIES,
    GAME_TYPES,
    LevelDatInfo,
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
from core.map_art import MapArtEntry
from core.portal_tools import PortalScanResult, clear_portal_cache
from core.player_data import PlayerEntry
from core.scoreboard_tools import ScoreboardData
from core.settings import AppSettings, default_dialog_directory, load_settings, save_settings
from core.session import WorldSession
from core.world_tools import DbRecord
from ui.map_art_actions import MapArtActionsMixin
from ui.map_art_panel import MapArtPanel
from ui.archive_actions import ArchiveActionsMixin
from ui.archive_panel import ArchivePanel
from ui.biome_actions import BiomeActionsMixin
from ui.biome_panel import BiomePanel
from ui.biome_view import BiomeView
from ui.cache_actions import CacheActionsMixin
from ui.chunk_actions import ChunkActionsMixin
from ui.chunk_panel import ChunkPanel
from ui.helpers import (
    apply_soft_disabled_state,
    create_action_button,
    create_group,
    create_section_note,
    create_separator,
    thread_is_running,
)
from ui.map_view import MapView
from ui.nbt_tree import apply_tree_item_edit, populate_nbt_tree
from ui.player_actions import PlayerActionsMixin
from ui.player_panel import PlayerPanel
from ui.settings_actions import SettingsActionsMixin
from ui.settings_panel import SettingsPanel
from ui.scoreboard_actions import ScoreboardActionsMixin
from ui.ticking_area_actions import TickingAreaActionsMixin
from ui.world_tools_actions import WorldToolsActionsMixin
from ui.world_tools_panel import WorldToolsPanel
from ui.workers import (
    CacheClearWorker,
    CacheSizeWorker,
    OpenWorldWorker,
    PortalScanWorker,
)


class MainWindow(
    ArchiveActionsMixin,
    BiomeActionsMixin,
    CacheActionsMixin,
    ChunkActionsMixin,
    MapArtActionsMixin,
    PlayerActionsMixin,
    ScoreboardActionsMixin,
    SettingsActionsMixin,
    TickingAreaActionsMixin,
    WorldToolsActionsMixin,
    QMainWindow,
):
    def __init__(self) -> None:
        super().__init__()
        ensure_app_dirs()
        self.setWindowTitle("Block Workbench / 方块工坊")
        self.resize(1360, 860)
        self.setMinimumSize(1200, 700)  # 添加最小尺寸约束
        self.session: WorldSession | None = None
        self.dimension = "minecraft:overworld"
        self.current_package: object | None = None
        self.loading = False
        self.rendering = False
        self.settings: AppSettings = load_settings()
        self.render_step = self.settings.render_step
        self.map_cache_namespace: str | None = None
        self.pending_precision_reload = False
        self.worker_thread: QThread | None = None
        self.worker: OpenWorldWorker | None = None
        self.cache_size_thread: QThread | None = None
        self.cache_size_worker: CacheSizeWorker | None = None
        self.cache_clear_thread: QThread | None = None
        self.cache_clear_worker: CacheClearWorker | None = None
        self.cache_clear_dialog: QProgressDialog | None = None
        self.console_timer: QTimer | None = None
        self.map_art_thread: QThread | None = None
        self.map_art_worker: object | None = None
        self.map_art_cleanup_thread: QThread | None = None
        self.map_art_cleanup_worker: object | None = None
        self.portal_thread: QThread | None = None
        self.portal_worker: PortalScanWorker | None = None
        self.portal_scan_dialog: QProgressDialog | None = None
        self.chunk_copy_thread: QThread | None = None
        self.chunk_copy_worker: object | None = None
        self.chunk_paste_thread: QThread | None = None
        self.chunk_paste_worker: object | None = None
        self.chunk_delete_thread: QThread | None = None
        self.chunk_delete_worker: object | None = None
        self.chunk_operation_dialog: QProgressDialog | None = None
        self.biome_load_thread: QThread | None = None
        self.biome_load_worker: object | None = None
        self.biome_draft_save_thread: QThread | None = None
        self.biome_draft_save_worker: object | None = None
        self.biome_apply_thread: QThread | None = None
        self.biome_apply_worker: object | None = None
        self.biome_operation_dialog: QProgressDialog | None = None
        self.biome_result = None
        self.biome_draft_dirty = False
        self.biome_draft_revision = 0
        self.biome_draft_save_pending: tuple[bool, int] | None = None
        self.active_biome_slot = "primary"
        self.map_art_entries: list[MapArtEntry] = []
        self.portal_scan_result: PortalScanResult | None = None
        self.world_tool_records: list[DbRecord] = []
        self.scoreboard_data: ScoreboardData | None = None
        self.scoreboard_original_key: bytes | None = None
        self.scoreboard_syncing = False
        self.level_info: LevelDatInfo | None = None
        self.level_info_default_bytes: bytes | None = None
        self.level_info_syncing = False
        self.player_entries: list[PlayerEntry] = []

        self.map_view = MapView()
        self.map_view.selectionChanged.connect(self.on_selection_changed)
        self.map_view.pastePositionChanged.connect(self.on_paste_position_changed)
        self.map_view.chunkHovered.connect(self.on_hover)
        self.biome_view = BiomeView()
        self.biome_view.pixelHovered.connect(self.on_biome_hover)
        self.biome_view.draftChanged.connect(self.on_biome_draft_changed)
        self.biome_view.undoStateChanged.connect(self.on_biome_undo_state_changed)
        self.biome_view.biomePicked.connect(self.on_biome_picked)
        self.biome_autosave_timer = QTimer(self)
        self.biome_autosave_timer.setSingleShot(True)
        self.biome_autosave_timer.setInterval(1200)
        self.biome_autosave_timer.timeout.connect(lambda: self.save_biome_draft(quiet=True))
        self.biome_filter_refresh_timer = QTimer(self)
        self.biome_filter_refresh_timer.setSingleShot(True)
        self.biome_filter_refresh_timer.setInterval(700)
        self.biome_filter_refresh_timer.timeout.connect(lambda: self.populate_biome_filter(preserve_selection=True))
        self.archive_panel_builder = ArchivePanel(self)
        self.biome_panel_builder = BiomePanel(self)
        self.chunk_panel_builder = ChunkPanel(self)
        self.map_art_panel_builder = MapArtPanel(self)
        self.player_panel_builder = PlayerPanel(self)
        self.settings_panel_builder = SettingsPanel(self)
        self.world_tools_panel_builder = WorldToolsPanel(self)

        self._build_actions()
        self._build_menu_bar()
        self._build_shell()
        self._build_status_overlay()
        self._build_shortcuts()
        self.start_console_timer()
        self.refresh_library()
        self.update_actions()
        self.try_recover_session()
        self._record_launch_and_maybe_prompt_star()

    def _record_launch_and_maybe_prompt_star(self) -> None:
        if self.settings.star_prompt_shown:
            return
        self.settings.launch_count = max(0, int(self.settings.launch_count)) + 1
        should_prompt = self.settings.launch_count == 10
        if should_prompt:
            self.settings.star_prompt_shown = True
        save_settings(self.settings)
        if should_prompt:
            QTimer.singleShot(500, self._show_star_prompt)

    def _show_star_prompt(self) -> None:
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Icon.Information)
        message.setWindowTitle("感谢使用方块工坊")
        message.setText("你已经打开方块工坊 10 次了。")
        message.setInformativeText(
            "如果使用中遇到问题、希望改进某个功能，欢迎到 Issues 里告诉我。\n"
            "如果它已经帮到你，也欢迎到 GitHub 给一个 Star，这会很有帮助。"
        )
        issue_button = message.addButton("遇到问题 / 提建议", QMessageBox.ButtonRole.ActionRole)
        star_button = message.addButton("满意，去给 Star", QMessageBox.ButtonRole.AcceptRole)
        message.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        message.exec()
        clicked = message.clickedButton()
        if clicked is issue_button:
            QDesktopServices.openUrl(QUrl(ISSUES_URL))
        elif clicked is star_button:
            QDesktopServices.openUrl(QUrl(REPOSITORY_URL))

    def _build_actions(self) -> None:
        self.open_action = QAction("打开存档", self)
        self.open_action.triggered.connect(self.open_world)
        self.save_action = QAction("保存回原存档", self)
        self.save_action.triggered.connect(self.save_world)
        self.save_as_action = QAction("另存为", self)
        self.save_as_action.triggered.connect(self.save_world_as)
        self.copy_action = QAction("复制选区到区块库", self)
        self.copy_action.triggered.connect(self.copy_selection)
        self.paste_action = QAction("粘贴当前区块包", self)
        self.paste_action.triggered.connect(self.paste_current_package)
        self.delete_selection_action = QAction("删除选区", self)
        self.delete_selection_action.triggered.connect(self.delete_selection)
        self.clear_selection_action = QAction("清除选择", self)
        self.clear_selection_action.triggered.connect(self.clear_all_selection_state)
        self.export_png_action = QAction("导出 PNG...", self)
        self.export_png_action.triggered.connect(self.export_png)

        self.open_page_action = QAction("存档", self, checkable=True)
        self.chunk_page_action = QAction("区块操作", self, checkable=True)
        self.map_art_page_action = QAction("地图画", self, checkable=True)
        self.player_page_action = QAction("玩家", self, checkable=True)
        self.world_page_action = QAction("世界工具", self, checkable=True)
        self.settings_page_action = QAction("设置", self, checkable=True)
        self.page_action_group = QActionGroup(self)
        for action in (
            self.open_page_action,
            self.chunk_page_action,
            self.map_art_page_action,
            self.player_page_action,
            self.world_page_action,
            self.settings_page_action,
        ):
            self.page_action_group.addAction(action)
        self.open_page_action.triggered.connect(lambda: self.switch_module(0))
        self.chunk_page_action.triggered.connect(lambda: self.switch_module(1))
        self.map_art_page_action.triggered.connect(lambda: self.switch_module(2))
        self.player_page_action.triggered.connect(lambda: self.switch_module(3))
        self.world_page_action.triggered.connect(lambda: self.switch_module(4))
        self.settings_page_action.triggered.connect(lambda: self.switch_module(5))
        self.open_page_action.setChecked(True)

    def _build_shortcuts(self) -> None:
        self.biome_undo_shortcut = QShortcut(QKeySequence.StandardKey.Undo, self)
        self.biome_undo_shortcut.activated.connect(self.undo_biome_edit)
        self.biome_redo_shortcut = QShortcut(QKeySequence.StandardKey.Redo, self)
        self.biome_redo_shortcut.activated.connect(self.redo_biome_edit)

    def _build_menu_bar(self) -> None:
        file_menu = self.menuBar().addMenu("存档")
        file_menu.addAction(self.open_action)
        file_menu.addAction(self.save_action)
        file_menu.addAction(self.save_as_action)

        chunk_menu = self.menuBar().addMenu("区块操作")
        chunk_menu.addAction(self.chunk_page_action)
        chunk_menu.addSeparator()
        chunk_menu.addAction(self.copy_action)
        chunk_menu.addAction(self.paste_action)
        chunk_menu.addAction(self.delete_selection_action)
        chunk_menu.addAction(self.clear_selection_action)
        chunk_menu.addSeparator()
        chunk_menu.addAction(self.export_png_action)

        map_art_menu = self.menuBar().addMenu("地图画")
        map_art_menu.addAction(self.map_art_page_action)

        player_menu = self.menuBar().addMenu("玩家")
        player_menu.addAction(self.player_page_action)

        module_menu = self.menuBar().addMenu("功能模块")
        module_menu.addAction(self.open_page_action)
        module_menu.addAction(self.chunk_page_action)
        module_menu.addAction(self.map_art_page_action)
        module_menu.addAction(self.player_page_action)
        module_menu.addAction(self.world_page_action)
        module_menu.addAction(self.settings_page_action)

    def _build_shell(self) -> None:
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("appHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 10, 16, 10)
        header_layout.setSpacing(12)

        app_icon = QLabel()
        app_icon.setObjectName("appIcon")
        icon_path = RESOURCES / "app_icons" / "app_icon_s.png"
        if icon_path.exists():
            pixmap = QPixmap(str(icon_path)).scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            app_icon.setPixmap(pixmap)
            app_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(app_icon)

        title_block = QVBoxLayout()
        title_block.setSpacing(0)
        title = QLabel("方块工坊")
        title.setObjectName("appTitle")
        english_title = QLabel("Block Workbench")
        english_title.setObjectName("appEnglishTitle")
        subtitle = QLabel("Craft Your Bedrock World - 重塑你的基岩世界")
        subtitle.setObjectName("appSubtitle")
        title_block.addWidget(title)
        title_block.addWidget(english_title)
        title_block.addWidget(subtitle)
        header_layout.addLayout(title_block)
        header_layout.addStretch(1)

        # 右侧模块按钮
        self.module_buttons: list[QPushButton] = []
        module_container = QFrame()
        module_container.setObjectName("moduleContainer")
        module_container_layout = QHBoxLayout(module_container)
        module_container_layout.setContentsMargins(0, 0, 0, 0)
        module_container_layout.setSpacing(8)
        module_container_layout.addStretch()

        module_info = [
            ("存档", "chest_close_s.png"),
            ("区块操作", "chunk_s.png"),
            ("地图画", "map_s.png"),
            ("玩家", "Player_Head_s.png"),
            ("世界工具", "Jigsaw_Block_s.png"),
            ("设置", "command_block_s.png"),
        ]
        for index, (text, icon_name) in enumerate(module_info):
            button = QToolButton()
            button.setText(text)
            button.setCheckable(True)
            button.setObjectName("moduleButton")
            button.setToolTip(text)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            icon_path = RESOURCES / "app_icons" / icon_name
            if icon_path.exists():
                button.setIcon(QIcon(str(icon_path)))
            button.clicked.connect(lambda checked=False, page=index: self.switch_module(page))
            module_container_layout.addWidget(button)
            self.module_buttons.append(button)
            if index == 0:
                self.archive_button = button

        header_layout.addWidget(module_container)
        root_layout.addWidget(header)

        body = QHBoxLayout()
        body.setContentsMargins(12, 12, 12, 12)
        body.setSpacing(12)
        root_layout.addLayout(body, 1)

        self.side_stack = QStackedWidget()
        self.side_stack.setObjectName("sideStack")
        self.side_stack.setFixedWidth(260)
        self.side_stack.addWidget(self._scrollable_panel(self._build_archive_page()))
        self.side_stack.addWidget(self._scrollable_panel(self._build_chunk_page()))
        self.side_stack.addWidget(self._scrollable_panel(self._build_map_art_side_page()))
        self.side_stack.addWidget(self._scrollable_panel(self._build_player_side_page()))
        self.side_stack.addWidget(self._scrollable_panel(self._build_world_tools_page()))
        self.side_stack.addWidget(self._scrollable_panel(self._build_settings_page()))
        body.addWidget(self.side_stack)

        self.center_stack = QStackedWidget()
        self.center_stack.setObjectName("centerStack")
        self.center_stack.addWidget(self._build_archive_center_page())
        center_panel = QFrame()
        center_panel.setObjectName("mapPanel")
        center_layout = QVBoxLayout(center_panel)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)
        map_bar = QFrame()
        map_bar.setObjectName("mapBar")
        map_bar_layout = QHBoxLayout(map_bar)
        map_bar_layout.setContentsMargins(12, 8, 12, 8)
        map_bar_layout.setSpacing(10)
        
        title_block = QVBoxLayout()
        title_block.setContentsMargins(0, 0, 0, 0)
        title_block.setSpacing(2)
        self.map_title = QLabel("地图预览")
        self.map_title.setObjectName("panelTitle")
        self.map_hint = QLabel("左键选择/放置预览，右键拖动画布，滚轮缩放")
        self.map_hint.setObjectName("mutedText")
        title_block.addWidget(self.map_title)
        title_block.addWidget(self.map_hint)
        
        map_bar_layout.addLayout(title_block)
        map_bar_layout.addStretch(1)
        map_bar_layout.addWidget(QLabel("预览精度"))
        self.precision_combo = QComboBox()
        self.precision_combo.addItem("8x8 方块/像素（默认）", 8)
        self.precision_combo.addItem("16x16 方块/像素（最快）", 16)
        self.precision_combo.addItem("4x4 方块/像素", 4)
        self.precision_combo.addItem("2x2 方块/像素", 2)
        self.precision_combo.addItem("1x1 方块/像素（细）", 1)
        for index in range(self.precision_combo.count()):
            if int(self.precision_combo.itemData(index)) == self.render_step:
                self.precision_combo.setCurrentIndex(index)
                break
        self.precision_combo.currentIndexChanged.connect(self.on_precision_changed)
        map_bar_layout.addWidget(self.precision_combo)
        center_layout.addWidget(map_bar)
        center_layout.addWidget(self.map_view, 1)
        self.chunk_center_stack = QStackedWidget()
        self.chunk_center_stack.addWidget(center_panel)
        self.chunk_center_stack.addWidget(self._build_biome_center_page())
        self.center_stack.addWidget(self.chunk_center_stack)
        self.center_stack.addWidget(self._build_map_art_center_page())
        self.center_stack.addWidget(self._build_player_center_page())
        self.center_stack.addWidget(self._build_world_tools_center_page())
        self.center_stack.addWidget(self._build_settings_center_page())
        body.addWidget(self.center_stack, 1)

        self.right_stack = QStackedWidget()
        self.right_stack.setFixedWidth(280)
        self.library_panel = QFrame()
        self.library_panel.setObjectName("libraryPanel")
        library_layout = QVBoxLayout(self.library_panel)
        library_layout.setContentsMargins(10, 10, 10, 10)
        library_layout.setSpacing(8)
        library_header = QHBoxLayout()
        library_title = QLabel("区块库")
        library_title.setObjectName("panelTitle")
        self.library_count_label = QLabel("0 个")
        self.library_count_label.setObjectName("mutedText")
        library_header.addWidget(library_title)
        library_header.addStretch(1)
        library_header.addWidget(self.library_count_label)
        library_layout.addLayout(library_header)
        self.library_list = QListWidget()
        self.library_list.setObjectName("libraryList")
        self.library_list.setViewMode(QListView.ViewMode.IconMode)
        self.library_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.library_list.setMovement(QListView.Movement.Static)
        self.library_list.itemClicked.connect(self.select_package)
        self.library_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.library_list.customContextMenuRequested.connect(self.show_library_context_menu)
        self.library_list.viewport().installEventFilter(self)
        library_layout.addWidget(self.library_list, 1)
        self.right_stack.addWidget(self.library_panel)
        self.biome_right_panel = self._build_biome_right_panel()
        self.right_stack.addWidget(self._scrollable_panel(self.biome_right_panel))
        body.addWidget(self.right_stack)

        self.switch_module(0)
        self.setCentralWidget(root)

    def _build_biome_right_panel(self) -> QWidget:
        return self.biome_panel_builder.build_right_panel()

    def _build_archive_page(self) -> QWidget:
        return self.archive_panel_builder.build_page()

    def _build_chunk_page(self) -> QWidget:
        return self.chunk_panel_builder.build_page()

    def _build_biome_side_page(self) -> QWidget:
        return self.biome_panel_builder.build_side_page()


    def _switch_chunk_sub_page(self, index: int, active: QPushButton, inactive: QPushButton) -> None:
        self.chunk_side_stack.setCurrentIndex(index)
        active.setChecked(True)
        inactive.setChecked(False)

    def _build_biome_center_page(self) -> QWidget:
        return self.biome_panel_builder.build_center_page()


    def _build_map_art_side_page(self) -> QWidget:
        return self.map_art_panel_builder.build_side_page()

    def _build_map_art_center_page(self) -> QWidget:
        return self.map_art_panel_builder.build_center_page()

    def _build_player_side_page(self) -> QWidget:
        return self.player_panel_builder.build_side_page()

    def _build_player_center_page(self) -> QWidget:
        return self.player_panel_builder.build_center_page()

    def _build_world_tools_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_page()

    def _build_world_tools_center_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_center_page()

    def _tool_page(self, title_text: str, hint_text: str) -> tuple[QFrame, QVBoxLayout, QHBoxLayout]:
        page = QFrame()
        page.setObjectName("mapPanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QFrame()
        header.setObjectName("mapBar")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 8, 12, 8)
        
        title_block = QVBoxLayout()
        title_block.setContentsMargins(0, 0, 0, 0)
        title_block.setSpacing(2)
        title = QLabel(title_text)
        title.setObjectName("panelTitle")
        hint = QLabel(hint_text)
        hint.setObjectName("mutedText")
        title_block.addWidget(title)
        title_block.addWidget(hint)
        
        header_layout.addLayout(title_block)
        header_layout.addStretch(1)
        layout.addWidget(header)
        return page, layout, header_layout

    def _build_health_tool_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_health_tool_page()

    def _build_data_browser_tool_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_data_browser_tool_page()

    def _build_record_tool_page(self, title: str, category: str, exportable: bool = False, destructive: bool = True) -> QWidget:
        return self.world_tools_panel_builder.build_record_tool_page(title, category, exportable, destructive)

    def _build_ticking_area_tool_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_ticking_area_tool_page()

    def _build_scoreboard_tool_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_scoreboard_tool_page()

    def _build_portal_tool_page(self) -> QWidget:
        return self.world_tools_panel_builder.build_portal_tool_page()

    def _record_table(self) -> QTableWidget:
        return self.world_tools_panel_builder.record_table()

    def _build_archive_center_page(self) -> QWidget:
        return self.archive_panel_builder.build_center_page()

    def _world_spinbox(self) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(-30000000, 30000000)
        return spin

    def _build_settings_page(self) -> QWidget:
        return self.settings_panel_builder.build_page()

    def _build_settings_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_center_page()

    def _build_settings_help_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_help_center_page()

    def _build_archive_read_settings_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_archive_read_center_page()

    def _build_advanced_settings_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_advanced_center_page()

    def _build_console_settings_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_console_center_page()

    def _build_chunk_read_settings_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_chunk_read_center_page()

    def _build_cache_settings_center_page(self) -> QWidget:
        return self.settings_panel_builder.build_cache_center_page()

    def _panel_page(self, title: str) -> QWidget:
        page = QFrame()
        page.setObjectName("sidePanel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        label = QLabel(title)
        label.setObjectName("panelTitle")
        layout.addWidget(label)
        return page

    def _scrollable_panel(self, widget: QWidget, object_name: str = "sideScrollArea") -> QScrollArea:
        scroll_area = QScrollArea()
        scroll_area.setObjectName(object_name)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll_area.setWidget(widget)
        return scroll_area

    def _group(self, title: str) -> QFrame:
        return create_group(title)

    def _section_note(self, text: str) -> QLabel:
        return create_section_note(text)

    def _separator(self) -> QFrame:
        return create_separator()

    def _action_button(self, text: str, slot, primary: bool = False) -> QPushButton:
        return create_action_button(text, slot, self._run_button_action, self, primary=primary)

    def _run_button_action(self, button, slot) -> None:
        reason = button.property("disabledReason")
        if reason:
            self._show_disabled_reason(str(reason))
            return
        slot()

    def _set_button_available(self, button, available: bool, reason: str = "") -> None:
        apply_soft_disabled_state(
            button,
            available,
            reason,
            self._refresh_widget_style,
            self,
        )

    def _show_disabled_reason(self, reason: str) -> None:
        if not reason:
            reason = "当前状态下暂时不能使用这个功能。"
        self.status.showMessage(reason, 3500)
        QMessageBox.information(self, "暂时不可用", reason)

    def _refresh_widget_style(self, widget) -> None:
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()

    def _color_icon(self, color: QColor, size: int = 18) -> QIcon:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#5d6b72"), 1))
        painter.setBrush(color)
        painter.drawRect(2, 2, size - 4, size - 4)
        painter.end()
        return QIcon(pixmap)

    def _text_icon(self, text: str, size: int = 18) -> QIcon:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor("#0f766e"), 2))
        painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, text)
        painter.end()
        return QIcon(pixmap)

    def _tool_icon(self, kind: str, size: int = 18) -> QIcon:
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ink = QColor("#0f766e")
        fill = QColor("#dff1ee")
        pen = QPen(ink, 1.8)
        painter.setPen(pen)
        painter.setBrush(fill)
        if kind == "pencil":
            painter.setBrush(QColor("#f7d06f"))
            points = [
                pixmap.rect().topLeft() + QPoint(11, 2),
                pixmap.rect().topLeft() + QPoint(16, 7),
                pixmap.rect().topLeft() + QPoint(7, 16),
                pixmap.rect().topLeft() + QPoint(3, 17),
                pixmap.rect().topLeft() + QPoint(4, 13),
            ]
            painter.drawPolygon(points)
            painter.drawLine(4, 13, 7, 16)
        elif kind == "box":
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(4, 4, 10, 10)
        elif kind == "circle":
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawEllipse(4, 4, 10, 10)
        elif kind == "bucket":
            path = QPainterPath()
            path.moveTo(5, 6)
            path.lineTo(10, 3)
            path.lineTo(15, 8)
            path.lineTo(9, 14)
            path.closeSubpath()
            painter.drawPath(path)
            painter.drawLine(13, 12, 16, 16)
        elif kind == "eyedropper":
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(5, 13, 13, 5)
            painter.drawLine(11, 3, 15, 7)
            painter.drawLine(13, 5, 15, 3)
            painter.drawLine(5, 13, 3, 16)
            painter.drawLine(3, 16, 7, 15)
            painter.drawLine(7, 15, 5, 13)
        elif kind in {"undo", "redo"}:
            clockwise = kind == "redo"
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawArc(4, 4, 10, 10, (30 if clockwise else 140) * 16, (280 if clockwise else -280) * 16)
            if clockwise:
                painter.drawLine(13, 3, 15, 7)
                painter.drawLine(13, 3, 9, 4)
            else:
                painter.drawLine(5, 3, 3, 7)
                painter.drawLine(5, 3, 9, 4)
        else:
            painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, kind[:1].upper())
        painter.end()
        return QIcon(pixmap)

    def _biome_paint_button(self, title: str, biome_id: int) -> QToolButton:
        button = QToolButton()
        button.setObjectName("panelButton")
        button.setText(title)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        button.setCheckable(True)
        menu = QMenu(button)
        restore_action = menu.addAction("还原笔刷")
        restore_action.setIcon(self._color_icon(QColor("#f3f6f7")))
        restore_action.triggered.connect(lambda _checked=False, target=button: self.set_biome_button_value(target, -1))
        menu.addSeparator()
        for option_id, label in biome_editor.biome_options():
            action = menu.addAction(label)
            action.setIcon(self._color_icon(biome_editor.biome_color(option_id)))
            action.triggered.connect(lambda _checked=False, value=option_id, target=button: self.set_biome_button_value(target, value))
        button.setMenu(menu)
        button.setProperty("biome_id", int(biome_id))
        return button

    def set_biome_button_value(self, button: QToolButton, biome_id: int) -> None:
        button.setProperty("biome_id", int(biome_id))
        if button is getattr(self, "biome_primary_button", None):
            self.settings.biome_primary = int(biome_id)
        elif button is getattr(self, "biome_secondary_button", None):
            self.settings.biome_secondary = int(biome_id)
        save_settings(self.settings)
        self._refresh_biome_paint_buttons()
        if (
            (button is getattr(self, "biome_primary_button", None) and self.active_biome_slot == "primary")
            or (button is getattr(self, "biome_secondary_button", None) and self.active_biome_slot == "secondary")
        ):
            self.select_biome_paint_slot(self.active_biome_slot)

    def on_biome_picked(self, biome_id: int) -> None:
        if biome_id == biome_editor.NO_BIOME:
            self.status.showMessage("当前位置没有可取样的生物群系")
            return
        target = self.biome_primary_button if self.active_biome_slot == "primary" else self.biome_secondary_button
        self.set_biome_button_value(target, int(biome_id))
        self.status.showMessage(f"已吸取生物群系：{biome_editor.biome_label(int(biome_id))}")

    def _refresh_biome_paint_buttons(self) -> None:
        for button, slot in (
            (getattr(self, "biome_primary_button", None), "primary"),
            (getattr(self, "biome_secondary_button", None), "secondary"),
        ):
            if button is None:
                continue
            biome_id = int(button.property("biome_id") or 0)
            if biome_id < 0:
                button.setText("\u8fd8\u539f")
                color = QColor("#f3f6f7")
            else:
                button.setText(biome_editor.biome_label(biome_id))
                color = biome_editor.biome_color(biome_id)
            button.setIcon(self._color_icon(color))
            button.setChecked(getattr(self, "active_biome_slot", "primary") == slot)

    def _show_modal_progress(self, title: str, message: str) -> QProgressDialog:
        dialog = QProgressDialog(message, "", 0, 0, self)
        dialog.setWindowTitle(title)
        dialog.setCancelButton(None)
        dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        dialog.show()
        QApplication.processEvents()
        return dialog

    def _build_status_overlay(self) -> None:
        self.status = self.statusBar()
        self.coord_label = QLabel("未打开存档")
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(320)
        self.progress.setVisible(False)
        self.status.addPermanentWidget(self.coord_label)
        self.status.addPermanentWidget(self.progress)

    def switch_module(self, index: int) -> None:
        if hasattr(self, "side_stack"):
            self.side_stack.setCurrentIndex(index)
        if hasattr(self, "center_stack"):
            self.center_stack.setCurrentIndex(index)
        if hasattr(self, "right_stack"):
            self.right_stack.setVisible(index == 1)
            if index == 1 and hasattr(self, "chunk_center_stack"):
                self.right_stack.setCurrentIndex(1 if self.chunk_center_stack.currentIndex() == 1 else 0)
        if hasattr(self, "module_buttons"):
            for button_index, button in enumerate(self.module_buttons):
                button.setChecked(button_index == index)
        actions = (
            self.open_page_action,
            self.chunk_page_action,
            self.map_art_page_action,
            self.player_page_action,
            self.world_page_action,
            self.settings_page_action,
        )
        if 0 <= index < len(actions):
            actions[index].setChecked(True)
        self.update_actions()


    def set_loading(self, loading: bool, message: str = "") -> None:
        self.loading = loading
        self.progress.setVisible(loading)
        if loading:
            self.progress.setValue(0)
            self.status.showMessage(message or "正在加载")
        else:
            self.status.clearMessage()
        self.update_actions()

    def update_actions(self) -> None:
        is_open = bool(self.session and self.session.is_open)
        session_safe_mode = bool(self.session and self.session.info and self.session.info.safe_operation_mode)
        has_selection = bool(self.map_view.selected)
        has_paste = bool(self.current_package and self.map_view.paste_anchor)
        has_map = self.map_view.map_bounds is not None
        chunk_operation_busy = (
            self._thread_is_running(self.chunk_copy_thread)
            or self._thread_is_running(self.chunk_paste_thread)
            or self._thread_is_running(self.chunk_delete_thread)
        )
        biome_busy = self._thread_is_running(self.biome_load_thread) or self._thread_is_running(self.biome_apply_thread)

        can_open = not self.loading and not chunk_operation_busy and not biome_busy
        can_save = is_open and not self.loading and not chunk_operation_busy and not biome_busy
        can_save_as = is_open and not self.loading and not chunk_operation_busy and not biome_busy
        can_copy = is_open and has_selection and not self.loading and not chunk_operation_busy and not biome_busy
        can_paste = is_open and has_paste and not self.loading and not chunk_operation_busy and not biome_busy
        can_delete = is_open and has_selection and not self.loading and not chunk_operation_busy and not biome_busy
        can_clear = is_open and (has_selection or bool(self.current_package)) and not self.loading and not chunk_operation_busy and not biome_busy
        can_export = has_map and not self.loading and not self.rendering and not chunk_operation_busy and not biome_busy
        can_load_chunk_map = is_open and not self.loading and not self.rendering and not chunk_operation_busy and not biome_busy
        map_art_busy = self._thread_is_running(self.map_art_thread) or self._thread_is_running(self.map_art_cleanup_thread)
        can_scan_map_art = is_open and not self.loading and not map_art_busy and not chunk_operation_busy and not biome_busy
        can_scan_portals = is_open and not self.loading and not self._thread_is_running(self.portal_thread) and not chunk_operation_busy and not biome_busy
        has_selected_map_art = is_open and bool(getattr(self, "map_art_list", None) and self.map_art_list.selectedItems())

        def base_reason(*, allow_rendering: bool = True, map_art: bool = False) -> str:
            if self.loading:
                return "当前正在执行任务，请等待完成。"
            if chunk_operation_busy:
                return "区块复制、粘贴或删除正在进行，请等待完成。"
            if biome_busy:
                return "生物群系任务正在进行，请等待完成。"
            if map_art and map_art_busy:
                return "地图画正在读取或清理，请等待完成。"
            if self.rendering and not allow_rendering:
                return "区块地图正在渲染，完成后才能使用这个功能。"
            return ""

        def needs_world_reason() -> str:
            return base_reason() or "请先打开一个存档。"

        self.open_action.setEnabled(can_open)
        self.save_action.setEnabled(can_save)
        self.save_action.setText("保存回原存档" if session_safe_mode or not is_open else "直接模式：无需保存")
        self.save_as_action.setEnabled(can_save_as)
        self.copy_action.setEnabled(can_copy)
        self.paste_action.setEnabled(can_paste)
        self.delete_selection_action.setEnabled(can_delete)
        self.clear_selection_action.setEnabled(can_clear)
        self.export_png_action.setEnabled(can_export)

        self._set_button_available(self.open_button, can_open, base_reason() or "当前无法打开新存档。")
        self._set_button_available(self.save_button, can_save, needs_world_reason())
        self.save_button.setText("保存回原存档" if session_safe_mode or not is_open else "直接模式：无需保存")
        self._set_button_available(self.save_as_button, can_save_as, needs_world_reason())
        if hasattr(self, "cache_write_checkbox"):
            self.cache_write_checkbox.setEnabled(not self.loading and not self.rendering and not chunk_operation_busy)
        if hasattr(self, "safe_operation_checkbox"):
            self.safe_operation_checkbox.setEnabled(not is_open and not self.loading and not self.rendering and not chunk_operation_busy)
        if hasattr(self, "settings_safe_operation_checkbox"):
            self.settings_safe_operation_checkbox.setEnabled(not is_open and not self.loading and not self.rendering and not chunk_operation_busy)
        if hasattr(self, "chunk_read_mode_combo"):
            self.chunk_read_mode_combo.setEnabled(not self.loading and not self.rendering and not chunk_operation_busy)
        if hasattr(self, "worker_count_combo"):
            self.worker_count_combo.setEnabled(not self.loading and not self.rendering and not chunk_operation_busy)
        self._set_button_available(self.load_chunk_map_button, can_load_chunk_map, base_reason(allow_rendering=False) or "请先打开一个存档。")
        self._set_button_available(self.copy_button, can_copy, base_reason() or ("请先打开一个存档。" if not is_open else "请先选择要复制的区块。"))
        self._set_button_available(self.paste_button, can_paste, base_reason() or ("请先打开一个存档。" if not is_open else "请先从区块库选择区块包，并在地图上选择粘贴位置。"))
        self._set_button_available(self.delete_selection_button, can_delete, base_reason() or ("请先打开一个存档。" if not is_open else "请先选择要删除的区块。"))
        self._set_button_available(self.clear_selection_button, can_clear, base_reason() or ("请先打开一个存档。" if not is_open else "当前没有选区或区块库选择可清除。"))
        self._set_button_available(self.export_button, can_export, base_reason(allow_rendering=False) or ("请先加载区块地图。" if not has_map else "当前不能导出图像。"))
        if hasattr(self, "chunk_more_button"):
            self._set_button_available(self.chunk_more_button, is_open and not self.loading and not chunk_operation_busy and not biome_busy, base_reason() or "请先打开一个存档。")
        if hasattr(self, "load_biome_button"):
            self._set_button_available(self.load_biome_button, is_open and not self.loading and not chunk_operation_busy and not biome_busy, base_reason() or "请先打开一个存档。")
        if hasattr(self, "save_biome_draft_button"):
            self._set_button_available(self.save_biome_draft_button, bool(self.biome_result) and not biome_busy, base_reason() or "请先加载生物群系。")
        if hasattr(self, "reset_biome_button"):
            self._set_button_available(self.reset_biome_button, bool(self.biome_result) and not biome_busy, base_reason() or "请先加载生物群系。")
        if hasattr(self, "apply_biome_button"):
            self._set_button_available(self.apply_biome_button, bool(self.biome_result) and not biome_busy, base_reason() or "请先加载生物群系。")
        self._set_button_available(self.scan_map_art_button, can_scan_map_art, base_reason(map_art=True) or "请先打开一个存档。")
        self._set_button_available(self.import_map_art_package_button, can_scan_map_art, base_reason(map_art=True) or "请先打开一个存档。")
        self._set_button_available(self.export_selected_map_art_button, has_selected_map_art and not self.loading and not chunk_operation_busy, base_reason() or ("请先打开一个存档。" if not is_open else "请先选择要导出的地图画。"))
        self._set_button_available(self.delete_selected_map_art_button, has_selected_map_art and not self.loading and not chunk_operation_busy, base_reason() or ("请先打开一个存档。" if not is_open else "请先选择要删除的地图画。"))
        self._set_button_available(self.delete_blank_map_art_button, can_scan_map_art, base_reason(map_art=True) or "请先打开一个存档。")
        self._set_button_available(self.scan_players_button, is_open and not self.loading and not chunk_operation_busy, base_reason() or "请先打开一个存档。")
        self._set_button_available(self.clear_players_button, is_open and not self.loading and not chunk_operation_busy, base_reason() or "请先打开一个存档。")
        self._set_button_available(self.portal_scan_button, can_scan_portals, base_reason() or "请先打开一个存档。")
        self._set_button_available(self.clear_portal_cache_button, is_open and not self.loading and not chunk_operation_busy, base_reason() or "请先打开一个存档。")
        self._set_button_available(self.apply_level_button, is_open and self.level_info is not None and not self.loading and not chunk_operation_busy, base_reason() or ("请先打开一个存档。" if not is_open else "请先读取或加载存档信息。"))
        self._set_button_available(self.restore_level_button, is_open and self.level_info is not None and self.level_info_default_bytes is not None and not self.loading and not chunk_operation_busy, base_reason() or ("请先打开一个存档。" if not is_open else "没有可恢复的已加载默认值。"))
        self.library_list.setEnabled(is_open and has_map and not self.loading and not chunk_operation_busy and not biome_busy)
        self._update_selection_metrics()

        if hasattr(self, "archive_button"):
            icon_name = "chest_open_s.png" if is_open else "chest_close_s.png"
            icon_path = RESOURCES / "app_icons" / icon_name
            if icon_path.exists():
                self.archive_button.setIcon(QIcon(str(icon_path)))

    def _thread_is_running(self, thread: QThread | None) -> bool:
        return thread_is_running(thread)

    def switch_world_tool_page(self, index: int) -> None:
        self.world_tool_stack.setCurrentIndex(index)
        for button_index, button in enumerate(self.world_tool_buttons):
            button.setChecked(button_index == index)

    def _update_selection_metrics(self) -> None:
        count = len(self.map_view.selected)
        self.selection_count_value.setText(str(count))
        if not self.map_view.selected:
            self.selection_size_value.setText("0x0")
            return
        min_cx = min(cx for cx, _ in self.map_view.selected)
        max_cx = max(cx for cx, _ in self.map_view.selected)
        min_cz = min(cz for _, cz in self.map_view.selected)
        max_cz = max(cz for _, cz in self.map_view.selected)
        self.selection_size_value.setText(f"{max_cx - min_cx + 1}x{max_cz - min_cz + 1}")

    def on_precision_changed(self) -> None:
        self.render_step = int(self.precision_combo.currentData())
        self.settings.render_step = self.render_step
        save_settings(self.settings)
        self.map_view.set_chunk_pixels(16 // self.render_step)
        if self.session and self.session.is_open and (self.map_view.map_bounds is not None or self.rendering):
            self.reload_current_world_preview()
        elif self._thread_is_running(self.worker_thread):
            self.pending_precision_reload = True
            if self.worker is not None:
                self.worker.cancel()
            self.status.showMessage("预览精度已保存，当前加载结束后会重新加载")

    def try_recover_session(self) -> None:
        probe = WorldSession()
        if not probe.has_recoverable_session():
            return
        result = QMessageBox.question(self, "恢复会话", "发现上次未关闭的临时存档，是否恢复？")
        if result == QMessageBox.StandardButton.Yes:
            self.recover_session_only()
        else:
            probe.clear_temporary_session()

    def stop_content_workers(self, wait_ms: int = 10000) -> bool:
        content_threads = (
            self.map_art_thread,
            self.map_art_cleanup_thread,
            self.portal_thread,
            self.biome_load_thread,
            self.biome_draft_save_thread,
            self.biome_apply_thread,
            self.chunk_copy_thread,
            self.chunk_paste_thread,
            self.chunk_delete_thread,
        )
        for thread in content_threads:
            if self._thread_is_running(thread):
                thread.quit()
        for thread in content_threads:
            if self._thread_is_running(thread):
                thread.wait(wait_ms)
                if self._thread_is_running(thread):
                    return False
        return True

    def reset_session_content_state(self, world_label: str = "") -> None:
        self.map_cache_namespace = None
        self.pending_precision_reload = False
        self.current_package = None
        self.map_view.reset()
        self.map_view.set_chunk_pixels(16 // self.render_step)
        self.map_view.set_paste_preview(None)
        self.biome_result = None
        self.biome_draft_dirty = False
        self.biome_draft_revision = 0
        self.biome_draft_save_pending = None
        self.biome_view.reset()
        self._reset_biome_filter()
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
        if hasattr(self, "library_list"):
            self.library_list.clearSelection()
        self._reset_map_art_state()
        self._reset_player_state()
        self._reset_world_tool_state()
        self.reset_level_dat_widgets()
        self.coord_label.setText(f"{world_label} | 未加载区块地图" if world_label else "未加载区块地图")
        self._update_selection_metrics()

    def _reset_map_art_state(self) -> None:
        self.map_art_entries = []
        if hasattr(self, "map_art_search"):
            self.map_art_search.blockSignals(True)
            self.map_art_search.clear()
            self.map_art_search.blockSignals(False)
        if hasattr(self, "map_art_batch_mode"):
            self.map_art_batch_mode.blockSignals(True)
            self.map_art_batch_mode.setChecked(False)
            self.map_art_batch_mode.blockSignals(False)
        if hasattr(self, "map_art_list"):
            self.map_art_list.clear()
            self.map_art_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        if hasattr(self, "map_art_count_label"):
            self.map_art_count_label.setText("未读取")

    def _reset_player_state(self) -> None:
        self.player_entries = []
        if hasattr(self, "player_list"):
            self.player_list.clear()
        if hasattr(self, "player_count_label"):
            self.player_count_label.setText("未读取")

    def _reset_world_tool_state(self) -> None:
        self.world_tool_records = []
        self.scoreboard_data = None
        self.scoreboard_original_key = None
        self.portal_scan_result = None
        if hasattr(self, "health_report_text"):
            self.health_report_text.clear()
        if hasattr(self, "db_record_table"):
            self.db_record_table.setRowCount(0)
        if hasattr(self, "db_record_tree"):
            self.db_record_tree.clear()
        if hasattr(self, "db_record_hex"):
            self.db_record_hex.clear()
        if hasattr(self, "scoreboard_subject_table"):
            self.scoreboard_subject_table.setRowCount(0)
        if hasattr(self, "scoreboard_rule_table"):
            self.scoreboard_rule_table.setRowCount(0)
        if hasattr(self, "scoreboard_rule_score_table"):
            self.scoreboard_rule_score_table.setRowCount(0)
        for category in ("ticking_area", "scoreboard", "village"):
            attr = self._category_attr(category)
            table = getattr(self, f"{attr}_table", None)
            tree = getattr(self, f"{attr}_tree", None)
            hex_view = getattr(self, f"{attr}_hex", None)
            if isinstance(table, QTableWidget):
                table.setProperty("records", [])
                table.setRowCount(0)
            if isinstance(tree, QTreeWidget):
                tree.clear()
            if isinstance(hex_view, QTextEdit):
                hex_view.clear()
        if hasattr(self, "portal_table"):
            self.portal_table.setRowCount(0)
        if hasattr(self, "portal_count_label"):
            self.portal_count_label.setText("传送门：未扫描")
        if hasattr(self, "portal_cache_label"):
            self.portal_cache_label.setText("缓存记录：未扫描")

    def _reset_biome_filter(self) -> None:
        if not hasattr(self, "biome_filter_combo"):
            return
        self.biome_filter_combo.blockSignals(True)
        self.biome_filter_combo.clear()
        self.biome_filter_combo.addItem("全部显示", None)
        self.biome_filter_combo.blockSignals(False)

    def open_world(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择基岩版存档文件夹", self._dialog_directory("open_world_dir"))
        if not path:
            return
        self._remember_dialog_path("open_world_dir", path)
        world = Path(path)
        if not (world / "level.dat").exists() or not (world / "db").exists():
            QMessageBox.warning(self, "无法打开", "请选择包含 level.dat 和 db 文件夹的基岩版存档。")
            return
        self.open_session_only(world)

    def open_session_only(self, world: Path) -> None:
        progress_dialog: QProgressDialog | None = None
        try:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再打开存档。")
                return
            if not self.stop_content_workers():
                QMessageBox.warning(self, "后台任务未停止", "后台内容任务仍在停止中，请稍后再打开存档。")
                return
            if self.rendering:
                self.rendering = False
                self.progress.setVisible(False)
            safe_mode = self.settings.safe_operation_mode
            self.set_loading(True, "正在复制并打开存档" if safe_mode else "正在直接打开存档")
            progress_dialog = self._show_modal_progress(
                "打开存档",
                "正在复制存档到临时工作区..." if safe_mode else "正在直接打开原存档...",
            )
            session = WorldSession()
            if safe_mode:
                _, dimension = session.open_world_copy(world)
            else:
                _, dimension = session.open_world_direct(world)
            self.session = session
            self.dimension = dimension
            self.reset_session_content_state(world.name)
            if safe_mode:
                self.status.showMessage("存档已打开。当前为安全模式，修改会先写入临时副本。")
            else:
                self.status.showMessage("存档已打开。当前为直接操作模式，修改会直接写入原存档。")
            self.load_level_dat_info(reset_default=True)
            if progress_dialog is not None:
                progress_dialog.close()
            self.set_loading(False)
            self.update_actions()
        except Exception as exc:
            if progress_dialog is not None:
                progress_dialog.close()
            self.set_loading(False)
            QMessageBox.critical(self, "打开失败", str(exc))

    def recover_session_only(self) -> None:
        try:
            session = WorldSession()
            _, dimension = session.recover()
            self.session = session
            self.dimension = dimension
            self.reset_session_content_state("已恢复临时存档")
            self.status.showMessage("已恢复临时存档。进入区块操作或地图画页面后点击按钮读取内容。")
            self.load_level_dat_info(reset_default=True)
            self.update_actions()
        except Exception as exc:
            QMessageBox.critical(self, "恢复失败", str(exc))

    def load_chunk_map(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法加载", "请先打开一个存档。")
            return
        if self._thread_is_running(self.map_art_thread):
            self.map_art_thread.quit()
            self.map_art_thread.wait(10000)
        if self._thread_is_running(self.map_art_cleanup_thread):
            self.map_art_cleanup_thread.quit()
            self.map_art_cleanup_thread.wait(10000)
        try:
            self.session.close_for_raw_access()
        except Exception as exc:
            QMessageBox.critical(self, "准备失败", str(exc))
            return
        if self.session.info.safe_operation_mode:
            self.start_open_worker(recover=True)
        else:
            self.start_open_worker(world_path=self.session.info.original_path, recover=False)

    def start_open_worker(self, world_path: Path | None = None, recover: bool = False) -> None:
        self.map_view.reset()
        self.map_view.set_chunk_pixels(16 // self.render_step)
        self.current_package = None
        self.library_list.clearSelection()
        self.map_view.set_paste_preview(None)
        self.set_loading(True, "正在打开存档")
        worker_safe_mode = True
        if recover:
            worker_safe_mode = True
        elif self.session and self.session.info:
            worker_safe_mode = self.session.info.safe_operation_mode
        else:
            worker_safe_mode = self.settings.safe_operation_mode
        self.worker_thread = QThread(self)
        self.worker = OpenWorldWorker(
            world_path,
            recover,
            self.render_step,
            self.settings.cache_write_enabled,
            worker_safe_mode,
            self.settings.chunk_read_mode,
            self.settings.worker_count,
        )
        self.worker.moveToThread(self.worker_thread)
        self.worker_thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_load_progress)
        self.worker.worldReady.connect(self.on_world_ready)
        self.worker.tileReady.connect(self.on_tile_ready)
        self.worker.regionTileReady.connect(self.on_region_tile_ready)
        self.worker.finished.connect(self.on_world_loaded)
        self.worker.failed.connect(self.on_world_failed)
        self.worker.finished.connect(self.worker_thread.quit)
        self.worker.failed.connect(self.worker_thread.quit)
        self.worker_thread.finished.connect(lambda: setattr(self, "worker_thread", None))
        self.worker_thread.finished.connect(self.worker_thread.deleteLater)
        self.worker_thread.start()

    def on_load_progress(self, percent: int, message: str) -> None:
        self.progress.setValue(percent)
        self.status.showMessage(message)

    def on_tile_ready(self, cx: int, cz: int, image) -> None:
        started = perf_counter()
        self.map_view.add_tile(cx, cz, image)
        diagnostics.record_stage("I. UI 绘制", perf_counter() - started)

    def on_region_tile_ready(self, origin_cx: int, origin_cz: int, tile_chunks: int, image) -> None:
        started = perf_counter()
        self.map_view.add_region_tile(origin_cx, origin_cz, tile_chunks, image)
        diagnostics.record_stage("I. UI 绘制", perf_counter() - started)

    def on_world_ready(self, session: WorldSession, dimension: str, coords: object, bounds: tuple) -> None:
        self.session = session
        self.dimension = dimension
        self.map_cache_namespace = getattr(self.worker, "cache_namespace", None)
        self.map_view.set_scene_bounds(bounds)
        self.map_view.show_grass_placeholder(bounds)
        self.map_view.fit_to_map_bounds()
        self.set_loading(False)
        self.rendering = True
        self.progress.setVisible(True)
        self.coord_label.setText(f"{dimension} | {len(coords)} 个区块")
        self.map_title.setText("地图预览")
        self.update_actions()

    def on_world_loaded(self, session: WorldSession, dimension: str, coords: object, bounds: tuple, cancelled: bool = False) -> None:
        self.session = session
        self.dimension = dimension
        if cancelled:
            self.rendering = False
            self.map_view.hide_grass_placeholder()
            if self.pending_precision_reload:
                self.pending_precision_reload = False
                self.reload_current_world_preview()
            self.update_actions()
            return
        self.rendering = False
        self.progress.setVisible(False)
        self.map_view.hide_grass_placeholder()
        self.status.showMessage("地图加载完成")
        self.coord_label.setText(f"{dimension} | {len(coords)} 个区块")
        diagnostics.log_summary()
        self.refresh_console_output()
        self.update_actions()

    def stop_worker(self) -> bool:
        if self.worker is not None:
            self.worker.cancel()
        if self._thread_is_running(self.worker_thread):
            self.worker_thread.quit()
            self.worker_thread.wait(10000)
            if self._thread_is_running(self.worker_thread):
                self.status.showMessage("后台地图任务仍在停止中，请稍后再试。")
                return False
        return True

    def prepare_editing_operation(self):
        if not self.session:
            return None
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再执行编辑操作。")
                return None
            self.rendering = False
            self.progress.setVisible(False)
            self.status.showMessage("已停止后台预览，正在准备编辑")
            self.update_actions()
        return self.session.ensure_level_open()

    def reload_current_world_preview(self) -> None:
        if not self.session or not self.session.info:
            return
        if not self.stop_worker():
            self.pending_precision_reload = True
            self.status.showMessage("后台地图任务仍在停止中，稍后会重新加载")
            return
        self.session.close()
        self.status.showMessage("正在按新的预览精度重新加载地图")
        if self.session.info.safe_operation_mode:
            self.start_open_worker(recover=True)
        else:
            self.start_open_worker(world_path=self.session.info.original_path, recover=False)

    def on_world_failed(self, message: str) -> None:
        self.rendering = False
        self.set_loading(False)
        QMessageBox.critical(self, "打开失败", message)

    def on_hover(self, cx: int, cz: int, bx: int, bz: int) -> None:
        self.coord_label.setText(f"区块 {cx}, {cz} | 方块约 {bx}, {bz}")

    def on_selection_changed(self, count: int) -> None:
        self.status.showMessage(f"已选择 {count} 个区块" if count else "")
        self.update_actions()

    def on_paste_position_changed(self, cx: int, cz: int) -> None:
        self.status.showMessage(f"粘贴位置：区块 {cx}, {cz}")
        self.update_actions()

    def scan_portal_mappings(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法扫描", "请先打开一个存档。")
            return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再扫描。")
                return
            self.rendering = False
        try:
            self.session.close_for_raw_access()
        except Exception as exc:
            QMessageBox.critical(self, "准备失败", str(exc))
            return
        self.portal_table.setRowCount(0)
        self.portal_count_label.setText("传送门：扫描中")
        self.portal_cache_label.setText("缓存记录：扫描中")
        self.portal_scan_dialog = self._show_modal_progress("扫描传送门映射", "正在扫描传送门映射...")
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.status.showMessage("正在扫描传送门")
        self.portal_thread = QThread(self)
        self.portal_worker = PortalScanWorker(self.session.info.world_path)
        self.portal_worker.moveToThread(self.portal_thread)
        self.portal_thread.started.connect(self.portal_worker.run)
        self.portal_worker.progress.connect(self.on_portal_scan_progress)
        self.portal_worker.finished.connect(self.on_portal_scan_finished)
        self.portal_worker.failed.connect(self.on_portal_scan_failed)
        self.portal_worker.finished.connect(self.portal_thread.quit)
        self.portal_worker.failed.connect(self.portal_thread.quit)
        self.portal_thread.finished.connect(lambda: setattr(self, "portal_thread", None))
        self.portal_thread.finished.connect(self.portal_thread.deleteLater)
        self.portal_thread.start()
        self.update_actions()

    def on_portal_scan_progress(self, percent: int, message: str) -> None:
        self.progress.setVisible(True)
        self.progress.setValue(percent)
        self.status.showMessage(message)
        if self.portal_scan_dialog is not None:
            self.portal_scan_dialog.setLabelText(message)
            if percent >= 0:
                self.portal_scan_dialog.setRange(0, 100)
                self.portal_scan_dialog.setValue(percent)

    def on_portal_scan_finished(self, result: object) -> None:
        self.portal_scan_result = result
        self.progress.setVisible(False)
        if self.portal_scan_dialog is not None:
            self.portal_scan_dialog.close()
            self.portal_scan_dialog.deleteLater()
            self.portal_scan_dialog = None
        self.populate_portal_table()
        portal_count = len(self.portal_scan_result.portals)
        cache_count = len(self.portal_scan_result.cache_keys)
        self.portal_count_label.setText(f"传送门：{portal_count} 个")
        self.portal_cache_label.setText(f"缓存记录：{cache_count} 条")
        self.status.showMessage(f"传送门分析完成：{portal_count} 个门，{cache_count} 条缓存记录")
        self.update_actions()

    def on_portal_scan_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        if self.portal_scan_dialog is not None:
            self.portal_scan_dialog.close()
            self.portal_scan_dialog.deleteLater()
            self.portal_scan_dialog = None
        self.portal_count_label.setText("传送门：扫描失败")
        self.portal_cache_label.setText("缓存记录：未知")
        QMessageBox.critical(self, "传送门扫描失败", message)
        self.update_actions()

    def populate_portal_table(self) -> None:
        self.portal_table.setRowCount(0)
        if not self.portal_scan_result:
            return
        self.portal_table.setRowCount(len(self.portal_scan_result.mappings))
        for row, mapping in enumerate(self.portal_scan_result.mappings):
            source = mapping.source
            candidate = mapping.candidate
            values = [
                self._dimension_label(source.dimension),
                source.label,
                str(source.block_count),
                f"({mapping.expected_x:.1f}, {mapping.expected_y:.1f}, {mapping.expected_z:.1f})",
                candidate.label if candidate else "无",
                f"{mapping.distance:.1f}" if mapping.distance is not None else "-",
                mapping.status,
                self._dimension_label(mapping.target_dimension),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if "可能" in mapping.status or "较远" in mapping.status:
                    item.setToolTip("建议检查目标维度附近是否有多座门，或清空缓存后让游戏重算。")
                self.portal_table.setItem(row, column, item)
        self.portal_table.resizeColumnsToContents()

    def clear_portal_cache_records(self) -> None:
        if not self.session or not self.session.info:
            QMessageBox.warning(self, "无法清空", "请先打开一个存档。")
            return
        result = QMessageBox.question(
            self,
            "清空传送门缓存",
            "确定清空传送门缓存吗？这不会删除传送门方块，但游戏下次进入传送门时会重新计算映射。",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        try:
            self.session.close_for_raw_access()
            count = clear_portal_cache(self.session.info.world_path)
            self.portal_cache_label.setText(f"缓存记录：已清空 {count} 条")
            if self.portal_scan_result:
                self.portal_scan_result = PortalScanResult(
                    self.portal_scan_result.portals,
                    self.portal_scan_result.mappings,
                    [],
                )
            self.status.showMessage(f"已清空 {count} 条传送门缓存记录，保存后写回原存档")
        except Exception as exc:
            QMessageBox.critical(self, "清空失败", str(exc))
        self.update_actions()

    def _dimension_label(self, dimension: str) -> str:
        return {
            "minecraft:overworld": "主世界",
            "minecraft:the_nether": "下界",
            "minecraft:the_end": "末地",
        }.get(dimension, dimension)






    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.update_library_icon_size()
        self.update_map_art_icon_size()

    def eventFilter(self, watched, event) -> bool:
        if getattr(watched, "property", None) is not None and watched.property("softDisabled") == "true":
            if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                self._show_disabled_reason(str(watched.property("disabledReason") or "当前状态下暂时不能使用这个功能。"))
                return True
            if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                self._show_disabled_reason(str(watched.property("disabledReason") or "当前状态下暂时不能使用这个功能。"))
                return True
        if hasattr(self, "library_list") and watched is self.library_list.viewport() and event.type() == QEvent.Type.Resize:
            self.update_library_icon_size()
            self.refresh_library()
        if hasattr(self, "map_art_list") and watched is self.map_art_list.viewport() and event.type() == QEvent.Type.Resize:
            self.update_map_art_icon_size()
            self.populate_map_art_list()
        return super().eventFilter(watched, event)












    def _confirm_save_with_db_size_warning(self, action_label: str) -> bool:
        if not self.session or not self.session.info:
            return True
        info = self.session.info
        if not info.safe_operation_mode:
            return True
        original_db = info.original_path / "db"
        working_db = info.world_path / "db"
        if not original_db.exists() or not working_db.exists():
            return True
        try:
            original_bytes = directory_size_bytes(original_db)
            working_bytes = directory_size_bytes(working_db)
        except Exception:
            return True
        if original_bytes <= 0:
            return True
        increase_bytes = working_bytes - original_bytes
        ratio = working_bytes / original_bytes
        if increase_bytes <= 200 * 1024 * 1024 and ratio <= 1.5:
            return True

        def fmt_size(value: int) -> str:
            return f"{value / 1024 / 1024:.2f} MB"

        message = (
            "当前临时存档的 LevelDB 体积明显大于打开时的原存档。\n\n"
            f"原存档 db：{fmt_size(original_bytes)}\n"
            f"临时存档 db：{fmt_size(working_bytes)}\n"
            f"增加体积：{fmt_size(max(0, increase_bytes))}\n"
            f"体积比例：{ratio:.2f}x\n\n"
            "这通常表示本次编辑写入了大量数据，或者 LevelDB 产生了删除标记/历史文件。"
            "如果你只是少量删除或移动区块，这个增长可能不正常。\n\n"
            f"你仍然可以继续{action_label}，但建议先确认：\n"
            "1. Minecraft 已经完全关闭；\n"
            "2. 你知道本次操作可能让存档体积变大；\n"
            "3. 如有重要世界，最好先保留一份外部备份。\n\n"
            f"是否继续{action_label}？"
        )
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("存档体积异常")
        box.setText(message)
        continue_button = box.addButton(f"继续{action_label}", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.exec()
        return box.clickedButton() is continue_button

    def save_world(self) -> None:
        if not self.session:
            return
        if self.session.info and not self.session.info.safe_operation_mode:
            QMessageBox.information(self, "直接操作模式", "当前关闭了安全操作模式，修改已经直接写入原存档，无需再保存回原存档。")
            return
        if not self._confirm_save_with_db_size_warning("保存回原存档"):
            return
        progress_dialog: QProgressDialog | None = None
        try:
            if self.rendering:
                if not self.stop_worker():
                    QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再保存。")
                    return
                self.rendering = False
                self.progress.setVisible(False)
            self.set_loading(True, "正在保存")
            progress_dialog = self._show_modal_progress("保存存档", "正在保存回原存档...")
            self.session.save_to_original()
            if progress_dialog is not None:
                progress_dialog.close()
            self.set_loading(False)
            QMessageBox.information(self, "保存完成", "已保存回原存档。")
        except Exception as exc:
            if progress_dialog is not None:
                progress_dialog.close()
            self.set_loading(False)
            result = QMessageBox.question(self, "保存失败", f"覆盖原路径失败：{exc}\n是否另存为？")
            if result == QMessageBox.StandardButton.Yes:
                self.save_world_as()

    def save_world_as(self) -> None:
        if not self.session or not self.session.info:
            return
        if self.rendering:
            if not self.stop_worker():
                QMessageBox.warning(self, "后台任务未停止", "后台地图任务仍在停止中，请稍后再另存为。")
                return
            self.rendering = False
            self.progress.setVisible(False)
        destination = QFileDialog.getExistingDirectory(self, "选择另存为目录", self._dialog_directory("save_as_dir"))
        if not destination:
            return
        self._remember_dialog_path("save_as_dir", destination)
        if not self._confirm_save_with_db_size_warning("另存为"):
            return
        save_as_dialog: QProgressDialog | None = None
        try:
            self.set_loading(True, "正在另存为")
            save_as_dialog = self._show_modal_progress("另存为", "正在复制到选定目录...")
            self.session.save_as(Path(destination))
            if save_as_dialog is not None:
                save_as_dialog.close()
            self.set_loading(False)
            QMessageBox.information(self, "保存完成", "已另存为选定目录。")
            self.update_actions()
        except Exception as save_exc:
            if save_as_dialog is not None:
                save_as_dialog.close()
            self.set_loading(False)
            QMessageBox.critical(self, "另存为失败", str(save_exc))

    def closeEvent(self, event) -> None:
        self.stop_worker()
        if self._thread_is_running(self.map_art_thread):
            self.map_art_thread.quit()
            self.map_art_thread.wait(10000)
        if self._thread_is_running(self.map_art_cleanup_thread):
            self.map_art_cleanup_thread.quit()
            self.map_art_cleanup_thread.wait(10000)
        if self._thread_is_running(self.cache_size_thread):
            self.cache_size_thread.quit()
            self.cache_size_thread.wait(10000)
        if self._thread_is_running(self.cache_clear_thread):
            self.cache_clear_thread.quit()
            self.cache_clear_thread.wait(10000)
        if self._thread_is_running(self.chunk_copy_thread):
            self.chunk_copy_thread.quit()
            self.chunk_copy_thread.wait(10000)
        if self._thread_is_running(self.chunk_paste_thread):
            self.chunk_paste_thread.quit()
            self.chunk_paste_thread.wait(10000)
        if self._thread_is_running(self.chunk_delete_thread):
            self.chunk_delete_thread.quit()
            self.chunk_delete_thread.wait(10000)
        if self._thread_is_running(self.biome_draft_save_thread):
            self.biome_draft_save_thread.quit()
            self.biome_draft_save_thread.wait(10000)
        if self._thread_is_running(self.biome_load_thread):
            self.biome_load_thread.quit()
            self.biome_load_thread.wait(10000)
        if self._thread_is_running(self.biome_apply_thread):
            self.biome_apply_thread.quit()
            self.biome_apply_thread.wait(10000)
        if self.cache_clear_dialog is not None:
            self.cache_clear_dialog.close()
            self.cache_clear_dialog = None
        self.close_chunk_operation_dialog()
        if self.settings.auto_cache_cleanup:
            try:
                if directory_size_bytes(MAP_CACHE) > self.settings.cache_limit_mb * 1024 * 1024:
                    enforce_cache_limit(self.settings.cache_limit_mb)
            except Exception:
                pass
        if self.settings.auto_log_cleanup:
            try:
                diagnostics.cleanup_logs(self.settings.log_limit_mb, self.settings.log_keep_count)
            except Exception:
                pass
        cleanup_session = self.session or (self.worker.session if self.worker is not None else None)
        if cleanup_session is None:
            cleanup_session = WorldSession()
        if cleanup_session:
            cleanup_session.clear_temporary_session(include_caches=False)
        super().closeEvent(event)

