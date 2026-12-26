from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMessageBox, QMenu, QToolButton

from core.constants import RESOURCES
from core.plugin_host.preferences import PluginSettings
from core.plugin_host.storage import PluginStorage
from .center import icon_for
from .extensions import ExtensionMixin


class RuntimeMixin(ExtensionMixin):
    def settings_for(self, p):
        pid = p["id"]
        if pid not in self.configs:
            settings = PluginSettings(self.manager.data_root, p)
            if pid == "voidstory" and not settings.path.exists() and "project_directory" in settings.fields:
                previous = getattr(getattr(self.host, "settings", None), "voidstory_project_dir", "")
                if previous:
                    settings.set("project_directory", previous)
            self.configs[pid] = settings
        return self.configs[pid]

    def change(self, pid, **changes):
        if not self.center.can_leave():
            return False
        try:
            self.prefs.update(pid, **changes)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法保存插件状态", str(exc))
            return False
        self.refresh()
        return True

    def in_use(self, pid):
        def depends_on(other, visited):
            if other in visited:
                return False
            visited.add(other)
            deps = self.center.plugins.get(other, {}).get("dependencies", {}).get("plugins", {})
            return pid in deps or any(depends_on(key, visited) for key in deps)

        for other in self.pages:
            meta = self.center.plugins.get(other, {})
            if depends_on(other, set()):
                QMessageBox.information(self, "插件依赖", f"请先停用依赖此插件的 {meta['name']}。")
                return True
        return False

    def tasks_running(self):
        from .tasks import PluginTasks
        return PluginTasks.any_running()

    def busy(self, pid):
        api = self._apis.get(pid)
        if getattr(api, "tasks", None) and api.tasks.busy:
            return True
        page = self._contents.get(pid)
        if page is None:
            return False
        return bool(getattr(page, "is_busy", lambda: False)()) or any(
            thread.isRunning() for thread in page.findChildren(QThread)
        )

    def can_release(self, pid, closing=False):
        page = self._contents.get(pid)
        if page is None:
            return True
        try:
            if self.busy(pid):
                QMessageBox.information(self, "插件正在运行", "请先结束插件任务。")
                return False
            check = getattr(page, "can_close", None)
            if not check and not closing:
                check = getattr(page, "leave", None)
            return not check or bool(check())
        except Exception as exc:
            QMessageBox.warning(self, "无法确认插件状态", str(exc))
            return False

    def toggle(self, p, enabled):
        pid = p["id"]
        def restore_switch():
            if self.center.current == pid:
                self.center.toggle.setChecked(self.prefs.enabled(pid))

        try:
            if not enabled and self.in_use(pid):
                restore_switch()
                return
            if not enabled and self.busy(pid):
                restore_switch()
                choice = QMessageBox.StandardButton
                if QMessageBox.question(self, "插件正在运行", "本次保持运行，下次启动时停用此插件？",
                                        choice.Yes | choice.No, choice.No) == choice.Yes:
                    self.change(pid, disable_next_start=True)
                return
        except Exception as exc:
            restore_switch()
            QMessageBox.warning(self, "无法确认插件状态", str(exc))
            return
        if (not enabled and not self.can_release(pid)) or not self.change(pid, enabled=enabled, disable_next_start=False):
            restore_switch()
            return
        if not enabled:
            self._discard_plugin_cache(pid)
        self.host.status.showMessage(("已启用 " if enabled else "已停用 ") + p["name"])

    def retry(self, p):
        self._failed.pop(p["id"], None)
        self.refresh()
        self._open_plugin(p)

    def select_version(self, p):
        pid = p["id"]
        if not self.center.can_leave() or not self.can_release(pid) or self.in_use(pid):
            return
        if QMessageBox.question(self, "切换插件版本", "切换到 " + p["version"] + "？项目和设置不会回退。",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.manager.select_version(pid, p["version"])
            self._discard_plugin_cache(pid)
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, "切换失败", str(exc))

    def notify(self, pid, event, *args):
        api = self._apis.get(pid)
        if getattr(api, "events", None):
            api.events.emit(event.removeprefix("on_"), *args)
        callback = getattr(self._contents.get(pid), event, None)
        if callable(callback):
            try:
                callback(*args)
            except Exception as exc:
                PluginStorage(self.manager.data_root, pid).log(f"{event}: {exc}")
                self.host.status.showMessage(f"{pid} · {event}: {exc}")

    def broadcast(self, event, *args):
        for pid in tuple(self._contents):
            self.notify(pid, event, *args)

    def settings_changed(self, pid, values):
        if hasattr(self, "center") and self.center.current == pid and self.center.form:
            self.center.form.reload()
        self.notify(pid, "on_settings_changed", values)

    def update_availability(self):
        if not hasattr(self, "center"):
            return
        session = getattr(self.host, "session", None)
        info = getattr(session, "info", None) if getattr(session, "is_open", False) else None
        if self.world_info is not info:
            previous, self.world_info = self.world_info, info
            if previous:
                self.broadcast("on_world_closed")
            if info:
                self.broadcast("on_world_opened")
        buttons = self.shortcuts + self.center.launchers
        if self.center.current in self.center.plugins and getattr(self.center, "open_button", None):
            buttons.append((self.center.open_button, self.center.plugins[self.center.current], None))
        reasons = {}
        for btn, p, action in buttons:
            key = (p["id"], tuple(action.get("requires", ())) if action else ())
            if key not in reasons:
                reasons[key] = self.reason(p, action)
            reason = reasons[key]
            btn.setEnabled(not reason or self.explain_on_click(p, action))
            if hasattr(btn, "setToolTip"):
                btn.setToolTip(reason or p["name"])

    @staticmethod
    def needs_selection(p, action=None):
        return bool(p.get("requires_selection") or p.get("requires", {}).get("selection")
                    or "selection" in (action or {}).get("requires", ()))

    def explain_on_click(self, p, action=None):
        # Runtime prerequisites can be corrected on the map. Broken or disabled
        # installations must still use the plugin manager's recovery controls.
        pid = p["id"]
        return (self.needs_selection(p, action) and self.prefs.enabled(pid)
                and pid not in self.incompatible and pid not in self._failed)

    def reason(self, p, action=None):
        if not self.prefs.enabled(p["id"]):
            return "请先启用插件。"
        if p["id"] in self.incompatible:
            return self.incompatible[p["id"]]
        if p["id"] in self._failed:
            return self._failed[p["id"]]
        needs = {key for key, yes in p.get("requires", {}).items() if yes}
        needs.update((action or {}).get("requires", ()))
        if needs or p.get("requires_selection"):
            if getattr(self.host, "loading", False) or getattr(self.host, "rendering", False):
                return "请等待当前任务完成。"
        if self.needs_selection(p, action):
            return self._selection_error(p)
        if needs.intersection({"map", "world"}) and not getattr(self.host.session, "is_open", False):
            return "请先打开存档。"
        if "map" in needs and self.host.map_view.map_bounds is None:
            return "请先加载区块地图。"

    @staticmethod
    def pinnable(p):
        return p.get("contributes", {}).get("navigation", {}).get("pinnable", True)

    @staticmethod
    def actions(p):
        actions = list(p.get("contributes", {}).get("actions", []))
        if p.get("clip_action"):
            actions.append(dict(id="clip", title=p["clip_action"], location="chunk.sidebar"))
        if p.get("schema_version", 1) == 1 and not actions:
            actions.append(dict(id="more", title=p["name"], location="chunk.more"))
        return actions

    def contributions(self, installed, location):
        if location.startswith("chunk.") and not self.prefs.get("@ui").get("shortcuts", True):
            return
        for p in installed:
            if not self.prefs.enabled(p["id"]):
                continue
            for action in self.actions(p):
                if action["location"] == location and self.prefs.get(p["id"]).get(
                    "action." + action["id"], action.get("default_visible", True)
                ):
                    yield p, action

    def context_menu(self, pos):
        menu = QMenu(self.host)
        self.extend_menu(menu, "chunk.context_menu")
        if not menu.isEmpty():
            menu.exec(pos)
        menu.deleteLater()

    def move_pin(self, pid, offset):
        order = self.prefs.get("@ui").get("order", [])
        pins = [key for key in self.center.plugins if self.prefs.get(key).get("pinned")]
        pins.sort(key=lambda key: order.index(key) if key in order else len(order))
        index = pins.index(pid)
        pins.remove(pid)
        pins.insert(max(0, index + offset), pid)
        self.change("@ui", order=pins)

    def layout_pins(self):
        if not hasattr(self, "center"):
            return
        pins = [p for p in self.center.plugins.values() if self.prefs.enabled(p["id"])
                and self.pinnable(p) and self.prefs.get(p["id"]).get("pinned")]
        if not self.prefs.get("@ui").get("pins", True):
            pins = []
        order = self.prefs.get("@ui").get("order", [])
        pins.sort(key=lambda p: order.index(p["id"]) if p["id"] in order else len(order))
        layout = self.host.module_layout
        header = layout.parentWidget().parentWidget().layout()
        # Exclude the entire navigation strip so existing pins never affect capacity.
        available = self.host.width() - (header.sizeHint().width() - layout.sizeHint().width())
        modules = self.host.module_buttons
        width = max(btn.sizeHint().width() for btn in modules)
        capacity = max(1, (available + 4) // (width + 4) - len(modules))
        slots = min(capacity, len(pins))
        total = len(modules) + slots
        spacing = max(0, min(8, (available - total * width) // (total - 1))) if pins else 8
        if layout.spacing() != spacing:
            layout.setSpacing(spacing)
        key = (slots, width, tuple((p["id"], p["version"]) for p in pins))
        if self.pin_key == key:
            return
        self.pin_key = key
        for btn in self.pin_buttons:
            layout.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self.pin_buttons.clear()
        overflow = len(pins) > capacity
        count = max(0, capacity - int(overflow)) if overflow else len(pins)
        for p in pins[:count]:
            btn = QToolButton()
            btn.setObjectName("moduleButton")
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(icon_for(p))
            btn.setText(btn.fontMetrics().elidedText(p["name"], Qt.TextElideMode.ElideRight, max(56, width - 26)))
            btn.setToolTip(p["name"])
            btn.clicked.connect(lambda checked=False, p=p: self._open_plugin(p))
            layout.insertWidget(layout.count()-2, btn)
            self.pin_buttons.append(btn)
        if overflow:
            btn = QToolButton()
            btn.setObjectName("moduleButton")
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(QIcon(str(RESOURCES / "ui_icons/compass.svg")))
            btn.setText("更多")
            btn.setToolTip(f"更多已固定插件（{len(pins) - count}）")
            btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(btn)
            menu.setMinimumWidth(180)
            for p in pins[count:]:
                menu.addAction(icon_for(p), p["name"], lambda checked=False, p=p: self._open_plugin(p))
            btn.setMenu(menu)
            layout.insertWidget(layout.count()-2, btn)
            self.pin_buttons.append(btn)

    def enter(self, pid):
        if self.active != pid:
            self.notify(self.active, "on_hide")
            if self.active is None:
                self.origin = self.host.center_stack.currentIndex()
            self.active = pid
            self.notify(pid, "on_show")
        self.workspace.setCurrentWidget(self.pages[pid])
        self.host.switch_module(self.host.plugins_index, workspace=True)

    def leave(self):
        pid, self.active = self.active, None
        self.workspace.setCurrentWidget(self.center)
        self.host.side_stack.show()
        if pid:
            self.notify(pid, "on_hide")

    def back(self):
        self.host.switch_module(self.origin)

    def request_selection(self):
        if hasattr(self, "center"):
            self.host.switch_module(1)
        self.host.switch_to_chunk_clip()
