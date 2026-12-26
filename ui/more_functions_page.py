from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget, QStackedWidget

from core.constants import RESOURCES
from core.mcp_contract import PluginSnapshots
from core.plugin_host import PluginManager, plugin_data_root
from core.plugin_host.registry import inspect_archive
from core.plugin_host.storage import PluginStorage
from ui.plugins.runtime import RuntimeMixin
from ui.plugins.api import PluginUI
from core.plugin_host.services import Events, Snapshots
from core.plugin_host.data import PluginData
from ui.plugins.tasks import PluginTasks
from ui.plugins.map_api import MapAPI
from ui.plugins.mcp_registry import sync_registry
from ui.plugins.center import PluginCenter, icon_for, scroll
from ui.plugin_map_preview import capture_preview


class MoreFunctionsPage(RuntimeMixin, QWidget):
    """Host-owned plugin navigation and lifecycle UI."""

    world_saved = Signal(str, str, object)

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.world_saved.connect(self._refresh_after_save, Qt.ConnectionType.QueuedConnection)
        self.manager = PluginManager(plugin_data_root())
        self.pages: dict[str, QWidget] = {}
        self._contents: dict[str, QWidget] = {}
        self._apis = {}
        self.mcp_slots = {}
        self._failed = {}
        self.incompatible = {}
        self.prefs = self.manager.preferences
        self.configs = {}
        self.shortcuts = []
        self.pin_buttons = []
        self.pin_key = self.active = self.world_info = None
        self.workspace = getattr(host, "chunk_center_stack", None)
        if hasattr(host, "plugin_side"):
            self.workspace = QStackedWidget()
            self.center = PluginCenter(self, host.plugin_side)
            self.workspace.addWidget(self.center)
            host.map_view.pluginMenuRequested.connect(self.context_menu)
            host.map_view.selectionChanged.connect(lambda count: self.broadcast("on_selection_changed", count))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        title = QLabel("区块插件")
        title.setObjectName("panelTitle")
        layout.addWidget(title)

        self.feature_layout = QGridLayout()
        self.feature_layout.setSpacing(12)
        self.feature_layout.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        content = QWidget()
        content.setLayout(self.feature_layout)
        layout.addWidget(scroll(content))
        self.refresh()

    def refresh(self):
        self._clear_layout(self.feature_layout)
        self.shortcuts.clear()
        installed = self.manager.list_installed()
        index = {p["id"]: p for p in installed}
        self.incompatible.clear()
        for plugin in installed:
            try:
                self.manager.check_compatibility(plugin, index)
            except ValueError as exc:
                self.incompatible[plugin["id"]] = str(exc)

        sync_registry(self, installed)
        entries = list(self.contributions(installed, "chunk.more"))
        for index, (plugin, action) in enumerate(entries):
            icon = Path(plugin["path"]) / plugin["icon"] if plugin.get("icon") else RESOURCES / "app_icons/Jigsaw_Block_s.png"
            item = self._feature_card(
                action["title"], plugin.get("description") or plugin["version"], icon,
                lambda checked=False, p=plugin, a=action: self._open_plugin(p, action=a),
            )
            self.feature_layout.addWidget(item, index // 2, index % 2)
            self.shortcuts.append((item, plugin, action))
        more = getattr(self.host, "chunk_more_button", None)
        if more is not None:
            more.setVisible(bool(entries))
            if not entries and self.host.chunk_center_stack.currentWidget() is self:
                self.host.switch_to_chunk_clip()
        self._refresh_clip_actions(installed)
        if hasattr(self, "center"):
            self.register_extensions(installed)
            self.center.refresh(installed)
            self.layout_pins()
            self.update_availability()

    def _feature_card(self, title: str, description: str, icon_path: Path, callback) -> QPushButton:
        button = QPushButton()
        button.setObjectName("featureCard")
        button.setFixedSize(250, 220)
        button.setStyleSheet("""
            QPushButton#featureCard {
                background: #ffffff;
                border: 1px solid #cbd8dc;
                border-radius: 10px;
                padding: 0;
            }
            QPushButton#featureCard:hover {
                background: #f2faf8;
                border-color: #0f766e;
            }
            QPushButton#featureCard:pressed {
                background: #e4f3f0;
            }
            QPushButton#featureCard:disabled {
                background: #eef2f3;
                border-color: #d8e0e3;
            }
        """)
        card = QVBoxLayout(button)
        card.setContentsMargins(18, 18, 18, 16)
        card.setSpacing(10)
        icon = QLabel()
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setPixmap(QIcon(str(icon_path)).pixmap(72, 72))
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        heading = QLabel(title)
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading.setStyleSheet("font-size: 18px; font-weight: 700; background: transparent;")
        heading.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        detail = QLabel(description)
        detail.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        detail.setWordWrap(True)
        detail.setStyleSheet("color: #61717a; background: transparent;")
        detail.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        card.addWidget(icon)
        card.addWidget(heading)
        card.addWidget(detail, 1)
        button.clicked.connect(callback)
        return button

    def _refresh_clip_actions(self, installed):
        layout = getattr(self.host, "plugin_actions_layout", None)
        if layout is None:
            return
        self._clear_layout(layout)
        actions = list(self.contributions(installed, "chunk.sidebar"))
        for plugin, action in actions:
            button = QPushButton(action["title"])
            button.setObjectName("panelButton")
            button.setIcon(QIcon(str(Path(plugin["path"]) / action["icon"])) if action.get("icon") else icon_for(plugin))
            button.clicked.connect(lambda checked=False, p=plugin, a=action: self._open_plugin(p, action=a))
            layout.addWidget(button)
            self.shortcuts.append((button, plugin, action))
        group = getattr(self.host, "plugin_actions_group", None)
        if group is not None:
            group.setVisible(bool(actions))

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
            elif item.layout() is not None:
                MoreFunctionsPage._clear_layout(item.layout())


    def _refresh_after_save(self, session_id, dimension, chunks):
        from core.cache_manager import invalidate_position_tiles
        from core.plugin_api import PluginHostAPI

        session = self.host.session
        if not session or not session.info or PluginHostAPI._session_id(session.info) != session_id:
            return
        self.broadcast("on_world_saved")
        invalidate_position_tiles(self.host.map_cache_namespace, dimension, chunks)
        if dimension == self.host.dimension and self.host.map_view.map_bounds is not None:
            self.host.reload_current_world_preview()

    def _selection_snapshot(self):
        bounds = self.host.map_view.map_bounds
        return {
            "dimension": self.host.dimension,
            "chunks": sorted(self.host.map_view.selected),
            "map_loaded": bounds is not None,
            "loaded_map_bounds": list(bounds) if bounds is not None else None,
        }

    def _selection_error(self, plugin: dict) -> str | None:
        session = self.host.session
        info = getattr(session, "info", None) if session is not None else None
        if session is None or not bool(getattr(session, "is_open", False)) or info is None:
            return "请先以安全操作模式打开一个测试存档。"
        if not bool(getattr(info, "safe_operation_mode", False)):
            return "AI 功能只能使用安全操作模式的存档副本。"
        bounds = self.host.map_view.map_bounds
        chunks = self.host.map_view.selected
        if bounds is None:
            return "请先在区块剪辑中加载区块地图。"
        if not chunks:
            return "请先在区块地图上框选一个矩形区域。"
        outside = sum(not (bounds[0] <= x <= bounds[2] and bounds[1] <= z <= bounds[3]) for x, z in chunks)
        if outside:
            example = next((x,z) for x,z in chunks if not (
                bounds[0] <= x <= bounds[2] and bounds[1] <= z <= bounds[3]))
            return (f"选区超出已加载地图范围。已选 {len(chunks)} 个区块，其中 {outside} 个越界，"
                    f"例如区块 {example}。\n地图范围为 X {bounds[0]}～{bounds[2]}、Z {bounds[1]}～{bounds[3]}。")
        xs = {chunk[0] for chunk in chunks}
        zs = {chunk[1] for chunk in chunks}
        width, depth = max(xs) - min(xs) + 1, max(zs) - min(zs) + 1
        if len(chunks) != width * depth:
            return (f"选区必须是连续矩形。当前范围为 {width} × {depth} 个区块，"
                    f"实际选中 {len(chunks)} 个，缺少 {width * depth - len(chunks)} 个。")
        return None

    def _explain_selection(self, plugin, reason):
        view = self.host.map_view
        info = getattr(getattr(self.host, "session", None), "info", None)
        if (not view.selected or view.map_bounds is None or self.host.loading or self.host.rendering
                or not getattr(info, "safe_operation_mode", False) or not self.host.session.is_open):
            QMessageBox.information(self, "插件暂不可用", reason)
            return
        selected = view.selected.copy()
        dialog = QMessageBox(QMessageBox.Icon.Information, plugin["name"] + " · 请调整选区",
                             reason, parent=self.host)
        dialog.setInformativeText("地图可能还保留了上次选择的区块。可保留选区手动调整，"
                                  "或清空选择后一次拖出新矩形，再点击插件。清空选择不会删除地图区块。")
        keep = dialog.addButton("保留选区", QMessageBox.ButtonRole.RejectRole)
        reset = dialog.addButton("清空并重新框选", QMessageBox.ButtonRole.ActionRole)
        dialog.setDefaultButton(keep)
        dialog.setEscapeButton(keep)
        dialog.exec()
        retry = dialog.clickedButton() is reset
        dialog.deleteLater()
        if (retry and self.center.can_leave() and getattr(self.host.session, "info", None) is info
                and view.selected == selected and not self.host.loading and not self.host.rendering):
            self.request_selection()
            view.clear_selection()
            self.host.status.showMessage("请在地图上拖出一个连续矩形，再点击" + plugin["name"] + "。")

    def _import(self, target=None, *, filename=None):
        if not self.center.can_leave():
            return
        for content in self._contents.values():
            busy = getattr(content, "is_busy", None)
            if not callable(busy):
                continue
            try:
                if busy():
                    QMessageBox.information(self, "插件正在运行", "请先停止插件中的任务，再导入或升级插件。")
                    return
            except Exception:
                QMessageBox.warning(self, "无法确认插件状态", "插件未能报告任务状态，已取消导入。")
                return
        if not filename:
            filename, _ = QFileDialog.getOpenFileName(
                self,
                "导入方块工坊插件",
                self.host._dialog_directory("plugin_import_dir"),
                "方块工坊插件 (*.bwplugin *.zip)",
            )
        if not filename:
            return
        try:
            meta = inspect_archive(Path(filename))
            if target and meta["id"] != target:
                raise ValueError("升级包的插件 ID 与所选插件不一致。")
            if not self.can_release(meta["id"]) or self.in_use(meta["id"]):
                return
            text = (f"{meta['name']}  {meta['version']}\nID: {meta['id']}  ·  {meta.get('author') or '未声明作者'}"
                    f"\n{meta['description']}\n\n插件可执行本地 Python 代码，不受沙箱隔离。仅安装可信来源的文件。")
            if QMessageBox.question(self, "确认安装插件", text, QMessageBox.StandardButton.Yes |
                                    QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.host._remember_dialog_path("plugin_import_dir", filename)
            plugin = self.manager.install(Path(filename), expected=meta)
            self._discard_plugin_cache(plugin["id"])
            self.refresh()
            self.center.manage(plugin["id"])
            self.host.status.showMessage(f"已安装 {plugin['name']}", 6000)
        except Exception as exc:
            QMessageBox.warning(self, "插件导入失败", str(exc))

    def _uninstall(self, plugin: dict) -> None:
        plugin_id = plugin["id"]
        if not self.center.can_leave() or not self.can_release(plugin_id) or self.in_use(plugin_id):
            return
        answer = QMessageBox.question(
            self,
            "卸载插件",
            f"将删除 {plugin['name']} 的所有已安装代码版本。用户项目和插件数据会保留。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.manager.uninstall(plugin_id)
            self._discard_plugin_cache(plugin_id)
            self.refresh()
            self.host.status.showMessage(f"已卸载 {plugin['name']}；插件数据已保留。", 6000)
        except Exception as exc:
            QMessageBox.warning(self, "插件卸载失败", str(exc))

    def _discard_plugin_cache(self, plugin_id: str) -> None:
        if self.active == plugin_id:
            self.leave()
        self.notify(plugin_id, "on_deactivate")
        self.notify(plugin_id, "on_dispose")
        config = self.configs.pop(plugin_id, None)
        if config:
            config.listeners.clear()
            config.storage.log("dispose")
        stale_page = self.pages.pop(plugin_id, None)
        self._contents.pop(plugin_id, None)
        if stale_page is not None:
            self.workspace.removeWidget(stale_page)
            stale_page.deleteLater()
        api = self._apis.pop(plugin_id, None)
        slot = self.mcp_slots.pop(plugin_id, None)
        if slot is not None and slot is not getattr(api, "mcp", None):
            self.host.mcp_bridge.tools.drop_plugin(slot)
        if api:
            if hasattr(api, "mcp"):
                self.host.mcp_bridge.tools.drop_plugin(api.mcp)
            if hasattr(api, "map"):
                api.map.dispose()
            if hasattr(api, "events"):
                api.events.clear()
            if hasattr(api, "tasks"):
                api.tasks.dispose()
        self._failed.pop(plugin_id, None)

    def _api(self, plugin, parent):
        from ui.plugins.host_api import DesktopPluginAPI

        panel = getattr(self.host, "resource_pack_panel", None)
        api = DesktopPluginAPI(
            self.manager.data_root / "plugin_data" / plugin["id"],
            on_missing_material=panel.material_missing.emit if panel is not None else None,
            session_provider=lambda: self.host.session,
            selection_provider=self._selection_snapshot,
            region_selection_requester=self.request_selection,
            on_world_saved=self.world_saved.emit,
            map_preview_provider=lambda: capture_preview(self.host),
            map_tiles_provider=lambda: capture_preview(self.host, tiled=True),
        )
        api.settings = self.settings_for(plugin)
        api.data = PluginData(self.manager.data_root, plugin)
        api.storage = api.settings.storage
        api.log = api.storage.log
        api.api_version = plugin.get("host_api", 1)
        api.ui = PluginUI(parent, self.host.status)
        Snapshots(self.host).bind(api)
        return api

    def open_settings(self, plugin):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox
        if not self.center.can_leave() or not self.prefs.enabled(plugin["id"]):
            return
        dialog = QDialog(self.center)
        dialog.setWindowTitle(plugin["name"] + " · 高级设置")
        layout = QVBoxLayout(dialog)
        try:
            api = self._api(plugin, dialog)
            page = self.manager.create_settings_page(plugin["id"], api, dialog)
            if not isinstance(page, QWidget):
                raise TypeError("自定义设置页必须返回 QWidget")
            layout.addWidget(page)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            dialog.exec()
            self.center.form.reload()
        except Exception as exc:
            QMessageBox.warning(dialog, "高级设置不可用", str(exc))
        finally:
            dialog.deleteLater()

    def prepare_build_workspace(self):
        plugin = next((item for item in self.manager.list_installed() if item["id"] == "build_workspace"), None)
        if not plugin or self.reason(plugin):
            return False
        self._open_plugin(plugin, background=True)
        return plugin["id"] in self.pages

    def _open_plugin(self, plugin, button=None, action=None, *, background=False):
        selection_error = self.reason(plugin, action)
        if selection_error:
            if background:
                return
            if self.explain_on_click(plugin, action):
                self._explain_selection(plugin, selection_error)
            else:
                QMessageBox.information(self, "插件暂不可用", selection_error)
            return
        if not background and hasattr(self, "center") and not self.center.can_leave():
            return
        plugin_id = plugin["id"]
        try:
            if plugin_id not in self.pages:
                wrapper = QWidget()
                api = self._api(plugin, wrapper)
                api.events = Events(api.log)
                api.tasks = PluginTasks(wrapper, api.log, api.ui.show_notification)
                if hasattr(self.host, "mcp_bridge"):
                    api.mcp = self.mcp_slots.get(plugin_id) or PluginSnapshots(plugin_id, self.host.mcp_bridge.tools.context)
                    api.mcp.tasks = api.tasks
                if hasattr(self.host.map_view, "plugin_maps"):
                    api.map = MapAPI(self.host.map_view, api.events, lambda: self.host.loading or self.host.rendering)
                    api.selection.set = api.map.select
                self._apis[plugin_id] = api
                layout = QVBoxLayout(wrapper)
                header = QHBoxLayout()
                back = QPushButton("← 返回")
                back.setObjectName("panelButton")
                back.setMaximumWidth(90)
                back.clicked.connect(self.back if hasattr(self, "center") else self.host.open_more_functions)
                heading = QLabel(plugin["name"])
                heading.setObjectName("panelTitle")
                header.addWidget(back)
                header.addWidget(heading)
                header.addStretch(1)
                layout.addLayout(header)
                try:
                    content = self.manager.create_page(plugin_id, self._apis[plugin_id], wrapper)
                    if not isinstance(content, QWidget):
                        raise ValueError("插件未返回有效页面。")
                    subtitle = getattr(content, "header_subtitle", None)
                    if isinstance(subtitle, QLabel):
                        content.layout().removeWidget(subtitle)
                        header.insertWidget(2, subtitle, 1)
                    layout.addWidget(content, 1)
                except Exception:
                    wrapper.deleteLater()
                    raise
                self.pages[plugin_id] = wrapper
                self._contents[plugin_id] = content
                self.workspace.addWidget(wrapper)
                if hasattr(api, "mcp"):
                    self.host.mcp_bridge.changed.emit()
                api.log("activate " + plugin["version"])
                self.notify(plugin_id, "on_activate")
                api.settings.on_changed(lambda values: self.settings_changed(plugin_id, values))
            if background:
                return
            if hasattr(self, "center"):
                self.enter(plugin_id)
            else:
                self.workspace.setCurrentWidget(self.pages[plugin_id])
            if action and action.get("command", "open_workspace") != "open_workspace":
                try:
                    self._contents[plugin_id].run_command(action["command"])
                except Exception as exc:
                    self._apis[plugin_id].log(f"command: {exc}")
                    QMessageBox.warning(self, "插件操作失败", str(exc))
                    return
            self.host.right_stack.setVisible(False)
            self.host.status.showMessage(f"已打开 {plugin['name']}")
        except Exception as exc:
            self._discard_plugin_cache(plugin_id)
            self._failed[plugin_id] = str(exc) or type(exc).__name__
            PluginStorage(self.manager.data_root, plugin_id).log(f"load: {exc}")
            if button:
                button.setEnabled(False)
                button.setToolTip(str(exc))
            self.refresh()
            if not background:
                QMessageBox.warning(self, "插件无法启动", str(exc))
