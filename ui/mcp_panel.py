"""Local MCP connection and per-session grants. No permanent permissions."""
from datetime import datetime
from importlib.util import find_spec
import json
from pathlib import Path
import re
import secrets
import sys
from uuid import uuid4

from PySide6.QtCore import QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QRadioButton, QButtonGroup, QDialog,
)

from core.constants import APP_DIR
from core.mcp_contract import SCOPES, WRITE_SCOPES, QUICK_SCOPES, SELECTION_SCOPES, GLOBAL_WRITES, Denied
from ui.mcp_permissions import LABELS, capabilities, PermissionControls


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


def config_text(endpoint, codex, key=""):
    command = launch_command(endpoint)
    if key:
        command["env"] = {"BW_MCP_PAIRING_KEY":key}
    if codex:
        env = command.pop("env",None)
        text = "[mcp_servers.block_workbench]\n" + "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in command.items())
        if env:
            text += f'\n[mcp_servers.block_workbench.env]\nBW_MCP_PAIRING_KEY = "{key}"\n'
        return text
    return json.dumps({"mcpServers": {"block_workbench": command}}, indent=2, ensure_ascii=False)


class MCPPanel(PermissionControls, QFrame):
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
        self.quick = QCheckBox("配对后自动授权与重连")
        self.quick.setChecked(host.settings.mcp_quick_access)
        self.quick.toggled.connect(self.change_quick)
        first.addWidget(self.quick)
        first.addStretch()
        first.addWidget(self.status)
        body.addLayout(first)
        body.addWidget(host._section_note(
            "启用后随工坊启动。自动授权允许读取安全副本概要、地图预览和地图画，在主世界选区内暂存修改，提交仍须人工审核。配置含配对密钥，请勿分享。"))
        commands = QHBoxLayout()
        for label, callback in (("复制 Codex 配置", lambda: self.copy(True)),
                                ("复制 JSON 配置", lambda: self.copy(False)),
                                ("检测环境", self.detect), ("重置配对", self.reset_pairing)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            commands.addWidget(button)
        commands.addStretch()
        self.disconnect = QPushButton("断开并停止服务")
        self.disconnect.clicked.connect(lambda: self.enabled.setChecked(False))
        self.disconnect.setToolTip("断开客户端并停止服务，防止自动重连")
        commands.addWidget(self.disconnect)
        body.addLayout(commands)
        body.addWidget(host._separator())
        title = QLabel("当前存档 · 访问权限")
        title.setObjectName("panelTitle")
        access = QHBoxLayout()
        access.addWidget(title)
        access.addStretch()
        self.select_all = QPushButton("全选")
        self.select_all.setToolTip("勾选当前模式下所有可用权限，包括已启用的插件")
        self.select_all.clicked.connect(lambda:self.select_scopes(True))
        self.clear_all = QPushButton("清空")
        self.clear_all.clicked.connect(lambda:self.select_scopes(False))
        access.addWidget(self.select_all)
        access.addWidget(self.clear_all)
        self.grant = QPushButton("授权当前连接")
        self.grant.setObjectName("primaryButton")
        self.grant.clicked.connect(self.authorize)
        self.revoke = QPushButton("撤销授权")
        self.revoke.clicked.connect(self.bridge.revoke)
        access.addWidget(self.grant)
        access.addWidget(self.revoke)
        body.addLayout(access)
        self.hint = host._section_note("")
        body.addWidget(self.hint)
        modes = QHBoxLayout()
        self.mode = QButtonGroup(self)
        for i, label in enumerate(("只读", "审核写入", "自动写入")):
            radio = QRadioButton(label)
            radio.setChecked(i == 0)
            self.mode.addButton(radio, i)
            modes.addWidget(radio)
        self.mode.idToggled.connect(self.on_mode_toggled)
        self.continuous = QCheckBox("连续暂存，最后统一审核")
        self.continuous.setChecked(True)
        self.continuous.toggled.connect(self.change_permissions)
        modes.addWidget(self.continuous)
        self.area = QLabel()
        modes.addStretch()
        modes.addWidget(self.area)
        body.addLayout(modes)
        body.addWidget(host._section_note(
            "世界修改仅作用于安全副本。本地区块库跨存档保留，不随世界撤销。编辑实体、背包、计分板、常加载区域及世界设置须同时勾选对应读取权限。"
            "向背包添加地图画还需要地图画读取权限。"
            "连续暂存最多 512 步，确认后合并为一次提交。保留最近五次提交，存档有其他修改时无法撤销。"))
        grid = QGridLayout()
        grid.setSpacing(10)
        self.plugin_choices = {}
        self.checks = {}
        for i, (key, label) in enumerate(SCOPES.items()):
            check = QCheckBox(label)
            check.setChecked(key in QUICK_SCOPES)
            check.toggled.connect(self.change_permissions)
            grid.addWidget(check, i // 2, i % 2)
            self.checks[key] = check
        self.notify = QCheckBox("操作完成后弹窗提示")
        self.notify.setChecked(host.settings.mcp_notify)
        self.notify.toggled.connect(self.change_notice)
        self.mode_changed(0)
        grid.addWidget(self.notify, len(SCOPES) // 2, len(SCOPES) % 2)
        body.addLayout(grid)
        plugins = QHBoxLayout()
        self.plugin_button = QPushButton("插件权限")
        self.plugin_button.clicked.connect(self.choose_plugins)
        plugins.addWidget(self.plugin_button)
        self.build_preset = QPushButton("AI 建筑草稿")
        self.build_preset.setToolTip("只选择建筑场地、预览与草稿权限，仍需确认授权。")
        self.build_preset.clicked.connect(self.select_build_draft)
        plugins.addWidget(self.build_preset)
        self.plugin_count = QLabel()
        plugins.addWidget(self.plugin_count)
        plugins.addStretch()
        body.addLayout(plugins)
        self.share_status = host._section_note("")
        self.share_status.setTextFormat(Qt.TextFormat.PlainText)
        self.share_status.setWordWrap(True)
        body.addWidget(self.share_status)
        self.popup = None
        self.bridge.notice.connect(self.show_notice)
        actions = QHBoxLayout()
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
        self.draft_row = QFrame()
        draft_layout = QHBoxLayout(self.draft_row)
        draft_layout.setContentsMargins(0,0,0,0)
        self.draft_status = QLabel()
        draft_layout.addWidget(self.draft_status,1)
        self.draft_buttons = {}
        for key,label in (("resume_edit_session","恢复草稿"),("undo_edit_step","撤销一步"),
                          ("redo_edit_step","重做一步"),("commit_edit_session","审核并提交"),
                          ("discard_edit_session","放弃草稿")):
            button = QPushButton(label)
            if key=="commit_edit_session":
                button.setObjectName("primaryButton")
            button.clicked.connect(lambda checked=False,op=key:self.edit_draft(op))
            draft_layout.addWidget(button)
            self.draft_buttons[key] = button
        body.addWidget(self.draft_row)
        self.draft_preview = QLabel()
        self.draft_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.draft_preview.setMinimumWidth(1)
        self.draft_caption = QLabel("左：暂存前        右：当前草稿（青色为操作范围）")
        self.draft_caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._picture = None
        body.addWidget(self.draft_caption)
        body.addWidget(self.draft_preview)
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
        if hasattr(host.map_view, "selectionChanged"):
            host.map_view.selectionChanged.connect(self.sync)
        self.bridge.audit.connect(self.record)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.sync()
        if host.settings.mcp_enabled:
            self.enabled.setChecked(True)

    def change_quick(self,on):
        self.host.settings.mcp_quick_access = on
        self.host.persist_workspace()
        self.bridge.revoke()
        if on:
            self.bridge.paused = False
            self.bridge.refresh_access()
        self.sync()

    def reset_pairing(self):
        if QMessageBox.question(self,"重置配对","旧配置将失效并断开连接。之后需要重新复制配置，是否继续？",
                                QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        self.enabled.setChecked(False)
        self.host.settings.mcp_pairing_key = ""
        self.host.settings.mcp_endpoint = ""
        self.host.persist_workspace()
        self.record("配对","已重置，请重新复制配置。")

    def on_mode_toggled(self, index, checked):
        if checked:
            self.mode_changed(index)
            self.change_permissions()

    def mode_changed(self, index):
        self.continuous.setEnabled(index!=0)
        selected = self.bridge.tools.has_selection()
        for scope, check in self.checks.items():
            available = (index != 0 or scope not in WRITE_SCOPES) and (selected or scope not in SELECTION_SCOPES)
            check.setEnabled(available)
            if not available and check.isChecked():
                with QSignalBlocker(check):
                    check.setChecked(False)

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

    def edit_draft(self,operation):
        try:
            if operation=="discard_edit_session":
                self.bridge.edits.discard(local=True)
                self.host.sync_status()
            else:
                self.bridge.tools.request(operation,{})
        except Denied as exc:
            QMessageBox.warning(self,"编辑会话",str(exc))

    def endpoint(self):
        settings = self.host.settings
        new_endpoint = not re.fullmatch(r"bw-mcp-[a-f0-9]{32}", settings.mcp_endpoint)
        new_key = not re.fullmatch("[0-9a-f]{64}", settings.mcp_pairing_key)
        if new_endpoint:
            settings.mcp_endpoint = "bw-mcp-" + uuid4().hex
        if new_key:
            settings.mcp_pairing_key = secrets.token_hex(32)
        if new_endpoint or new_key:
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
            endpoint = self.endpoint()
            text = config_text(endpoint, codex, self.host.settings.mcp_pairing_key)
        except ValueError as exc:
            QMessageBox.warning(self, "无法生成配置", str(exc))
            return
        QApplication.clipboard().setText(text)
        self.host.status.showMessage("已复制 MCP 配置，含配对密钥。请仅添加到可信客户端。", 5000)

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
        self.host.settings.mcp_enabled = enabled
        self.host.persist_workspace()

    def record(self, tool, result):
        self.log.appendPlainText(f"{datetime.now():%H:%M:%S}    {tool}    {result}")

    def authorize(self):
        bridge = self.bridge
        scopes = [key for key, cb in self.checks.items() if cb.isEnabled() and cb.isChecked()]
        offline = bridge.client is None
        code, context = bridge.code, bridge.tools.context()
        if not context or not scopes or self.host.content_busy() or (not offline and not code):
            return
        if offline and (not bridge.server.isListening() or not self.quick.isChecked() or self.mode.checkedId()==2):
            return
        permissions = self.selected_plugins()
        for write,read in (*GLOBAL_WRITES.items(),("area_write","areas"),("entity_write","entities")):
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
        if any("prepare" in kinds for kinds in permissions.values()):
            detail += "允许 AI 建筑在后台读取并共享当前选区的冻结场地、保护坐标和建筑需求。不会自动确认或写入。\n"
        if "library_write" in scopes:
            detail += "本地区块库跨存档保留，改动不随世界撤销。存入和载入还需区块剪贴库权限。\n"
        mode = ("read", "review", "auto")[self.mode.checkedId()]
        selection = frozenset(self.host.map_view.selected)
        extra = ""
        if mode != "read" and not {"selection","blocks"} <= set(scopes):
            if set(scopes) & WRITE_SCOPES & SELECTION_SCOPES:
                QMessageBox.warning(self, "无法授权", "选区写入需要同时勾选选区和方块数据。")
                return
            if not GLOBAL_WRITES.keys() & set(scopes):
                mode = "read"
            else:
                mode = "review"
                extra = "只允许已勾选的非选区修改，须人工审核。不会授权区块、方块或生物群系写入。"
        elif mode != "read":
            if not bridge.tools.has_selection() or self.host.dimension != "minecraft:overworld":
                QMessageBox.warning(self, "无法授权", "请先在主世界区块地图上框选写入区域。")
                return
            xs, zs = zip(*selection)
            extra = (f"授权 {len(selection)} 个选中区块，区块 X {min(xs)} 至 {max(xs)}，Z {min(zs)} 至 {max(zs)}。\n"
                     "单笔最多 65536 格等效工作量，累计 262144 格。区块粘贴与删除、地图画、背包、计分板、常加载区域、世界设置、实体和本地区块库修改须审核。\n"
                     "地图画、主背包、计分板和世界设置不受地图选区限制，须人工审核。\n"
                     + ("方块、生物群系、实体、背包、计分板和区块修改将暂存，最终需人工确认。其他操作按原权限处理。"
                        if self.continuous.isChecked() else
                        "其余自动写入将直接修改临时副本，不再逐次审核！" if mode == "auto" else "每次写入前需人工审核。"))
        continuous = self.continuous.isChecked()
        if offline:
            identity = "下一个通过配对密钥验证的客户端将自动获得以下权限。仅限当前存档和选区，可随时撤销。"
        else:
            identity = "已验证配对配置。" if bridge.paired else f"请在客户端调用 get_app_info，核对连接码 {code}。"
        text = (f"{identity}\n"
                f"授权范围：{'、'.join(SCOPES[k] for k in scopes)}？\n"
                "额外权限仅限当前安全副本。配对客户端意外重连时可续用同选区的只读或审核授权。\n" + detail + extra)
        choice = QMessageBox.StandardButton
        if QMessageBox.question(self, "确认 MCP 授权", text, choice.Yes | choice.No, choice.No) != choice.Yes:
            return
        if (bridge.code != code or offline != (bridge.client is None) or bridge.tools.context() != context
                or self.host.content_busy() or selection != self.host.map_view.selected):
            QMessageBox.warning(self, "授权未生效", "连接、存档或选区已变化，请重新确认。")
            return
        try:
            if offline:
                bridge.preauthorize(scopes, mode, permissions, continuous)
            else:
                bridge.tools.authorize(scopes, mode, permissions=permissions, continuous=continuous)
                bridge.automatic = False
                bridge.restored = False
                bridge.preapproved = False
                bridge.paused = False
                bridge.saved = None
                bridge.preapproval = None
        except Denied as exc:
            QMessageBox.warning(self, "无法授权", str(exc))
            return
        with QSignalBlocker(self.mode):
            self.mode.button(("read","review","auto").index(mode)).setChecked(True)
        self.record("已预授权" if offline else "已授权", self.mode.checkedButton().text() + " · " + "、".join(scopes)
                    + (" · " + detail.strip() if detail else ""))
        self.sync()

    def sync_sharing(self, selected):
        tools = self.bridge.tools
        states = tools.plugin_status(tools.catalog()) if tools.plugin_grants else {}
        labels = {
            "workspace_closed":"工作区未打开",
            "no_read_access":"未授权读取",
            "not_shared":"暂无共享，请在插件内发布任务",
            "missing_permissions":"缺少工具所需权限",
            "revision_changed":"存档版本已变化，请重新加载并共享",
            "selection_changed":"选区已变化，请核对场地并重新共享",
        }
        lines = []
        for plugin in sorted(set(selected) | set(tools.plugin_grants),key=lambda p:p.plugin_id):
            info = states.get(plugin.plugin_id)
            title = getattr(plugin,"display_name",plugin.plugin_id)
            if info is None:
                lines.append(f"{title} · 待授权")
                continue
            state = info["state"]
            message = (f"当前存档版本已共享 {info['published_tools']} 个工具"
                       if state=="shared" else labels[state])
            if info["missing_scopes"]:
                message += "（缺少：" + "、".join(SCOPES.get(k,k) for k in info["missing_scopes"]) + "）"
            lines.append(f"{title} · 已授权 · {message}")
        self.share_status.setText("\n".join(lines))
        self.share_status.setVisible(bool(lines))

    def sync(self):
        bridge = self.bridge
        tools = bridge.tools
        tools.check_session()
        bridge.check_preapproval()
        listening = bridge.server.isListening()
        connected = bridge.client is not None
        granted = bool(tools.grant)
        status = "等待连接" if listening else "未启用"
        hint = "启用后会自动生成配对密钥。首次配对请复制完整配置到客户端，重启客户端后生效。"
        if listening and not connected:
            if not tools.session():
                hint = "请先通过安全模式打开一个存档。"
            elif bridge.preapproval:
                status = "已预授权 · 等待配对"
                hint = "下一个通过密钥验证的客户端将获得所选权限。修改权限或切换选区需重新确认。"
            elif not self.quick.isChecked():
                hint = "可提前选择权限。请等待客户端连接后核对连接码并授权。"
            elif self.mode.checkedId() == 2:
                hint = "自动写入须等客户端连接后确认。只读和审核写入可提前授权。"
            elif bridge.saved:
                hint = "等待配对重连以恢复原授权。修改权限将取消恢复。"
            else:
                hint = "选好权限后点击「预授权下次配对」，只对通过配对验证的客户端生效。"
        if connected:
            status = "已恢复授权" if granted and bridge.restored else (
                "已自动授权" if granted and (bridge.automatic or bridge.preapproved) else "已授权" if granted else "待授权")
            status += "    ·    " + ("已配对" if bridge.paired else "未配对 " + bridge.code)
            hint = "修改权限后请点击授权当前连接。" if bridge.paired else "请先核对连接码再授权。"
            if not tools.session():
                hint = "请先通过安全模式打开一个存档。直接写入模式下不可授权。"
            elif granted:
                hint = "更改权限将撤销当前授权。插件和额外权限需手动确认。"
            if not bridge.paired:
                hint += " 未配对时授权仅本次有效。请复制含 BW_MCP_PAIRING_KEY 的完整配置并重启客户端。"
            elif not self.quick.isChecked():
                hint += " 自动授权与重连已关闭。"
        if granted and bridge.automatic:
            with QSignalBlocker(self.mode):
                self.mode.button(int(tools.mode=="review")).setChecked(True)
            for key,check in self.checks.items():
                with QSignalBlocker(check):
                    check.setChecked(key in tools.scopes)
            with QSignalBlocker(self.continuous):
                self.continuous.setChecked(True)
        self.mode_changed(self.mode.checkedId())
        if not tools.has_selection():
            hint += " 当前没有可用选区，已停用依赖选区的权限。"
        loaded = set(tools.plugins())
        self.build_preset.setEnabled(any("prepare" in self.available_kinds(p) for p in loaded))
        self.plugin_choices = {p:self.available_kinds(p).intersection(
            self.plugin_choices.get(p, getattr(p,"defaults",()))) for p in loaded}
        for scope, kind in (("plugins","read"),("plugin_edits","template")):
            if not any(kind in self.available_kinds(p) for p in loaded):
                with QSignalBlocker(self.checks[scope]):
                    self.checks[scope].setChecked(False)
                    self.checks[scope].setEnabled(False)
        count = sum(bool(capabilities(p)) for p in loaded)
        selected = self.selected_plugins()
        summary = f"可配置 {count} 个插件  ·  已选择 {len(selected)} 个"
        self.sync_sharing(selected)
        if tools.jobs.active:
            summary += f"  ·  分析进度 {tools.jobs.active['report']['progress']}%"
        self.plugin_count.setText(summary)
        self.area.setText(f"已选 {len(self.host.map_view.selected)} 个区块")
        draft = bridge.edits.draft
        pending = bool(draft or (tools.session() and bridge.edits.draft_path().is_file()))
        idle = not bridge.job and not bridge.edits.active and not self.host.content_busy()
        self.draft_row.setVisible(pending)
        picture = draft.picture if draft else None
        self.draft_caption.setVisible(picture is not None)
        self.draft_preview.setVisible(picture is not None)
        if picture is not self._picture:
            self._picture = picture
            self.draft_preview.clear()
            if picture is not None:
                self.draft_preview.setPixmap(QPixmap.fromImage(picture).scaledToWidth(
                    540, Qt.TransformationMode.SmoothTransformation))
        self.draft_status.setText(f"草稿 · {draft.cursor} 步 · {len(draft.changes)} 条变更" if draft else
                                  "有未提交的草稿" if tools.can_write() else "有未提交的草稿，请重新授权原选区")
        for key,button in self.draft_buttons.items():
            button.setVisible(key=="discard_edit_session" or (key=="resume_edit_session")== (draft is None))
            button.setEnabled(bool(idle and (key=="discard_edit_session" or tools.can_write() and (
                key=="resume_edit_session" or draft and
                {"undo_edit_step":draft.cursor,"redo_edit_step":len(draft.entries)-draft.cursor,
                 "commit_edit_session":draft.changes}.get(key)))))
        self.undo.setEnabled(bool(bridge.edits.last and idle and not pending))
        self.redo.setEnabled(bool(bridge.edits.future and idle and not pending))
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
        preselect = not connected and self.quick.isChecked()
        self.grant.setText("预授权下次配对" if preselect else "授权当前连接")
        ready = preselect and listening and not bridge.preapproval and self.mode.checkedId() != 2
        self.grant.setEnabled((connected or ready) and not granted and bool(tools.session())
                              and idle and any(c.isEnabled() and c.isChecked() for c in self.checks.values()))
        self.disconnect.setEnabled(listening or connected)
        self.revoke.setEnabled(granted or bridge.saved is not None or bridge.preapproval is not None or any(
            getattr(getattr(p,"build_controller",None),"suspended",None) for p in loaded))
