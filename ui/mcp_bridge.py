"""Single local client, one in-flight request, no network listener."""
import json
import re
import secrets
from dataclasses import dataclass
from time import monotonic

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal
from PySide6.QtNetwork import QLocalServer

from core.mcp_contract import Denied, REQUEST_LIMIT, RESPONSE_LIMIT, QUICK_SCOPES, SELECTION_SCOPES, pairing_proof
from ui.mcp_tools import ReadTools
from ui.mcp_edits import Edits


@dataclass(frozen=True)
class _Preapproval:
    context: tuple
    selection: frozenset
    scopes: frozenset
    mode: str
    permissions: dict
    continuous: bool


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
        self.paired = False
        self.nonce = None
        self.paused = False
        # Keep the grant type separate from how this connection obtained it.
        self.automatic = False
        self.restored = False
        self.saved = None
        self.preapproval = None
        self.preapproved = False

    def preauthorize(self, scopes, mode, permissions, continuous):
        tools = self.tools
        if (self.client is not None or not self.server.isListening() or not tools.session()
                or not tools.host.settings.mcp_quick_access or not scopes or mode not in ("read", "review")):
            raise Denied("预授权需要启用自动配对、打开安全副本并选择只读或审核写入。")
        if mode == "review" and tools.host.dimension != "minecraft:overworld":
            raise Denied("仅支持主世界安全副本写入。")
        request = _Preapproval(tools.context(), frozenset(tools.host.map_view.selected), frozenset(scopes),
                               mode, {p:frozenset(v) for p,v in permissions.items()}, continuous)
        if not self._matches(request):
            raise Denied("存档、选区或插件已变化，请重新确认。")
        self.saved = None
        self.preapproval = request
        self.paused = False
        self.changed.emit()

    def _matches(self, request):
        tools = self.tools
        return (tools.context() == request.context and tools.host.map_view.selected == request.selection
                and request.permissions.keys() <= set(tools.plugins())
                and tools.selection_permits(request.scopes, request.permissions))

    def check_preapproval(self):
        if self.preapproval and not self._matches(self.preapproval):
            self.preapproval = None
            # Do not substitute the broader default grant after a context change.
            self.paused = True
            self.audit.emit("预授权", "存档、选区或插件已变化，请重新确认。")

    def pairing(self, msg):
        key = getattr(self.tools.host.settings, "mcp_pairing_key", "")
        if not re.fullmatch("[0-9a-f]{64}",key) or self.paired or self.tools.grant:
            raise Denied("请重新复制配对配置。")
        if msg["op"]=="challenge":
            self.nonce = secrets.token_hex(32)
            return {"nonce":self.nonce,"proof":pairing_proof(key,self.nonce,"host")}
        nonce,self.nonce = self.nonce,None
        proof = msg.get("proof")
        if not nonce or not isinstance(proof,str) or not secrets.compare_digest(
                pairing_proof(key,nonce,"client"),proof):
            raise Denied("配对失败。")
        self.paired = True
        self.audit.emit("连接","已验证配对配置")
        self.changed.emit()
        return {"paired":True}

    def refresh_access(self):
        tools = self.tools
        host = tools.host
        self.check_preapproval()
        if not tools.check_session():
            self.automatic = self.restored = self.preapproved = False
            self.changed.emit()
        if (not self.paired or self.paused or not host.settings.mcp_quick_access
                or self.job or self.edits.active or host.content_busy() or host.rendering or not tools.session()):
            return
        if self.preapproval:
            request, self.preapproval = self.preapproval, None
            try:
                tools.authorize(request.scopes, request.mode, permissions=request.permissions,
                                continuous=request.continuous)
            except Denied:
                self.paused = True
                self.changed.emit()
                raise
            self.preapproved = True
            self.audit.emit("授权", "已对配对客户端应用预授权")
            self.changed.emit()
            return
        if self.saved:
            context,allowed,mode,scopes,permissions,continuous,spent,draft,automatic = self.saved
            self.saved = None
            if (tools.context()==context and allowed==host.map_view.selected and
                    permissions.keys()<=set(tools.plugins()) and tools.selection_permits(scopes,permissions)):
                tools.authorize(scopes,mode,permissions=permissions,continuous=continuous)
                tools.spent = spent
                if draft and draft.path.is_file():
                    self.edits.draft = draft
                self.automatic = automatic
                self.restored = True
                self.audit.emit("授权","已恢复同一安全副本的授权")
                self.changed.emit()
                return
        if tools.grant and not self.automatic:
            return
        review = host.dimension=="minecraft:overworld" and tools.has_selection()
        mode = "review" if review else "read"
        scopes = QUICK_SCOPES if tools.has_selection() else QUICK_SCOPES - SELECTION_SCOPES
        if tools.grant and tools.mode==mode and tools.scopes - {"write"} == scopes:
            return
        tools.authorize(scopes,mode,permissions={},continuous=True)
        self.automatic = True
        self.preapproved = False
        self.restored = False
        self.audit.emit("自动授权","基础读取与选区暂存" if review else "基础读取")
        self.changed.emit()

    def analysis_finished(self, name, status):
        label = {"failed":"分析失败","completed":"分析完成","cancelled":"已取消"}[status]
        self.audit.emit(name,label)
        self.notice.emit(name + " · " + label)
        self.changed.emit()

    def start(self, name):
        if not self.server.listen(name):
            raise OSError("无法启动本机管道，请检查是否已有同一实例运行。")
        self.paused = False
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
            self.disconnect_client(unexpected=True)

    def disconnect_client(self, *, unexpected=False):
        self.deadline.stop()
        tools = self.tools
        if not unexpected:
            self.saved = None
            self.preapproval = None
        elif (self.paired and not self.paused and tools.grant and tools.mode!="auto"
              and tools.host.settings.mcp_quick_access and tools.check_session()
              and not self.edits.active and not self.job):
            self.saved = (tools.context(),frozenset(tools.host.map_view.selected),tools.mode,tools.scopes,
                          dict(tools.plugin_grants),tools.continuous,tools.spent,self.edits.draft,self.automatic)
        self.paired = self.automatic = self.restored = self.preapproved = False
        self.nonce = None
        self.tools.revoke(unexpected=unexpected)
        self.pending = False
        sock, self.client = self.client, None
        self.code = ""
        if sock is not None:
            sock.abort()
            sock.deleteLater()
            self.audit.emit("连接", "已断开")
        self.changed.emit()

    def reset_world(self):
        self.saved = None
        self.preapproval = None
        self.automatic = self.restored = self.preapproved = False
        self.tools.revoke()
        self.edits.reset()
        for plugin in self.tools.plugins():
            plugin.clear_data()
        self.changed.emit()

    def revoke(self, *, keep_suspended=False):
        self.paused = True
        self.saved = None
        self.preapproval = None
        self.automatic = self.restored = self.preapproved = False
        if self.tools.grant:
            self.audit.emit("授权", "已撤销")
        self.tools.revoke(keep_suspended=keep_suspended)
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
            if msg.get("op") in ("challenge","pair"):
                self.reply("",self.pairing(msg))
                return
            self.refresh_access()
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
                    wait = max(1, int((self.next_read - monotonic()) * 1000) + 1)
                    self.reply(name, {"status":"rate_limited","retry_after_ms":wait})
                    return
                self.next_read = monotonic() + 1
                operation, check = result
                epoch = self.tools.epoch
                self.job = _Sample(self, operation)
                self.job.finished.connect(lambda: self.complete(sock, epoch, name, check), Qt.ConnectionType.QueuedConnection)
                self.job.start()
                return
            if name == "get_app_info":
                result["connection_code"] = self.code
                result["paired"] = self.paired
                result["auto_authorized"] = result["authorized"] and (self.automatic or self.restored or self.preapproved)
                result["preauthorized"] = result["authorized"] and self.preapproved
                result["authorization_restored"] = result["authorized"] and self.restored
                result["quick_access_enabled"] = self.tools.host.settings.mcp_quick_access
                if not self.paired:
                    result["pairing_hint"] = "使用含 BW_MCP_PAIRING_KEY 的完整配置重启客户端；未配对时手动授权仅本次有效。"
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
            if error or name not in ("get_plugin_task", "list_plugin_tasks", "get_plugin_request","list_plugin_tools"):
                self.audit.emit(name, error or "成功")
            if name not in ("get_app_info", "get_capabilities", "get_patch_status", "preview_patch", "get_request_status",
                             "get_edit_session", "preview_edit_session", "get_plugin_task", "list_plugin_tasks",
                             "cancel_plugin_task", "get_plugin_request", "cancel_plugin_request","list_plugin_tools"):
                if error:
                    self.notice.emit(f"{name} · {error}")
                elif (name not in {"read_signs","read_item_frames","get_map_art_batch",
                                   "read_plugin_data","get_plugin_image","scene_slice","scene_preflight",
                                   "scene_protections","scene_materials","get_build_status"} and not name.startswith("plugin.")
                      and "patch_id" not in value and "task_id" not in value and "ticket" not in value):
                    label = {"get_selection": "读取选区", "get_world_info": "读取存档概要",
                             "get_map_preview": "读取地图预览", "read_region": "读取区域方块",
                             "get_block": "查询方块", "get_block_statistics": "统计方块"}.get(name, name)
                    self.notice.emit(label + " · 已完成")
        if self.client is not None:
            self.client.write(payload + b"\n")
