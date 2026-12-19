from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap, QTextDocument, QImageReader
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QScrollArea,
    QStackedWidget, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from core.constants import RESOURCES
from core.plugin_host.registry import LOCATIONS
from core.plugin_host.storage import PluginStorage
from .settings_form import SettingsForm, Switch


def label(text, style="mutedText"):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    result.setObjectName(style)
    return result


def button(text, callback, primary=False):
    result = QPushButton(text)
    result.setObjectName("primaryButton" if primary else "panelButton")
    result.clicked.connect(lambda: callback())
    return result


def scroll(widget):
    if not widget.objectName():
        widget.setObjectName("settingsBody")
    area = QScrollArea()
    area.setObjectName("settingsScrollArea")
    area.setWidgetResizable(True)
    area.setWidget(widget)
    return area


def icon_for(plugin):
    path = Path(plugin["path"]) / plugin["icon"] if plugin.get("icon") else RESOURCES / "app_icons/Jigsaw_Block_s.png"
    icon = QIcon(str(path))
    sizes = icon.availableSizes()
    if sizes and sizes[-1].width() < 44:
        return QIcon(QPixmap(str(path)).scaled(44, 44, Qt.AspectRatioMode.KeepAspectRatio))
    return icon


class Document(QTextBrowser):
    """Only load bounded raster images from the installed package."""
    def loadResource(self, kind, url):
        if kind != QTextDocument.ResourceType.ImageResource or not url.isRelative() or url.authority():
            return None
        try:
            if url.path().startswith(("/", "\\")) or ":" in url.path():
                return None
            path = (self.base / url.path()).resolve()
            if not path.is_relative_to(self.package) or path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                return None
            reader = QImageReader(str(path))
            reader.setAutoDetectImageFormat(False)
            size = reader.size()
            if not size.isValid() or size.width() * size.height() > 16000000:
                return None
            reader.setScaledSize(size.scaled(min(400, size.width()), 600, Qt.AspectRatioMode.KeepAspectRatio))
            return reader.read()
        except (OSError, ValueError):
            return None

    def __init__(self, plugin, field, fallback):
        super().__init__()
        self.setOpenLinks(False)
        if plugin.get(field):
            try:
                self.package = Path(plugin["path"]).resolve()
                file = (self.package / plugin[field]).resolve()
                if not file.is_relative_to(self.package):
                    raise ValueError("文档路径越界")
                self.base = file.parent
                source = file.read_text(encoding="utf-8-sig")
                self.document().setMarkdown(source, QTextDocument.MarkdownFeature.MarkdownNoHTML)
                return
            except (OSError, ValueError):
                fallback = "文档无法读取"
        self.setPlainText(fallback)


class PluginCenter(QFrame):
    def __init__(self, runtime, side):
        super().__init__()
        self.setObjectName("mapPanel")
        self.runtime = runtime
        self.prefs = runtime.manager.preferences
        self.plugins = {}
        self.current = None
        self.form = None
        self.side_buttons = []
        self.launchers = []
        for index, name in enumerate(("我的插件", "插件管理", "开发者工具")):
            item = QPushButton(name)
            item.setObjectName("subModuleButton")
            item.setCheckable(True)
            item.clicked.connect(lambda checked=False, i=index: self.show_section(i))
            side.layout().addWidget(item)
            self.side_buttons.append(item)
        self.options = []
        for key, title in (("shortcuts", "显示区块插件快捷操作"), ("pins", "显示固定导航按钮")):
            option = QCheckBox(title)
            option.setChecked(self.prefs.get("@ui").get(key, True))
            option.clicked.connect(lambda on, k=key: runtime.change("@ui", **{k: on}))
            self.options.append(option)
            side.layout().addWidget(option)
        side.layout().addStretch()
        self.summary = label("")
        side.layout().addWidget(self.summary)

        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QFrame()
        header.setObjectName("mapBar")
        bar = QHBoxLayout(header)
        self.heading = label("我的插件", "panelTitle")
        bar.addWidget(self.heading)
        bar.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索名称、作者或 ID")
        self.search.setClearButtonEnabled(True)
        self.search.setFixedWidth(210)
        self.search.textChanged.connect(self.filter)
        bar.addWidget(self.search)
        self.mode = QComboBox()
        self.mode.addItems(["网格", "列表"])
        self.mode.setCurrentIndex(int(self.prefs.get("@ui").get("list", False)))
        self.mode.currentIndexChanged.connect(self.change_mode)
        bar.addWidget(self.mode)
        runtime.import_button = button("安装插件", runtime._import, True)
        bar.addWidget(runtime.import_button)
        layout.addWidget(header)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.catalog = QWidget()
        self.catalog.setObjectName("settingsBody")
        self.grid = QGridLayout(self.catalog)
        self.grid.setContentsMargins(16, 16, 16, 16)
        self.grid.setSpacing(12)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.stack.addWidget(scroll(self.catalog))
        management = QWidget()
        row = QHBoxLayout(management)
        self.list = QListWidget()
        self.list.setObjectName("pluginList")
        self.list.setFixedWidth(200)
        self.list.setIconSize(QSize(28, 28))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self.selected)
        row.addWidget(self.list)
        self.details = QStackedWidget()
        row.addWidget(self.details, 1)
        self.stack.addWidget(management)

        options = QWidget()
        settings = QVBoxLayout(options)
        settings.setContentsMargins(18, 18, 18, 18)
        settings.addWidget(label("插件开发与诊断", "panelTitle"))
        settings.addWidget(label(str(runtime.manager.data_root)))
        settings.addWidget(button("打开插件数据根目录", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(runtime.manager.data_root)))))
        settings.addWidget(button("重新扫描已安装插件", self.rescan))
        self.dev_report = label("")
        settings.addWidget(self.dev_report)
        settings.addStretch()
        settings.addWidget(label("插件为本地可执行的 Python 代码。请仅安装来自可信来源的插件。"))
        self.stack.addWidget(options)
        self.side_buttons[2].setVisible(getattr(getattr(runtime.host, "settings", None), "developer_tools", False))
        self.show_section(0)

    def rescan(self):
        if self.can_leave() and not self.runtime.tasks_running():
            self.runtime.refresh()

    def change_mode(self, index):
        self.runtime.change("@ui", list=bool(index))

    def show_section(self, index):
        self.stack.setCurrentIndex(index)
        self.heading.setText(self.side_buttons[index].text())
        for n, item in enumerate(self.side_buttons):
            item.setChecked(n == index)
        self.mode.setVisible(index == 0 and bool(self.plugins))
        self.search.setVisible(index != 2 and bool(self.plugins))
        self.list.setVisible(bool(self.plugins))
        for item in self.options:
            item.setVisible(bool(self.plugins))

    def open_cache(self):
        host = self.runtime.host
        host.switch_module(host.plugins_index)
        if self.current:
            self.manage(self.current, 5)
        else:
            self.show_section(1)

    def manage(self, pid, tab=0):
        self.search.clear()
        self.show_section(1)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == pid:
                self.list.setCurrentRow(i)
                if self.current == pid:
                    self.tabs.setCurrentIndex(tab)
                break

    def selected(self, item, old):
        if not item:
            return
        if not self.can_leave():
            self.list.blockSignals(True)
            self.list.setCurrentItem(old)
            self.list.blockSignals(False)
            return
        self.current = item.data(Qt.ItemDataRole.UserRole)
        self.render_details()

    def can_leave(self):
        if not self.form or not self.form.dirty():
            return True
        choice = QMessageBox.StandardButton
        result = QMessageBox.question(self, "未保存的插件设置", "应用刚刚修改的设置？",
                                      choice.Save | choice.Discard | choice.Cancel, choice.Cancel)
        if result == choice.Save:
            return self.form.apply()
        if result == choice.Discard:
            self.form.reload()
            return True
        return False

    def refresh(self, installed):
        self.plugins = {p["id"]: p for p in installed}
        self.list.blockSignals(True)
        self.list.clear()

        if self.current not in self.plugins:
            self.current = next(iter(self.plugins), None)
        for p in installed:
            pid = p["id"]
            item = QListWidgetItem(icon_for(p), p["name"])
            item.setToolTip(p["name"] + " · " + self.status(pid))
            item.setData(Qt.ItemDataRole.UserRole, pid)
            self.list.addItem(item)
            if not self.prefs.enabled(pid):
                item.setForeground(Qt.GlobalColor.gray)
            if pid == self.current:
                self.list.setCurrentRow(self.list.count()-1)
        self.list.blockSignals(False)
        count = sum(self.prefs.enabled(pid) for pid in self.plugins)
        msg = f"已启用 {count} / {len(installed)} 个插件"
        if self.prefs.safe_mode:
            msg = "安全启动：所有插件已禁用。" + self.prefs.error
        self.summary.setText(msg)
        self.dev_report.setText("\n".join(f"{pid}  ·  {p['version']}  ·  {self.status(pid)}"
                                          for pid, p in self.plugins.items()) or "暂无插件")
        self.show_section(self.stack.currentIndex())
        self.render_details()
        self.filter()

    def status(self, pid):
        if not self.prefs.enabled(pid):
            return "已停用"
        if pid in self.runtime.incompatible:
            return "依赖或版本不兼容"
        if self.prefs.get(pid).get("disable_next_start"):
            return "下次启动停用"
        return "加载失败" if pid in self.runtime._failed else "已启用"

    def filter(self):
        query = self.search.text().strip().casefold()
        self.runtime._clear_layout(self.grid)
        self.launchers.clear()
        self.cards = []
        for i, (pid, p) in enumerate(self.plugins.items()):
            matches = query in " ".join((pid, p["name"], p.get("author", ""))).casefold()
            self.list.item(i).setHidden(not matches)
            if matches and self.prefs.enabled(pid) and self.prefs.get(pid).get("visible", True):
                self.cards.append(self.card(p))
        if not self.cards:
            self.cards.append(label("没有匹配的插件。" if query else
                                    "暂无可用插件。可在插件管理中启用。" if self.plugins else
                                    "尚未安装插件。可拖入 .bwplugin 文件，请仅安装可信来源的插件。"))
        self.reflow()
        self.runtime.update_availability()

    def reflow(self):
        columns = 1 if self.mode.currentIndex() else max(1, (self.width()-36)//285)
        for row in range(self.grid.rowCount()):
            self.grid.setRowStretch(row, 0)
        for i, widget in enumerate(self.cards):
            if self.grid.indexOf(widget) >= 0:
                self.grid.removeWidget(widget)
            self.grid.addWidget(widget, i//columns, i%columns)
        self.grid.setRowStretch((len(self.cards)+columns-1)//columns, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "cards") and event.oldSize().width() != event.size().width():
            self.reflow()

    def card(self, p):
        pid = p["id"]
        card = QFrame()
        card.setObjectName("pluginCard")
        grid_mode = not self.mode.currentIndex()
        layout = QVBoxLayout(card) if grid_mode else QHBoxLayout(card)
        if grid_mode:
            card.setMaximumWidth(400)
        layout.setContentsMargins(12, 14, 12, 14)
        layout.setSpacing(14)
        heading = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(icon_for(p).pixmap(44, 44))
        heading.addWidget(icon)
        titles = QVBoxLayout()
        titles.addWidget(label(p["name"], "panelTitle"))
        titles.addWidget(label(" · ".join(filter(None, (p.get("author"), p["version"])))))
        heading.addLayout(titles, 1)
        layout.addLayout(heading)
        description = label(self.runtime.incompatible.get(pid) or p.get("description") or self.status(pid))
        description.setMinimumHeight(42)
        layout.addWidget(description, 1)
        actions = QHBoxLayout()
        launch = button("打开", lambda: self.runtime._open_plugin(p), True)
        self.launchers.append((launch, p, None))
        actions.addWidget(launch)
        actions.addWidget(button("详情", lambda: self.manage(pid)))
        if pid in self.runtime._failed:
            actions.addWidget(button("重试", lambda: self.runtime.retry(p)))
        layout.addLayout(actions)
        card.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        card.customContextMenuRequested.connect(lambda pos: self.menu(p, card.mapToGlobal(pos)))
        return card

    def menu(self, p, point):
        pid = p["id"]
        menu = QMenu(self)
        menu.addAction("查看简介", lambda: self.manage(pid))
        menu.addAction("插件设置", lambda: self.manage(pid, 1))
        menu.addAction("界面入口", lambda: self.manage(pid, 2))
        if self.runtime.pinnable(p):
            pinned = self.prefs.get(pid).get("pinned", False)
            menu.addAction("取消固定" if pinned else "固定到顶部导航", lambda: self.runtime.change(pid, pinned=not pinned))
        menu.addSeparator()
        menu.addAction("停用插件", lambda: self.runtime.toggle(p, False))
        menu.addAction("卸载插件", lambda: self.runtime._uninstall(p))
        menu.exec(point)

    def render_details(self):
        old_tab = self.tabs.currentIndex() if getattr(self, "tabs", None) else 0
        old = self.details.currentWidget()
        if old:
            self.details.removeWidget(old)
            old.deleteLater()
        self.form = None
        self.open_button = None
        if not self.current:
            self.details.addWidget(label("尚未安装插件。"))
            self.tabs = None
            return
        pid = self.current
        p = self.plugins[pid]
        panel = QWidget()
        body = QVBoxLayout(panel)
        info = QHBoxLayout()
        title = QVBoxLayout()
        title.addWidget(label(p["name"], "panelTitle"))
        title.addWidget(label(" · ".join(filter(None, (p["version"], p.get("author"), self.status(pid))))))
        info.addLayout(title, 1)
        self.toggle = Switch("启用插件", self.prefs.enabled(pid))
        self.toggle.setEnabled(not self.prefs.safe_mode)
        self.toggle.clicked.connect(lambda checked: self.runtime.toggle(p, checked))
        info.addWidget(self.toggle)
        body.addLayout(info)
        actions = QHBoxLayout()
        self.open_button = button("打开", lambda: self.runtime._open_plugin(p), True)
        actions.addWidget(self.open_button)
        actions.addWidget(button("本地升级", lambda: self.runtime._import(pid)))
        if self.prefs.get(pid).get("disable_next_start"):
            actions.addWidget(button("取消停用", lambda: self.runtime.change(pid, disable_next_start=False)))
        if pid in self.runtime._failed:
            actions.addWidget(button("重试", lambda: self.runtime.retry(p)))
        actions.addStretch()
        actions.addWidget(button("卸载", lambda: self.runtime._uninstall(p)))
        body.addLayout(actions)
        tabs = self.tabs = QTabWidget()
        tabs.setObjectName("pluginTabs")
        body.addWidget(tabs)
        intro = QWidget()
        about = QVBoxLayout(intro)
        about.setContentsMargins(0, 6, 0, 0)
        about.addWidget(Document(p, "readme", p.get("description") or "暂无详细介绍。"))
        links = QHBoxLayout()
        for field, title in (("homepage", "项目主页"), ("issues", "反馈问题")):
            url = QUrl(p.get(field, ""))
            if url.isValid() and url.scheme() == "https" and url.host() and not url.userInfo():
                link = button(title, lambda u=url: QDesktopServices.openUrl(u))
                link.setToolTip(url.toString())
                links.addWidget(link)
        if links.count():
            about.addLayout(links)
        tabs.addTab(intro, "简介")
        try:
            self.form = SettingsForm(self.runtime.settings_for(p))
            if self.form.settings.recovered:
                self.form.layout().insertWidget(0, label("原配置损坏，已读取备份或默认值。应用后会保留损坏的文件。", "warningText"))
            if p.get("settings", {}).get("custom") and self.prefs.enabled(pid) and pid not in self.runtime.incompatible:
                self.form.layout().insertWidget(0, button("打开高级设置", lambda: self.runtime.open_settings(p)))
            tabs.addTab(scroll(self.form), "设置")
        except Exception as exc:
            tabs.addTab(label(str(exc)), "设置")
        tabs.addTab(scroll(self.interface(p)), "界面")
        req = dict(p.get("requires", {}))
        if p.get("requires_selection"):
            req.update(world=True, map=True, selection=True)
        names = {"world": "已打开存档", "map": "已加载区块地图", "selection": "安全模式下的矩形选区"}
        needs = "、".join(names.get(k, k) for k, v in req.items() if v) or "无"
        requirements = ["运行条件：" + needs]
        host = p.get("host_version", {})
        if "min" in host:
            requirements.append("方块工坊 ≥ " + host["min"])
        if "max_exclusive" in host:
            requirements.append("方块工坊 < " + host["max_exclusive"])
        for group, title in (("plugins", "插件"), ("libraries", "运行库")):
            for name, version in p.get("dependencies", {}).get(group, {}).items():
                requirements.append(f"{title} {name} ≥ {version}")
        requirements.append("插件在本机执行 Python 代码，声明的条件不是系统沙箱。")
        tabs.addTab(scroll(label("\n\n".join(requirements))), "能力")
        tabs.addTab(Document(p, "changelog", "暂无更新记录。"), "更新日志")
        tabs.addTab(scroll(self.diagnostics(p)), "诊断")
        if p.get("license_file"):
            tabs.addTab(Document(p, "license_file", "未提供许可信息"), "许可")
        tabs.setCurrentIndex(max(0, old_tab))
        self.details.addWidget(panel)
        self.runtime.update_availability()

    def interface(self, p):
        page = QWidget()
        layout = QVBoxLayout(page)
        pid = p["id"]
        prefs = self.prefs.get(pid)
        options = [("visible", "在我的插件中显示", True)]
        if self.runtime.pinnable(p):
            options.append(("pinned", "固定到顶部导航", False))
        for key, title, default in options:
            check = QCheckBox(title)
            check.setChecked(prefs.get(key, default))
            check.clicked.connect(lambda on, k=key: self.runtime.change(pid, **{k: on}))
            layout.addWidget(check)
        for action in self.runtime.actions(p):
            check = QCheckBox(LOCATIONS[action["location"]] + " · " + action["title"])
            key = "action." + action["id"]
            check.setChecked(prefs.get(key, action.get("default_visible", True)))
            check.clicked.connect(lambda on, k=key: self.runtime.change(pid, **{k: on}))
            layout.addWidget(check)
        if prefs.get("pinned"):
            row = QHBoxLayout()
            row.addWidget(button("固定栏左移", lambda: self.runtime.move_pin(pid, -1)))
            row.addWidget(button("固定栏右移", lambda: self.runtime.move_pin(pid, 1)))
            layout.addLayout(row)
        self.runtime.shortcut_editor(layout, p)
        layout.addStretch()
        return page

    def diagnostics(self, p):
        page = QWidget()
        layout = QVBoxLayout(page)
        pid = p["id"]
        layout.addWidget(label(f"ID: {pid}   API: {p.get('host_api', 1)}"))
        layout.addWidget(label(self.runtime.incompatible.get(pid) or self.runtime._failed.get(pid, self.status(pid))))
        layout.addWidget(label(f"插件数据版本：{p.get('data_version', 1)}"))
        data = self.runtime.manager.data_root / "plugin_data" / pid
        for name, path in (("安装目录", Path(p.get("path", ""))), ("数据目录", data)):
            item = button(name, lambda dest=path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest))))
            item.setEnabled(path.is_dir())
            layout.addWidget(item)
        storage = PluginStorage(self.runtime.manager.data_root, pid)
        summary = label("")
        layout.addWidget(summary)
        def inspect_cache(clear=False):
            try:
                if clear:
                    if pid in self.runtime.pages:
                        raise ValueError("请先停用插件，再清理缓存。")
                    choice = QMessageBox.StandardButton
                    if QMessageBox.question(page, "清理缓存", "仅删除此插件专用缓存，不删除设置和项目。",
                                            choice.Yes | choice.No, choice.No) != choice.Yes:
                        return
                    storage.clear_cache()
                summary.setText(f"专用缓存：{storage.cache_size() / 1024:.1f} KB")
            except (ValueError, OSError) as exc:
                summary.setText(str(exc))
        row = QHBoxLayout()
        row.addWidget(button("统计缓存", inspect_cache))
        row.addWidget(button("清理缓存", lambda: inspect_cache(True)))
        layout.addLayout(row)
        try:
            log = storage.path("plugin.log")
            if log.is_file():
                layout.addWidget(button("查看运行日志", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log)))))
        except ValueError as exc:
            summary.setText(str(exc))
        for version in self.runtime.manager.versions():
            if version["id"] == pid and version["version"] != p["version"]:
                layout.addWidget(button("切换到 " + version["version"], lambda v=version: self.runtime.select_version(v)))
        layout.addStretch()
        return page
