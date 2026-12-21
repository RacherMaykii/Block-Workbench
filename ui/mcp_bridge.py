"""Single local client, one in-flight request, no network listener."""
import json
import secrets
from time import monotonic

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtNetwork import QLocalServer

from core.mcp_contract import Denied, REQUEST_LIMIT, RESPONSE_LIMIT
from ui.mcp_tools import ReadTools
from ui.mcp_edits import Edits


class _Sample(QThread):
    def __init__(self, parent, operation):
        super().__init__(parent)
        self.operation = operation
        self.result = None

    def run(self):
        try:
            self.result = self.operation()
        except Exception:
            # Backend exceptions may include local paths or record contents.
            self.result = None


class LocalBridge(QObject):
    changed = Signal()
    audit = Signal(str, str)
    notice = Signal(str)

    def __init__(self, host):
        super().__init__(host)
        self.tools = ReadTools(host)
        self.edits = self.tools.edits = Edits(self)
        self.tools.jobs.notify = self.analysis_finished
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self.accept)
        self.client = None
        self.code = ""
        self.job = None
        self.pending = False
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(self.disconnect_client)
        self.next_read = 0

    def analysis_finished(self, name, status):
        label = {"failed":"分析失败","completed":"分析完成","cancelled":"已取消"}[status]
        self.audit.emit(name,label)
        self.notice.emit(name + " · " + label)
        self.changed.emit()

    def start(self, name):
        if not self.server.listen(name):
            raise OSError("无法启动本机管道，请检查是否已有同一实例运行。")
        self.audit.emit("服务", "已启动")
        self.changed.emit()

    def stop(self):
        self.server.close()
        self.disconnect_client()
        self.audit.emit("服务", "已关闭")
        self.changed.emit()

    def accept(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            if self.client is not None:
                sock.abort()
                sock.deleteLater()
                continue
            self.client = sock
            self.code = secrets.token_hex(3).upper()
            sock.setReadBufferSize(REQUEST_LIMIT + 1)
            sock.disconnected.connect(lambda s=sock: self.disconnected(s))
            sock.readyRead.connect(lambda s=sock: self.receive(s))
            self.audit.emit("连接", "等待授权")
            self.changed.emit()
            self.receive(sock)

    def disconnected(self, sock):
        if sock is self.client:
            self.disconnect_client()

    def disconnect_client(self):
        self.deadline.stop()
        self.tools.revoke()
        self.pending = False
        sock, self.client = self.client, None
        self.code = ""
        if sock is not None:
            sock.abort()
            sock.deleteLater()
            self.audit.emit("连接", "已断开")
        self.changed.emit()

    def reset_world(self):
        self.revoke()
        self.edits.reset()
        for plugin in self.tools.plugins():
            plugin.clear_data()

    def revoke(self):
        if self.tools.grant:
            self.audit.emit("授权", "已撤销")
        self.tools.revoke()
        self.changed.emit()

    def receive(self, sock):
        if sock is not self.client or not sock.bytesAvailable():
            return
        if self.pending or sock.bytesAvailable() > REQUEST_LIMIT or sock.bytesToWrite() > RESPONSE_LIMIT:
            self.disconnect_client()
            return
        if not sock.canReadLine():
            if not self.deadline.isActive():
                self.deadline.start(5000)
            return
        self.deadline.stop()
        self.pending = True
        name = "请求"
        try:
            msg = json.loads(bytes(sock.readLine()))
            if not isinstance(msg, dict) or sock.bytesAvailable():
                raise Denied("请求格式无效。")
            if not self.tools.check_session():
                self.changed.emit()
            if msg.get("op") == "list":
                self.reply("", {"tools": list(self.tools.definitions())})
                return
            key = msg.get("name")
            if msg.get("op") != "call" or not isinstance(key, str) or key not in self.tools.catalog():
                raise Denied("未知工具或未授权。")
            name = key
            if self.job is not None and name not in ("get_patch_status", "preview_patch", "cancel_patch", "list_history",
                    "get_app_info", "get_capabilities", "get_request_status", "get_plugin_request", "cancel_plugin_request"):
                raise Denied("上一次任务尚未结束。")
            result = self.tools.request(name, msg.get("args"))
            if isinstance(result, tuple):
                if monotonic() < self.next_read:
                    raise Denied("方块取样过于频繁，请稍后重试。")
                self.next_read = monotonic() + 1
                operation, check = result
                epoch = self.tools.epoch
                self.job = _Sample(self, operation)
                self.job.finished.connect(lambda: self.complete(sock, epoch, name, check), Qt.ConnectionType.QueuedConnection)
                self.job.start()
                return
            if name == "get_app_info":
                result["connection_code"] = self.code
            self.reply(name, result)
        except Denied as exc:
            self.reply(name, error=str(exc))
        except Exception:
            self.reply(name, error="查询失败，请检查参数、地图范围与会话状态。")

    def complete(self, sock, epoch, name, check):
        job, self.job = self.job, None
        job.deleteLater()
        if self.client is not sock:
            return
        try:
            valid = self.tools.check_session() and epoch == self.tools.epoch and check()
        except Exception:
            valid = False
        if not valid or job.result is None:
            self.reply(name, error="取样失败或授权、选区、世界发生变化。")
        else:
            self.reply(name, job.result)

    def reply(self, name, value=None, error=None):
        self.pending = False
        data = {"error": error} if error else {"result": value}
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        if len(payload) > RESPONSE_LIMIT:
            error = "响应过大，请缩小查询范围。"
            payload = json.dumps({"error": error}).encode()
        if name:
            if error or name not in ("get_plugin_task", "list_plugin_tasks", "get_plugin_request"):
                self.audit.emit(name, error or "成功")
            if name not in ("get_app_info", "get_capabilities", "get_patch_status", "preview_patch", "get_request_status",
                             "get_plugin_task", "list_plugin_tasks", "cancel_plugin_task", "get_plugin_request", "cancel_plugin_request"):
                if error:
                    self.notice.emit(f"{name} · {error}")
                elif "patch_id" not in value and "task_id" not in value and "ticket" not in value:
                    label = {"get_selection": "读取选区", "get_world_info": "读取存档概要",
                             "get_map_preview": "读取地图预览", "read_region": "读取区域方块",
                             "get_block": "查询方块", "get_block_statistics": "统计方块",
                             "list_plugin_tools": "列出插件工具"}.get(name, name)
                    self.notice.emit(label + " · 已完成")
        if self.client is not None:
            self.client.write(payload + b"\n")
