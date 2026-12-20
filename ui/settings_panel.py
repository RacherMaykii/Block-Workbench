from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from core.constants import APP_VERSION, BIOME_CACHE, CHUNK_LIBRARY, ITEM_ICONS_ROOT, LOG_DIR, MAP_CACHE_ROOT
from core.resource_path import get_resource_path
from core.settings import recommended_worker_count, worker_count_options
from ui.markdown_view import MarkdownView
from ui.mcp_panel import MCPPanel
from ui.resource_pack_panel import ResourcePackPanel


class SettingsPanel:
    def __init__(self, host: Any) -> None:
        self.host = host

    def build_page(self) -> QWidget:
        page = self.host._panel_page("设置")
        layout = page.layout()
        self.host.settings_help_button = self.host._action_button("帮助", lambda: self.host.switch_settings_page(0))
        self.host.settings_archive_read_button = self.host._action_button("存档读取", lambda: self.host.switch_settings_page(1))
        self.host.settings_cache_button = self.host._action_button("缓存管理", lambda: self.host.switch_settings_page(2))
        self.host.settings_chunk_read_button = self.host._action_button("区块读取", lambda: self.host.switch_settings_page(3))
        self.host.settings_advanced_button = self.host._action_button("高级功能", lambda: self.host.switch_settings_page(4))
        self.host.settings_console_button = self.host._action_button("控制台输出", lambda: self.host.switch_settings_page(5))
        for button in (
            self.host.settings_help_button,
            self.host.settings_archive_read_button,
            self.host.settings_cache_button,
            self.host.settings_chunk_read_button,
            self.host.settings_advanced_button,
            self.host.settings_console_button,
        ):
            button.setCheckable(True)
        self.host.settings_help_button.setChecked(True)
        self.host.settings_sub_buttons = [
            self.host.settings_help_button,
            self.host.settings_archive_read_button,
            self.host.settings_cache_button,
            self.host.settings_chunk_read_button,
            self.host.settings_advanced_button,
            self.host.settings_console_button,
        ]
        layout.addWidget(self.host.settings_help_button)
        layout.addWidget(self.host.settings_archive_read_button)
        layout.addWidget(self.host.settings_cache_button)
        layout.addWidget(self.host.settings_chunk_read_button)
        layout.addWidget(self.host.settings_advanced_button)
        layout.addWidget(self.host.settings_console_button)
        self.host.settings_resources_button = self.host._action_button("资源包", lambda: self.host.switch_settings_page(6))
        self.host.settings_resources_button.setCheckable(True)
        self.host.settings_sub_buttons.append(self.host.settings_resources_button)
        layout.addWidget(self.host.settings_resources_button)
        self.host.settings_mcp_button = self.host._action_button("外部控制 (MCP)", lambda: self.host.switch_settings_page(7))
        self.host.settings_mcp_button.setCheckable(True)
        self.host.settings_sub_buttons.append(self.host.settings_mcp_button)
        layout.addWidget(self.host.settings_mcp_button)
        layout.addSpacing(12)
        layout.addWidget(self.host._section_note("设置页面会按功能分组；缓存大小只在打开缓存管理时计算。"))
        layout.addStretch(1)
        return page

    def build_center_page(self) -> QWidget:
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
        title = QLabel("设置")
        title.setObjectName("panelTitle")
        hint = QLabel("按功能管理程序选项")
        hint.setObjectName("mutedText")
        title_block.addWidget(title)
        title_block.addWidget(hint)

        header_layout.addLayout(title_block)
        header_layout.addStretch(1)
        layout.addWidget(header)

        self.host.settings_center_stack = QStackedWidget()
        self.host.settings_center_stack.setObjectName("settingsCenterStack")
        self.host.settings_center_stack.addWidget(self.build_help_center_page())
        self.host.settings_center_stack.addWidget(self.build_archive_read_center_page())
        self.host.settings_center_stack.addWidget(self.build_cache_center_page())
        self.host.settings_center_stack.addWidget(self.build_chunk_read_center_page())
        self.host.settings_center_stack.addWidget(self.build_advanced_center_page())
        self.host.settings_center_stack.addWidget(self.build_console_center_page())
        self.host.resource_pack_panel = ResourcePackPanel(self.host)
        self.host.settings_center_stack.addWidget(self.host.resource_pack_panel)
        self.host.mcp_panel = MCPPanel(self.host)
        self.host.settings_center_stack.addWidget(self.host._scrollable_panel(self.host.mcp_panel, "settingsScrollArea"))
        layout.addWidget(self.host.settings_center_stack, 1)
        return page

    def build_help_center_page(self) -> QWidget:
        body = QFrame()
        body.setObjectName("settingsBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 18)
        body_layout.setSpacing(12)

        header_group = self.host._group("关于 Block Workbench / 方块工坊")
        header_layout = QVBoxLayout(header_group)
        header_layout.setContentsMargins(12, 12, 12, 12)
        header_layout.setSpacing(8)
        title = QLabel("Block Workbench / 方块工坊")
        title.setObjectName("panelTitle")
        header_layout.addWidget(title)
        header_layout.addWidget(self.host._section_note(f"版本：{APP_VERSION}"))
        actions = QHBoxLayout()
        logs_button = self.host._action_button("打开日志目录", self.host.open_logs_directory)
        export_diag_button = self.host._action_button("导出诊断包", self.host.export_diagnostic_package)
        update_button = self.host._action_button("检查更新", self.host.check_for_updates)
        actions.addWidget(logs_button)
        actions.addWidget(export_diag_button)
        actions.addWidget(update_button)
        actions.addStretch(1)
        header_layout.addLayout(actions)
        body_layout.addWidget(header_group)

        help_view = MarkdownView()
        help_view.load_markdown_file(
            get_resource_path(Path("docs") / "HELP.md"),
            "HELP.md not found. Please check the installation package.",
        )
        body_layout.addWidget(help_view, 1)
        return body

    def build_archive_read_center_page(self) -> QWidget:
        scroll_area = QScrollArea()
        scroll_area.setObjectName("settingsScrollArea")
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)

        body = QFrame()
        body.setObjectName("settingsBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 18)
        body_layout.setSpacing(12)

        read_group = self.host._group("存档读取")
        read_layout = QVBoxLayout(read_group)
        read_layout.setContentsMargins(12, 12, 12, 12)
        read_layout.setSpacing(8)
        title = QLabel("存档读取")
        title.setObjectName("panelTitle")
        read_layout.addWidget(title)
        self.host.settings_safe_operation_checkbox = QCheckBox("安全操作模式：先复制到临时存档")
        self.host.settings_safe_operation_checkbox.setChecked(self.host.settings.safe_operation_mode)
        self.host.settings_safe_operation_checkbox.toggled.connect(self.host.on_safe_operation_mode_toggled)
        read_layout.addWidget(self.host.settings_safe_operation_checkbox)
        read_layout.addWidget(self.host._section_note("开启：打开存档时复制到程序临时工作区，编辑不会立刻影响原存档。"))
        read_layout.addWidget(self.host._section_note("关闭：直接读取并写入原存档，复制、粘贴、删除、地图画和玩家操作会立即生效。"))
        read_layout.addWidget(self.host._section_note("该选项只对下一次打开存档生效；存档已打开时不能切换。"))
        body_layout.addWidget(read_group)

        body_layout.addStretch(1)
        scroll_area.setWidget(body)
        return scroll_area

    def build_advanced_center_page(self) -> QWidget:
        scroll_area = QScrollArea()
        scroll_area.setObjectName("settingsScrollArea")
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QFrame()
        body.setObjectName("settingsBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 18)
        body_layout.setSpacing(12)

        warning_group = self.host._group("高级功能")
        warning_layout = QVBoxLayout(warning_group)
        warning_layout.setContentsMargins(12, 12, 12, 12)
        warning_layout.setSpacing(8)
        warning_title = QLabel("仅限开发人员调试")
        warning_title.setObjectName("panelTitle")
        warning_layout.addWidget(warning_title)
        warning_layout.addWidget(
            self.host._section_note("这里的选项会影响底层数据库读取后端。如果你不知道这些功能是什么，请不要修改。")
        )
        developer = QCheckBox("在插件中心显示开发者工具")
        developer.setChecked(self.host.settings.developer_tools)

        def toggle_developer(enabled):
            self.host.settings.developer_tools = enabled
            center = self.host.more_functions_page.center
            center.side_buttons[2].setVisible(enabled)
            if not enabled and center.stack.currentIndex() == 2:
                center.show_section(0)
            self.host.persist_workspace()

        developer.toggled.connect(toggle_developer)
        warning_layout.addWidget(developer)
        body_layout.addWidget(warning_group)

        backend_group = self.host._group("LevelDB 读取后端")
        backend_layout = QVBoxLayout(backend_group)
        backend_layout.setContentsMargins(12, 12, 12, 12)
        backend_layout.setSpacing(10)

        self.host.backend_builtin_radio = QRadioButton("内置 native 后端（默认，不使用外部模块）")
        self.host.backend_external_radio = QRadioButton("外部 LevelDB / plyvel 后端")
        self.host.backend_builtin_radio.setChecked(self.host.settings.leveldb_backend_mode != "external")
        self.host.backend_external_radio.setChecked(self.host.settings.leveldb_backend_mode == "external")
        self.host.backend_builtin_radio.toggled.connect(self.host.on_leveldb_backend_settings_changed)
        self.host.backend_external_radio.toggled.connect(self.host.on_leveldb_backend_settings_changed)
        backend_layout.addWidget(self.host.backend_builtin_radio)
        backend_layout.addWidget(self.host.backend_external_radio)

        type_row = QHBoxLayout()
        type_row.addWidget(QLabel("外部后端类型"))
        self.host.external_backend_type_combo = QComboBox()
        self.host.external_backend_type_combo.addItem("自动检测", "auto")
        self.host.external_backend_type_combo.addItem("leveldb 模块", "leveldb")
        self.host.external_backend_type_combo.addItem("plyvel 模块", "plyvel")
        for index in range(self.host.external_backend_type_combo.count()):
            if self.host.external_backend_type_combo.itemData(index) == self.host.settings.external_leveldb_backend_type:
                self.host.external_backend_type_combo.setCurrentIndex(index)
                break
        self.host.external_backend_type_combo.currentIndexChanged.connect(self.host.on_leveldb_backend_settings_changed)
        type_row.addWidget(self.host.external_backend_type_combo, 1)
        backend_layout.addLayout(type_row)

        path_row = QHBoxLayout()
        path_row.addWidget(QLabel("外部后端路径"))
        self.host.external_backend_path_edit = QLineEdit(self.host.settings.external_leveldb_backend_path)
        self.host.external_backend_path_edit.setPlaceholderText("可选择 venv 根目录、site-packages 或后端模块目录")
        self.host.external_backend_path_edit.textChanged.connect(self.host.on_leveldb_backend_settings_changed)
        path_row.addWidget(self.host.external_backend_path_edit, 1)
        choose_path_button = self.host._action_button("选择文件夹", self.host.choose_external_leveldb_backend_path)
        path_row.addWidget(choose_path_button)
        backend_layout.addLayout(path_row)

        python_row = QHBoxLayout()
        python_row.addWidget(QLabel("外部 Python"))
        self.host.external_backend_python_edit = QLineEdit(self.host.settings.external_leveldb_python_path)
        self.host.external_backend_python_edit.setPlaceholderText("预留：外部 Python 解释器路径")
        self.host.external_backend_python_edit.textChanged.connect(self.host.on_leveldb_backend_settings_changed)
        python_row.addWidget(self.host.external_backend_python_edit, 1)
        choose_python_button = self.host._action_button("选择 Python", self.host.choose_external_leveldb_python_path)
        python_row.addWidget(choose_python_button)
        backend_layout.addLayout(python_row)

        self.host.backend_detect_result_label = QLabel("尚未检测")
        self.host.backend_detect_result_label.setObjectName("mutedText")
        self.host.backend_detect_result_label.setWordWrap(True)
        backend_layout.addWidget(self.host.backend_detect_result_label)

        button_row = QHBoxLayout()
        detect_button = self.host._action_button("检测可用性", self.host.detect_leveldb_backend)
        button_row.addWidget(detect_button)
        button_row.addStretch(1)
        backend_layout.addLayout(button_row)

        backend_layout.addWidget(
            self.host._section_note(
                "高级用户可以选择自行安装并测试通过的 LevelDB / plyvel 环境。"
                "外部后端可能提高兼容性或稳定性，但其行为、安全性和许可证由对应第三方项目负责。"
                "建议编辑前备份存档，并避免在 Minecraft 正在运行时打开同一世界。"
            )
        )
        body_layout.addWidget(backend_group)
        body_layout.addStretch(1)
        scroll_area.setWidget(body)
        self.host.update_leveldb_backend_controls()
        return scroll_area

    def build_console_center_page(self) -> QWidget:
        body = QFrame()
        body.setObjectName("settingsBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 18)
        body_layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("控制台输出")
        title.setObjectName("panelTitle")
        copy_button = self.host._action_button("复制输出", self.host.copy_console_output)
        export_diag_button = self.host._action_button("导出诊断包", self.host.export_diagnostic_package)
        clear_button = self.host._action_button("清空输出", self.host.clear_console_output)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(copy_button)
        header.addWidget(export_diag_button)
        header.addWidget(clear_button)
        body_layout.addLayout(header)

        self.host.console_output = QTextEdit()
        self.host.console_output.setObjectName("consoleOutput")
        self.host.console_output.setReadOnly(True)
        self.host.console_output.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        body_layout.addWidget(self.host.console_output, 1)
        body_layout.addWidget(self.host._section_note("这里会实时显示区块地图加载耗时统计和关键设置参数。"))
        return body

    def build_chunk_read_center_page(self) -> QWidget:
        scroll_area = QScrollArea()
        scroll_area.setObjectName("settingsScrollArea")
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QFrame()
        body.setObjectName("settingsBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 18)
        body_layout.setSpacing(12)

        read_group = self.host._group("区块读取")
        read_layout = QVBoxLayout(read_group)
        read_layout.setContentsMargins(12, 12, 12, 12)
        read_layout.setSpacing(10)
        read_title = QLabel("读取速度")
        read_title.setObjectName("panelTitle")
        read_layout.addWidget(read_title)

        self.host.chunk_read_mode_combo = QComboBox()
        self.host.chunk_read_mode_combo.addItem("快速", "fast")
        self.host.chunk_read_mode_combo.addItem("平衡（默认）", "balanced")
        self.host.chunk_read_mode_combo.addItem("严格", "strict")
        for index in range(self.host.chunk_read_mode_combo.count()):
            if self.host.chunk_read_mode_combo.itemData(index) == self.host.settings.chunk_read_mode:
                self.host.chunk_read_mode_combo.setCurrentIndex(index)
                break
        self.host.chunk_read_mode_combo.currentIndexChanged.connect(self.host.on_chunk_read_mode_changed)
        read_layout.addWidget(self.host.chunk_read_mode_combo)
        read_layout.addWidget(self.host._section_note("快速：只验证数据库文件数量、总大小和最新时间，最快但最宽松。"))
        read_layout.addWidget(self.host._section_note("平衡：验证每个 ldb/sst 文件的大小和修改时间，默认推荐。"))
        read_layout.addWidget(self.host._section_note("严格：读取 ldb/sst 内容做摘要，最稳但首次验证更慢。"))

        worker_title = QLabel("多线程数量")
        worker_title.setObjectName("panelTitle")
        read_layout.addWidget(worker_title)
        self.host.worker_count_combo = QComboBox()
        recommended = recommended_worker_count()
        for value in worker_count_options():
            if value == 0:
                self.host.worker_count_combo.addItem(f"自动推荐（{recommended} 线程）", 0)
            elif value == recommended:
                self.host.worker_count_combo.addItem(f"{value} 线程（推荐）", value)
            else:
                self.host.worker_count_combo.addItem(f"{value} 线程", value)
        for index in range(self.host.worker_count_combo.count()):
            if int(self.host.worker_count_combo.itemData(index)) == self.host.settings.worker_count:
                self.host.worker_count_combo.setCurrentIndex(index)
                break
        self.host.worker_count_combo.currentIndexChanged.connect(self.host.on_worker_count_changed)
        read_layout.addWidget(self.host.worker_count_combo)
        read_layout.addWidget(
            self.host._section_note("线程数越高，首次重建地图时可能越快，但 CPU 占用、内存占用和缓存写入争用也会增加。推荐先使用自动。")
        )
        body_layout.addWidget(read_group)
        body_layout.addStretch(1)
        scroll_area.setWidget(body)
        return scroll_area

    def build_cache_center_page(self) -> QWidget:
        scroll_area = QScrollArea()
        scroll_area.setObjectName("settingsScrollArea")
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QFrame()
        body.setObjectName("settingsBody")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 18)
        body_layout.setSpacing(12)

        cache_group = self.host._group("地图缓存")
        cache_layout = QVBoxLayout(cache_group)
        cache_layout.setContentsMargins(12, 12, 12, 12)
        cache_layout.setSpacing(10)
        cache_title = QLabel("地图预览缓存")
        cache_title.setObjectName("panelTitle")
        cache_layout.addWidget(cache_title)
        self.host.cache_size_label = QLabel("未计算")
        self.host.cache_size_label.setObjectName("metricValue")
        cache_layout.addWidget(self.host.cache_size_label)
        self.host.cache_path_label = QLabel(str(MAP_CACHE_ROOT))
        self.host.cache_path_label.setObjectName("mutedText")
        self.host.cache_path_label.setWordWrap(True)
        cache_layout.addWidget(self.host.cache_path_label)
        cache_layout.addWidget(self.host._section_note("缓存按区块内容 MD5 和预览精度保存；内容变化后不会命中旧缓存。"))
        self.host.auto_cache_cleanup_checkbox = QCheckBox("关闭程序时自动清理缓存（推荐）")
        self.host.auto_cache_cleanup_checkbox.setChecked(self.host.settings.auto_cache_cleanup)
        self.host.auto_cache_cleanup_checkbox.toggled.connect(self.host.on_cache_settings_changed)
        cache_layout.addWidget(self.host.auto_cache_cleanup_checkbox)

        cache_limit_row = QHBoxLayout()
        cache_limit_label = QLabel("缓存上限")
        self.host.cache_limit_spin = QSpinBox()
        self.host.cache_limit_spin.setRange(16, 102400)
        self.host.cache_limit_spin.setSingleStep(64)
        self.host.cache_limit_spin.setSuffix(" MB")
        self.host.cache_limit_spin.setValue(self.host.settings.cache_limit_mb)
        self.host.cache_limit_spin.valueChanged.connect(self.host.on_cache_settings_changed)
        cache_limit_row.addWidget(cache_limit_label)
        cache_limit_row.addWidget(self.host.cache_limit_spin, 1)
        cache_layout.addLayout(cache_limit_row)
        cache_layout.addWidget(self.host._section_note("关闭程序时如果超过上限，会优先删除使用次数少的缓存；次数相同则删除更久没有使用的缓存。"))
        cache_button_row = QHBoxLayout()
        self.host.refresh_cache_button = self.host._action_button("刷新缓存大小", self.host.refresh_cache_info)
        self.host.clear_cache_button = self.host._action_button("清除地图缓存", self.host.clear_map_preview_cache)
        self.host.clear_cache_button.setObjectName("dangerButton")
        cache_button_row.addWidget(self.host.refresh_cache_button)
        cache_button_row.addWidget(self.host.clear_cache_button)
        cache_button_row.addStretch(1)
        cache_layout.addLayout(cache_button_row)
        body_layout.addWidget(cache_group)

        biome_cache_group = self.host._group("生物群系缓存")
        biome_cache_layout = QVBoxLayout(biome_cache_group)
        biome_cache_layout.setContentsMargins(12, 12, 12, 12)
        biome_cache_layout.setSpacing(10)
        biome_cache_title = QLabel("生物群系预览与草稿缓存")
        biome_cache_title.setObjectName("panelTitle")
        biome_cache_layout.addWidget(biome_cache_title)
        self.host.biome_cache_size_label = QLabel("未计算")
        self.host.biome_cache_size_label.setObjectName("metricValue")
        biome_cache_layout.addWidget(self.host.biome_cache_size_label)
        self.host.biome_cache_path_label = QLabel(str(BIOME_CACHE))
        self.host.biome_cache_path_label.setObjectName("mutedText")
        self.host.biome_cache_path_label.setWordWrap(True)
        biome_cache_layout.addWidget(self.host.biome_cache_path_label)
        biome_cache_layout.addWidget(self.host._section_note("这里保存生物群系预览缓存和未应用草稿；异常关闭后会从这里恢复草稿。"))
        self.host.clear_biome_cache_button = self.host._action_button("清除生物群系缓存", self.host.clear_biome_preview_cache)
        self.host.clear_biome_cache_button.setObjectName("dangerButton")
        biome_cache_layout.addWidget(self.host.clear_biome_cache_button)
        body_layout.addWidget(biome_cache_group)

        item_icons_group = self.host._group("物品图标缓存")
        item_icons_layout = QVBoxLayout(item_icons_group)
        item_icons_layout.setContentsMargins(12, 12, 12, 12)
        item_icons_layout.setSpacing(10)
        item_icons_title = QLabel("物品图标缓存")
        item_icons_title.setObjectName("panelTitle")
        item_icons_layout.addWidget(item_icons_title)
        self.host.item_icons_cache_size_label = QLabel("未计算")
        self.host.item_icons_cache_size_label.setObjectName("metricValue")
        item_icons_layout.addWidget(self.host.item_icons_cache_size_label)
        self.host.item_icons_cache_path_label = QLabel(str(ITEM_ICONS_ROOT))
        self.host.item_icons_cache_path_label.setObjectName("mutedText")
        self.host.item_icons_cache_path_label.setWordWrap(True)
        item_icons_layout.addWidget(self.host.item_icons_cache_path_label)
        item_icons_layout.addWidget(self.host._section_note("这里保存已处理的物品图标缓存；清空后下次打开玩家背包会自动重建。"))
        self.host.clear_item_icons_cache_button = self.host._action_button("清除物品图标缓存", self.host.clear_item_icons_cache)
        self.host.clear_item_icons_cache_button.setObjectName("dangerButton")
        item_icons_layout.addWidget(self.host.clear_item_icons_cache_button)
        body_layout.addWidget(item_icons_group)

        plugins_group = self.host._group("插件缓存")
        plugins_layout = QVBoxLayout(plugins_group)
        plugins_layout.addWidget(self.host._section_note("可在各插件的诊断页查看和清理缓存。清理不会删除插件设置或项目文件。"))
        plugins_layout.addWidget(self.host._action_button(
            "管理插件缓存", lambda: self.host.more_functions_page.center.open_cache()
        ))
        body_layout.addWidget(plugins_group)

        library_group = self.host._group("区块库")
        library_layout = QVBoxLayout(library_group)
        library_layout.setContentsMargins(12, 12, 12, 12)
        library_layout.setSpacing(10)
        library_title = QLabel("复制保存的区块包")
        library_title.setObjectName("panelTitle")
        library_layout.addWidget(library_title)
        self.host.chunk_library_size_label = QLabel("未计算")
        self.host.chunk_library_size_label.setObjectName("metricValue")
        library_layout.addWidget(self.host.chunk_library_size_label)
        self.host.chunk_library_path_label = QLabel(str(CHUNK_LIBRARY))
        self.host.chunk_library_path_label.setObjectName("mutedText")
        self.host.chunk_library_path_label.setWordWrap(True)
        library_layout.addWidget(self.host.chunk_library_path_label)
        library_layout.addWidget(self.host._section_note("这里保存的是你复制到区块库的正式区块包，不属于地图预览缓存；清除会删除已保存的区块包。"))
        library_button_row = QHBoxLayout()
        self.host.clear_chunk_library_button = self.host._action_button("清空区块库", self.host.clear_chunk_library)
        self.host.clear_chunk_library_button.setObjectName("dangerButton")
        library_button_row.addWidget(self.host.clear_chunk_library_button)
        library_button_row.addStretch(1)
        library_layout.addLayout(library_button_row)
        body_layout.addWidget(library_group)

        log_group = self.host._group("日志")
        log_layout = QVBoxLayout(log_group)
        log_layout.setContentsMargins(12, 12, 12, 12)
        log_layout.setSpacing(10)
        log_title = QLabel("运行日志")
        log_title.setObjectName("panelTitle")
        log_layout.addWidget(log_title)
        self.host.log_size_label = QLabel("未计算")
        self.host.log_size_label.setObjectName("metricValue")
        log_layout.addWidget(self.host.log_size_label)
        self.host.log_path_label = QLabel(str(LOG_DIR))
        self.host.log_path_label.setObjectName("mutedText")
        self.host.log_path_label.setWordWrap(True)
        log_layout.addWidget(self.host.log_path_label)
        log_layout.addWidget(self.host._section_note("这里保存程序运行日志、错误摘要和诊断辅助信息；诊断包导出会读取这些内容。"))
        self.host.auto_log_cleanup_checkbox = QCheckBox("关闭程序时自动清理旧日志（推荐）")
        self.host.auto_log_cleanup_checkbox.setChecked(self.host.settings.auto_log_cleanup)
        self.host.auto_log_cleanup_checkbox.toggled.connect(self.host.on_cache_settings_changed)
        log_layout.addWidget(self.host.auto_log_cleanup_checkbox)

        log_limit_row = QHBoxLayout()
        log_limit_label = QLabel("日志上限")
        self.host.log_limit_spin = QSpinBox()
        self.host.log_limit_spin.setRange(1, 10240)
        self.host.log_limit_spin.setSingleStep(16)
        self.host.log_limit_spin.setSuffix(" MB")
        self.host.log_limit_spin.setValue(self.host.settings.log_limit_mb)
        self.host.log_limit_spin.valueChanged.connect(self.host.on_cache_settings_changed)
        log_limit_row.addWidget(log_limit_label)
        log_limit_row.addWidget(self.host.log_limit_spin, 1)
        log_layout.addLayout(log_limit_row)

        log_keep_row = QHBoxLayout()
        log_keep_label = QLabel("保留最近")
        self.host.log_keep_spin = QSpinBox()
        self.host.log_keep_spin.setRange(1, 999)
        self.host.log_keep_spin.setSuffix(" 份")
        self.host.log_keep_spin.setValue(self.host.settings.log_keep_count)
        self.host.log_keep_spin.valueChanged.connect(self.host.on_cache_settings_changed)
        log_keep_row.addWidget(log_keep_label)
        log_keep_row.addWidget(self.host.log_keep_spin, 1)
        log_layout.addLayout(log_keep_row)
        log_layout.addWidget(self.host._section_note("清理时会保留当前 latest.log 和本次运行日志，并优先删除更旧的 app/crash 日志。"))
        log_button_row = QHBoxLayout()
        self.host.cleanup_logs_button = self.host._action_button("立即清理旧日志", self.host.cleanup_old_logs_now)
        log_button_row.addWidget(self.host.cleanup_logs_button)
        log_button_row.addStretch(1)
        log_layout.addLayout(log_button_row)
        body_layout.addWidget(log_group)

        path_memory_group = self.host._group("路径记忆")
        path_memory_layout = QVBoxLayout(path_memory_group)
        path_memory_layout.setContentsMargins(12, 12, 12, 12)
        path_memory_layout.setSpacing(10)
        path_title = QLabel("文件对话框起始位置")
        path_title.setObjectName("panelTitle")
        path_memory_layout.addWidget(path_title)
        path_memory_layout.addWidget(self.host._section_note("打开存档、另存为、导入地图画、导出地图画会记住上次使用的位置。恢复默认会把这些起始位置重置为程序目录。"))
        self.host.path_memory_label = QLabel("")
        self.host.path_memory_label.setObjectName("mutedText")
        self.host.path_memory_label.setWordWrap(True)
        path_memory_layout.addWidget(self.host.path_memory_label)
        self.host.reset_path_memory_button = self.host._action_button("恢复默认路径", self.host.reset_remembered_paths)
        path_memory_layout.addWidget(self.host.reset_path_memory_button)
        body_layout.addWidget(path_memory_group)
        self.host.update_path_memory_label()

        body_layout.addStretch(1)
        scroll_area.setWidget(body)
        return scroll_area
