"""Local MCP connection and per-session grants. No permanent permissions."""
from datetime import datetime
from importlib.util import find_spec
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from core.constants import APP_DIR
from core.mcp_contract import SCOPES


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
        title = QLabel("当前存档 · 只读授权")
        title.setObjectName("panelTitle")
        body.addWidget(title)
        self.hint = host._section_note("")
        body.addWidget(self.hint)
        grid = QGridLayout()
        grid.setSpacing(10)
        self.checks = {}
        for i, (key, label) in enumerate(SCOPES.items()):
            check = QCheckBox(label)
            check.setChecked(key in ("world", "selection"))
            check.toggled.connect(self.bridge.revoke)
            grid.addWidget(check, i // 2, i % 2)
            self.checks[key] = check
        body.addLayout(grid)
        actions = QHBoxLayout()
        self.grant = QPushButton("授权当前连接")
        self.grant.setObjectName("primaryButton")
        self.grant.clicked.connect(self.authorize)
        self.revoke = QPushButton("撤销授权")
        self.revoke.clicked.connect(self.bridge.revoke)
        actions.addWidget(self.grant)
        actions.addWidget(self.revoke)
        actions.addStretch()
        body.addLayout(actions)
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
        text = (f"请在客户端调用 get_app_info，核对连接码 {code}。\n"
                f"允许该客户端读取：{'、'.join(SCOPES[k] for k in scopes)}？\n"
                "授权仅限当前安全副本，切换存档或断开后失效。")
        choice = QMessageBox.StandardButton
        if QMessageBox.question(self, "确认只读授权", text, choice.Yes | choice.No, choice.No) != choice.Yes:
            return
        if bridge.code == code and bridge.tools.session() == session and not self.host.content_busy():
            bridge.tools.authorize(scopes)
            self.record("已授权", "、".join(scopes))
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
        self.status.setText(status)
        self.hint.setText(hint)
        self.grant.setEnabled(connected and not granted and bool(tools.session())
                              and not self.host.content_busy() and any(c.isChecked() for c in self.checks.values()))
        self.disconnect.setEnabled(connected)
        self.revoke.setEnabled(granted)
