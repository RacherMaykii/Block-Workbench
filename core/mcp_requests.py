"""Grant-local GUI queue for typed draft submissions. Never dispatch executable actions."""
import re
from uuid import uuid4

from core.mcp_schema import detached, matches, schema


PENDING_LIMIT = 8
RECEIPT_LIMIT = 32
RESULT_LIMIT = 16 * 1024


class PluginRequests:
    def __init__(self):
        self.request_epoch = 0
        self._pending = {}
        self._receipts = {}
        self._authorized = None

    def register_request(self, name, description, inputs, result, *, requires=()):
        """Register one closed request format. The plugin pulls messages on its own GUI timer."""
        inputs, result = schema(inputs), schema(result)
        if (inputs["type"] != "object" or "snapshot_id" not in inputs["required"]
                or inputs["properties"]["snapshot_id"]["type"] != "string"
                or result["type"] != "object"):
            raise ValueError("插件请求须含 snapshot_id 字符串，回复须为对象。")
        return self._define(name, description, "request", inputs, requires, result=result)

    def publish_request(self, name, snapshot_id):
        key = self.prefix + name
        marker = self.context()
        definition, previous, sid = self.entries[key]
        if (not marker or self.extensions[key]["kind"] != "request"
                or not isinstance(snapshot_id, str) or not re.fullmatch("[a-zA-Z0-9_.-]{1,96}",snapshot_id)
                or not matches(snapshot_id,definition["inputSchema"]["properties"]["snapshot_id"])):
            raise ValueError("请求工具需绑定有效的安全副本和快照。")
        if (marker,snapshot_id) != (previous,sid):
            self._drop_pending(key)
            self._publish(key,snapshot_id,marker)

    def _drop_pending(self, key):
        for ticket, record in tuple(self._pending.items()):
            if record["tool"] == key:
                self._pending.pop(ticket)

    def clear_requests(self):
        """Also discard completed acknowledgments and invalidate partial uploads."""
        self.request_epoch += 1
        self._pending.clear()
        self._receipts.clear()

    def _enqueue(self, key, args):
        from core.mcp_contract import Denied, REQUEST_LIMIT
        _,marker,sid = self.entries[key]
        if not self._authorized or not self._authorized() or marker != self.context() or sid != args["snapshot_id"]:
            raise Denied("请求授权或快照已失效。")
        if len(self._pending) >= PENDING_LIMIT:
            raise Denied("插件请求队列已满，请等待处理后重试。")
        try:
            data = detached(args,REQUEST_LIMIT)
        except ValueError:
            raise Denied("插件请求过大或编码无效。") from None
        ticket = uuid4().hex
        self._pending[ticket] = dict(tool=key,context=marker,generation=self.generations[key],
                                     args=data,status="queued")
        return dict(ticket=ticket,status="queued")

    def request_current(self, ticket):
        record = self._pending.get(ticket)
        if not record:
            return False
        if (self._authorized and self._authorized() and record["context"] == self.context()
                and self.generations.get(record["tool"]) is record["generation"]):
            return True
        self._pending.pop(ticket,None)
        return False

    def take_request(self, name):
        key = self.prefix + name
        for ticket, record in tuple(self._pending.items()):
            if record["tool"] == key and record["status"] == "queued" and self.request_current(ticket):
                record["status"] = "processing"
                return ticket, record.pop("args")
        return None

    def _finish(self, ticket, status, **details):
        record = self._pending.pop(ticket)
        report = dict(ticket=ticket,tool=record["tool"],status=status,**details)
        self._receipts[ticket] = (record["context"],report)
        if len(self._receipts) > RECEIPT_LIMIT:
            self._receipts.pop(next(iter(self._receipts)))
        return detached(report)

    def reply_request(self, ticket, result):
        if not self.request_current(ticket):
            return False
        record = self._pending[ticket]
        if record["status"] != "processing" or not matches(result,self.extensions[record["tool"]]["result"]):
            raise ValueError("请求未领取或回复结构无效。")
        self._finish(ticket,"completed",result=detached(result,RESULT_LIMIT))
        return True

    def reject_request(self, ticket, code):
        if not self.request_current(ticket):
            return False
        if not isinstance(code,str) or not re.fullmatch("[a-z][a-z0-9_]{0,63}",code):
            raise ValueError("请使用简短的插件错误码。")
        self._finish(ticket,"rejected",code=code)
        return True

    def _control_request(self, ticket, cancel):
        from core.mcp_contract import Denied
        if self.request_current(ticket):
            if cancel:
                return self._finish(ticket,"cancelled")
            record = self._pending[ticket]
            return dict(ticket=ticket,tool=record["tool"],status=record["status"])
        if ticket in self._receipts:
            context, report = self._receipts[ticket]
            if context == self.context() and self._authorized and self._authorized():
                if cancel:
                    raise Denied("请求已结束。")
                return detached(report)
        return None
