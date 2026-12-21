"""Local MCP connection and per-session grants. No permanent permissions."""
from datetime import datetime
from importlib.util import find_spec
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QRadioButton, QButtonGroup, QDialog,
)

from core.constants import APP_DIR
from core.mcp_contract import SCOPES, WRITE_SCOPES, Denied
from ui.mcp_permissions import LABELS, choose


def launch_command(endpoint):
    if getattr(sys, "frozen", False):
        program = Path(sys.executable).parent / "tools" / "BlockWorkbenchMCP.exe"
        if not program.is_file():
            raise ValueError("未安装 tools/BlockWorkbenchMCP.exe，请安装 MCP 组件。")
        args = []
    else:
        program = Path(sys.executable)
        if program.name.lower() == "pythonw.exe":
            program = program.with_name("python.exe")
        if not find_spec("mcp"):
            raise ValueError("当前 Python 环境缺少 MCP SDK，请安装 requirements-mcp.txt。")
        args = [str(APP_DIR / "mcp_server.py")]
    return {"command": str(program), "args": [*args, "--endpoint", endpoint]}


def config_text(endpoint, codex):
    command = launch_command(endpoint)
    if codex:
        return "[mcp_servers.block_workbench]\n" + "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in command.items())
    return json.dumps({"mcpServers": {"block_workbench": command}}, indent=2, ensure_ascii=False)


class MCPPanel(QFrame):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.bridge = host.mcp_bridge
        self.setObjectName("settingsBody")
        body = QVBoxLayout(self)
        body.setContentsMargins(18, 18, 18, 18)
        body.setSpacing(12)
        self.enabled = QCheckBox("启用本机 MCP 服务")
        self.status = QLabel()
        self.status.setObjectName("mutedText")
        first = QHBoxLayout()
        first.addWidget(self.enabled)
        first.addStretch()
        first.addWidget(self.status)
        body.addLayout(first)
        body.addWidget(host._section_note(
            "仅允许一个本机客户端。客户端可将查询结果发送给模型，请只连接可信客户端。退出程序后服务关闭。"))
        commands = QHBoxLayout()
        for label, callback in (("复制 Codex 配置", lambda: self.copy(True)),
                                ("复制 JSON 配置", lambda: self.copy(False)),
                                ("检测环境", self.detect)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            commands.addWidget(button)
        commands.addStretch()
        self.disconnect = QPushButton("断开连接")
        self.disconnect.clicked.connect(self.bridge.disconnect_client)
        commands.addWidget(self.disconnect)
        body.addLayout(commands)
        body.addWidget(host._separator())
        title = QLabel("当前存档 · 访问权限")
        title.setObjectName("panelTitle")
        body.addWidget(title)
        self.hint = host._section_note("")
        body.addWidget(self.hint)
        modes = QHBoxLayout()
        self.mode = QButtonGroup(self)
        for i, label in enumerate(("只读", "审核写入", "自动写入")):
            radio = QRadioButton(label)
            radio.setChecked(i == 0)
            self.mode.addButton(radio, i)
            modes.addWidget(radio)
        self.mode.idClicked.connect(self.bridge.revoke)
        self.area = QLabel()
        modes.addStretch()
        modes.addWidget(self.area)
        body.addLayout(modes)
        body.addWidget(host._section_note(
            "世界修改仅作用于安全副本。本地区块库跨存档保留，不随世界撤销。编辑实体、背包、计分板、常加载区域及世界设置须同时勾选对应读取权限。"
            "向背包添加地图画还需要地图画读取权限。"
            "保留最近五步，存档有其他修改时无法撤销。"))
        grid = QGridLayout()
        grid.setSpacing(10)
        self.plugin_choices = {}
        self.checks = {}
        for i, (key, label) in enumerate(SCOPES.items()):
            check = QCheckBox(label)
            check.setChecked(key not in WRITE_SCOPES and key not in ("plugins","players","scores","areas","entities","library_read"))
            check.toggled.connect(self.bridge.revoke)
            grid.addWidget(check, i // 2, i % 2)
            self.checks[key] = check
        self.notify = QCheckBox("操作完成后弹窗提示")
        self.notify.setChecked(host.settings.mcp_notify)
        self.notify.toggled.connect(self.change_notice)
        self.mode_changed(0)
        self.mode.idClicked.connect(self.mode_changed)
        grid.addWidget(self.notify, len(SCOPES) // 2, len(SCOPES) % 2)
        body.addLayout(grid)
        plugins = QHBoxLayout()
        self.plugin_button = QPushButton("插件权限")
        self.plugin_button.clicked.connect(self.choose_plugins)
        plugins.addWidget(self.plugin_button)
        self.plugin_count = QLabel()
        plugins.addWidget(self.plugin_count)
        plugins.addStretch()
        body.addLayout(plugins)
        self.popup = None
        self.bridge.notice.connect(self.show_notice)
        actions = QHBoxLayout()
        self.grant = QPushButton("授权当前连接")
        self.grant.setObjectName("primaryButton")
        self.grant.clicked.connect(self.authorize)
        self.revoke = QPushButton("撤销授权")
        self.revoke.clicked.connect(self.bridge.revoke)
        actions.addWidget(self.grant)
        actions.addWidget(self.revoke)
        self.undo = QPushButton("撤销上次写入")
        self.undo.clicked.connect(lambda: self.undo_last(False))
        actions.addWidget(self.undo)
        self.redo = QPushButton("重做")
        self.redo.clicked.connect(lambda: self.undo_last(True))
        actions.addWidget(self.redo)
        self.cancel = QPushButton("取消任务")
        self.cancel.clicked.connect(self.cancel_task)
        actions.addWidget(self.cancel)
        actions.addStretch()
        body.addLayout(actions)
        self.clipboard_row = QFrame()
        clips = QHBoxLayout(self.clipboard_row)
        clips.setContentsMargins(0,0,0,0)
        clips.addWidget(QLabel("本次授权的区块包"))
        self.packages = QComboBox()
        clips.addWidget(self.packages, 1)
        self.store = QPushButton("存入区块库")
        self.store.clicked.connect(self.save_package)
        clips.addWidget(self.store)
        body.addWidget(self.clipboard_row)
        self.package_names = []
        body.addWidget(host._separator())
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(200)
        self.log.setMinimumHeight(108)
        self.log.setPlaceholderText("暂无调用记录")
        heading = QHBoxLayout()
        label = QLabel("本次运行记录")
        label.setObjectName("panelTitle")
        heading.addWidget(label)
        heading.addStretch()
        clear = QPushButton("清空记录")
        clear.clicked.connect(self.log.clear)
        heading.addWidget(clear)
        body.addLayout(heading)
        body.addWidget(self.log, 1)
        self.enabled.toggled.connect(self.toggle)
        self.bridge.changed.connect(self.sync)
        self.bridge.audit.connect(self.record)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.sync()

    def choose_plugins(self):
        choices = choose(self, self.plugin_choices)
        if choices is not None:
            self.plugin_choices = choices
            self.checks["plugins"].setChecked(any("read" in v for v in choices.values()))
            self.checks["plugin_edits"].setChecked(any("template" in v for v in choices.values()))
            self.bridge.revoke()

    def selected_plugins(self):
        selected = {}
        for plugin in self.bridge.tools.plugins():
            kinds = set(self.plugin_choices.get(plugin, ()))
            if not self.checks["plugins"].isChecked():
                kinds -= {"read","image","task","request"}
            if not self.checks["plugin_edits"].isChecked() or not self.mode.checkedId():
                kinds.discard("template")
            if kinds:
                selected[plugin] = kinds
        return selected

    def mode_changed(self, index):
        if index == 0:
            for kinds in self.plugin_choices.values():
                kinds.discard("template")
        for scope in WRITE_SCOPES:
            self.checks[scope].setEnabled(index != 0)
            if index == 0:
                self.checks[scope].setChecked(False)

    def change_notice(self, checked):
        self.host.settings.mcp_notify = checked
        self.host.persist_workspace()
        if self.popup:
            self.popup.close()

    def show_notice(self, message):
        if not self.notify.isChecked():
            return
        if not self.popup:
            self.popup = QDialog(self.host)
            self.popup.setWindowTitle("MCP · 操作结果")
            self.popup.resize(465, 195)
            layout = QVBoxLayout(self.popup)
            self.results = QPlainTextEdit()
            self.results.setReadOnly(True)
            self.results.setMaximumBlockCount(20)
            layout.addWidget(self.results)
            mute = QCheckBox("不再弹出操作结果")
            mute.toggled.connect(lambda on: self.notify.setChecked(not on))
            layout.addWidget(mute)
            self.popup.finished.connect(self.popup_closed)
            self.popup.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
            self.popup.show()
        self.results.appendPlainText(f"{datetime.now():%H:%M:%S}  {message}")

    def popup_closed(self):
        self.popup = None

    def save_package(self):
        from core.mcp_operations import store_package
        edits = self.bridge.edits
        item = edits.library.get(self.packages.currentData())
        if not item or edits.active or self.bridge.job or not edits._available():
            return
        yes = QMessageBox.StandardButton.Yes
        w,d = item["size"]
        answer = QMessageBox.question(self, "存入本地区块库",
            f"将选中的 {w} × {d} 区块包新增到本地区块库？断开连接后仍会保留。",
            yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if (answer != yes or edits.library.get(item["package_id"]) is not item
                or edits.active or self.bridge.job or not edits._available()):
            return

        def done():
            error = edits.end_job()
            if not error:
                self.host.refresh_library()
            self.record("区块库", error or "已存入本地区块库")
            self.host.status.showMessage(error or "已存入本地区块库",5000)
            self.sync()

        edits.run_job(lambda:store_package(item), done, "正在存入本地区块库")

    def cancel_task(self):
        try:
            jobs = self.bridge.tools.jobs
            if jobs.active:
                jobs.control("cancel_plugin_task", {"task_id":jobs.active["report"]["task_id"]})
            else:
                self.bridge.edits.cancel_task()
        except Denied as exc:
            self.host.status.showMessage(str(exc),3000)

    def undo_last(self, redo=False):
        edits = self.bridge.edits
        stack = edits.future if redo else edits.past
        if stack:
            try:
                edits.start("redo_patch" if redo else "undo_patch", {"patch_id": stack[-1].token}, local=True)
            except Denied as exc:
                QMessageBox.warning(self, "无法撤销", str(exc))

    def endpoint(self):
        settings = self.host.settings
        if not re.fullmatch(r"bw-mcp-[a-f0-9]{32}", settings.mcp_endpoint):
            settings.mcp_endpoint = "bw-mcp-" + uuid4().hex
            self.host.persist_workspace()
        return settings.mcp_endpoint

    def detect(self):
        try:
            command = launch_command(self.endpoint())
        except ValueError as exc:
            QMessageBox.warning(self, "MCP 环境", str(exc))
            return
        QMessageBox.information(self, "MCP 环境", f"启动程序：{command['command']}\n{self.status.text()}")

    def copy(self, codex):
        try:
            text = config_text(self.endpoint(), codex)
        except ValueError as exc:
            QMessageBox.warning(self, "无法生成配置", str(exc))
            return
        QApplication.clipboard().setText(text)
        self.host.status.showMessage("已复制 MCP 配置。请在客户端中添加并连接。", 5000)

    def toggle(self, enabled):
        if enabled:
            try:
                self.bridge.start(self.endpoint())
            except OSError as exc:
                self.enabled.setChecked(False)
                QMessageBox.warning(self, "启动失败", str(exc))
                return
            self.timer.start(1000)
        else:
            self.timer.stop()
            self.bridge.stop()

    def record(self, tool, result):
        self.log.appendPlainText(f"{datetime.now():%H:%M:%S}    {tool}    {result}")

    def authorize(self):
        bridge = self.bridge
        scopes = [key for key, cb in self.checks.items() if cb.isChecked()]
        code, session = bridge.code, bridge.tools.session()
        if not code or not session or not scopes or self.host.content_busy():
            return
        permissions = self.selected_plugins()
        for write,read in (("inventory_write","players"),("score_write","scores"),("area_write","areas"),
                           ("entity_write","entities"),("library_write","library_read"),
                           ("level_write","world"),("art_write","art_read")):
            if write in scopes and read not in scopes:
                QMessageBox.warning(self,"缺少读取权限",f"请同时勾选「{SCOPES[read]}」。")
                return
        for key, kind in (("plugins","read"),("plugin_edits","template")):
            if key in scopes and not any(kind in v for v in permissions.values()):
                QMessageBox.warning(self,"未选择插件","请先在「插件权限」中选择要授权的插件和功能。")
                return
        detail = "".join(p.plugin_id + "：" + "、".join(LABELS[k] for k in LABELS if k in v) + "\n"
                         for p,v in permissions.items())
        if any("request" in kinds for kinds in permissions.values()):
            detail += "允许客户端向指定插件提交草稿、修订和交付信息。该权限不含确认、导出或写回。\n"
        if "library_write" in scopes:
            detail += "本地区块库跨存档保留，改动不随世界撤销。存入和载入还需区块剪贴库权限。\n"
        mode = ("read", "review", "auto")[self.mode.checkedId()]
        selection = frozenset(self.host.map_view.selected)
        extra = ""
        if mode != "read":
            if not selection or self.host.dimension != "minecraft:overworld":
                QMessageBox.warning(self, "无法授权", "请先在主世界区块地图上框选写入区域。")
                return
            xs, zs = zip(*selection)
            extra = (f"授权 {len(selection)} 个选中区块，区块 X {min(xs)} 至 {max(xs)}，Z {min(zs)} 至 {max(zs)}。\n"
                     "单笔最多 65536 格等效工作量，累计 262144 格。区块粘贴与删除、地图画、背包、计分板、常加载区域、世界设置、实体和本地区块库修改须审核。\n"
                     "地图画、主背包、计分板和世界设置不受地图选区限制，均须逐次审核。\n"
                     + ("其余自动写入将直接修改临时副本，不再逐次审核！" if mode == "auto" else "每次写入前需人工审核。"))
        text = (f"请在客户端调用 get_app_info，核对连接码 {code}。\n"
                f"授权范围：{'、'.join(SCOPES[k] for k in scopes)}？\n"
                "授权仅限当前安全副本，切换存档或断开后失效。\n" + detail + extra)
        choice = QMessageBox.StandardButton
        if QMessageBox.question(self, "确认 MCP 授权", text, choice.Yes | choice.No, choice.No) != choice.Yes:
            return
        if bridge.code == code and bridge.tools.session() == session and not self.host.content_busy():
            if selection != self.host.map_view.selected:
                return
            try:
                bridge.tools.authorize(scopes, mode, permissions=permissions)
            except Denied as exc:
                QMessageBox.warning(self, "无法授权", str(exc))
                return
            self.record("已授权", self.mode.checkedButton().text() + " · " + "、".join(scopes)
                        + (" · " + detail.strip() if detail else ""))
            self.sync()

    def sync(self):
        bridge = self.bridge
        tools = bridge.tools
        tools.check_session()
        listening = bridge.server.isListening()
        connected = bridge.client is not None
        granted = bool(tools.grant)
        status = "等待连接" if listening else "未启用"
        hint = "连接后请核对连接码。更改权限会撤销当前授权。"
        if connected:
            status = ("已授权" if granted else "待授权") + "    ·    " + bridge.code
            if not tools.session():
                hint = "请先通过安全模式打开一个存档。直接写入模式下不可授权。"
            elif granted:
                hint = "切换存档、修改权限或断开连接将自动撤销授权。"
        if not connected and self.mode.checkedId() != 0:
            self.mode.button(0).setChecked(True)
            self.mode_changed(0)
        for button in self.mode.buttons():
            button.setEnabled(connected)
        loaded = set(tools.plugins())
        self.plugin_choices = {p:v for p,v in self.plugin_choices.items() if p in loaded}
        summary = f"已选择 {len(self.selected_plugins())} 个插件"
        if tools.jobs.active:
            summary += f"  ·  分析进度 {tools.jobs.active['report']['progress']}%"
        self.plugin_count.setText(summary)
        self.area.setText(f"已选 {len(self.host.map_view.selected)} 个区块")
        self.undo.setEnabled(bool(bridge.edits.last and not bridge.edits.active and not self.host.content_busy()))
        self.redo.setEnabled(bool(bridge.edits.future and not bridge.edits.active and not self.host.content_busy()))
        self.cancel.setEnabled(bool(tools.jobs.active or (bridge.edits.active and not bridge.edits.applying)))
        names = [(i["title"],i["package_id"]) for i in bridge.edits.library.values()]
        if names != self.package_names:
            self.package_names = names
            self.packages.clear()
            for title, key in names:
                self.packages.addItem(title,key)
            self.packages.setCurrentIndex(len(names)-1)
        self.clipboard_row.setVisible(bool(names))
        self.store.setEnabled(not bridge.job and not bridge.edits.active and not self.host.content_busy())
        self.status.setText(status)
        self.hint.setText(hint)
        self.grant.setEnabled(connected and not granted and bool(tools.session())
                              and not self.host.content_busy() and any(c.isChecked() for c in self.checks.values()))
        self.disconnect.setEnabled(connected)
        self.revoke.setEnabled(granted)
