"""GUI-owned authorization, review and history for local MCP edits."""
from threading import Event
from PySide6.QtGui import QPixmap
from core.mcp_operations import parts, image_png
from uuid import uuid4

from PySide6.QtCore import QObject, QThread, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from core import mcp_journal
from core.mcp_contract import Denied, MUTATIONS, HISTORY, ART, CHUNKS, WORLD_WRITES, DISK_ACTIONS, page, validate
from core.mcp_edits import BUDGET, Transaction
from core.plugin_contract import PluginHostAPIError


class _Work(QThread):
    def __init__(self, parent, operation):
        super().__init__(parent)
        self.operation = operation
        self.error = None

    def run(self):
        try:
            self.operation()
        except Denied as exc:
            self.error = str(exc)
        except PluginHostAPIError as exc:
            self.error = "存档校验失败：" + exc.code
        except Exception as exc:
            self.error = f"操作失败（{type(exc).__name__}），请检查可用空间、存档格式和占用情况。"


def describe(tx):
    if tx.rows and "field" in tx.rows[0]:
        return "；".join(detail(row) for row in tx.rows)
    from collections import Counter
    counts = Counter((r["before"],r["after"]) for r in tx.rows if "pos" in r)
    labels = {"paint_biome":"生物群系","paste_chunks":"粘贴区块","delete_chunks":"删除区块"}
    special = [f"地图画 {r['map_id']}" if "map_id" in r else f"{labels[r['kind']]} {r['chunk']}"
               for r in tx.rows if "pos" not in r]
    sample = []
    for (a,b),n in counts.most_common(3):
        if a != b:
            sample.append(f"{a} → {b} × {n}")
            continue
        row = next(r for r in tx.rows if r["before"] == r["after"] == a and "pos" in r)
        before,after = row["before_state"]["states"],row["after_state"]["states"]
        keys = sorted(k for k in before.keys() | after.keys() if before.get(k)!=after.get(k))
        change = "版本变化"
        if keys:
            key = keys[0]
            change = f"{key}: {before.get(key,'无')} → {after.get(key,'无')}"[:100]
        sample.append(f"{a} 属性变化 × {n}（首项 {change}）")
    return f"{len(tx.rows)} 项变更，涉及 {len(tx.chunks)} 个区块。" + "；".join((special+sample)[:4])


def detail(row):
    if "field" in row:
        return f"{row['field']}：{row['before']} → {row['after']}"
    if "map_id" in row:
        return f"地图画 {row['map_id']}：{row['before']} → {row['after']}"
    if "pos" in row:
        return f"{row['pos']}    {row['before_state']} → {row['after_state']}"
    label = {"paint_biome":"生物群系（全部高度）","delete_chunks":"删除区块","paste_chunks":"粘贴区块"}[row["kind"]]
    return f"{label} {row.get('origin',row['chunk'])} {row.get('size','')}    {row['before']} → {row['after']}"


class Edits(QObject):
    def __init__(self, bridge):
        super().__init__(bridge)
        self.bridge = bridge
        self.tools = bridge.tools
        self.host = self.tools.host
        self.past, self.future = [], []
        self.library, self.tasks = {}, {}
        self.requests = {}
        self.picture = None
        self.applying = False
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.tick)
        self.active = self.dialog = None
        self.report = {}
        self.rows = []
        self.stop = Event()
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.reject)

    @property
    def last(self):
        return self.past[-1] if self.past else None

    def cancel(self):
        self.stop.set()
        self.report = {}
        self.rows = []
        self.tasks.clear()
        self.requests.clear()
        self.library.clear()
        self.picture = None
        self.reject()

    def reset(self):
        self.cancel()
        if not self.active:
            for entry in self.past + self.future:
                entry.cleanup()
            self.past.clear()
            self.future.clear()

    def cancel_task(self):
        if not self.active or self.applying:
            raise Denied("任务已完成或正在提交，不可取消。")
        self.stop.set()
        self.reject()

    def request_grant(self):
        return mcp_journal.digest([sorted(self.tools.allowed),
                                   sorted(self.tools.scopes & {"art_read","art_write","chunk_write","players",
                                        "inventory_write","scores","score_write","areas","area_write","level_write","world",
                                        "entities","entity_write"})])

    def request_status(self, request_id, name=None, args=None):
        if not self.tools.can_write():
            raise Denied("需要重新授权。")
        payload = mcp_journal.digest([name, args]) if name else None
        if request_id in self.requests:
            previous, report = self.requests[request_id]
            if payload and previous != payload:
                raise Denied("请求编号已使用，参数不一致。")
            return dict(report, replayed=True)
        record = mcp_journal.lookup(self.host.session_info().world_path, self.tools.grant[0],
                                    request_id, self.request_grant(), payload)
        if record or name:
            return record
        return {"request_id":request_id, "status":"unknown"}

    def status(self, name, args):
        if name == "list_history":
            def entries(stack):
                return [{"patch_id":t.token,"summary":t.summary} for t in reversed(stack)
                        if t.epoch == self.tools.epoch]
            return {"undo":entries(self.past), "redo":entries(self.future), "tasks":list(self.tasks.values()),
                    "remaining":BUDGET-self.tools.spent}
        token = args["patch_id"]
        if token != self.report.get("patch_id"):
            if name == "get_patch_status" and token in self.tasks:
                return dict(self.tasks[token])
            raise Denied("任务不存在，或不属于当前授权。")
        if self.active:
            self.report["progress"] = getattr(self.active,"progress",0)
        if name == "cancel_patch":
            self.cancel_task()
        if name == "preview_patch":
            return dict(page(self.rows, args), **self.report)
        if name == "compare_patch":
            if self.picture is None:
                raise Denied("没有可用的对比图。")
            return dict(self.report,png_base64=image_png(self.picture))
        return dict(self.report)

    def manage(self, name, args):
        if "chunk_write" not in self.tools.scopes:
            raise Denied("未授权区块剪贴库。")
        if name != "list_packages":
            item = self.library.get(args["package_id"])
            if not item:
                raise Denied("区块包不存在。")
            if name == "rename_package":
                item["title"] = args["title"]
            else:
                self.library.pop(item["package_id"])
        return {"packages":[{k:v for k,v in p.items() if k!="records"} for p in self.library.values()]}

    def tick(self):
        if self.active and self.bridge.job:
            progress = getattr(self.active, "progress", 0)
            self.host.progress.setValue(progress)
            if self.report:
                self.report["progress"] = progress

    def _available(self):
        host = self.host
        return not (host.content_busy() or host.rendering or host.more_functions_page.tasks_running()
                    or host.biome_view.has_changes() or host._preview_partial)

    def record_busy(self, action):
        if action in DISK_ACTIONS:
            return QApplication.activeModalWidget() is not None
        if action not in WORLD_WRITES:
            return False
        return bool(QApplication.activeModalWidget() or getattr(self.host,"_level_pending",False)
                    or getattr(self.host,"_area_pending",False) or getattr(self.host,"_score_pending",False))

    def start(self, name, args, *, local=False):
        if self.active or self.bridge.job or not self._available():
            raise Denied("请先完成当前任务、加载完整地图并处理生物群系草稿。")
        tools, host = self.tools, self.host
        self.plugin = None
        operation = name
        if name.startswith("plugin."):
            self.plugin = tools.writer(name)
            template = self.plugin[1]
            args = {"changes": [{"pos": [a+b for a,b in zip(args["origin"], row["pos"])],
                                 "block": row["block"]} for row in template]}
            operation = "submit_patch"
            validate(args, MUTATIONS[operation]["inputSchema"])
        undo = None
        commands, cost = [], 0
        if operation in DISK_ACTIONS:
            if operation not in tools.catalog():
                raise Denied("未授权本地区块库操作。")
            region = {}
        elif operation in HISTORY:
            stack = self.past if operation=="undo_patch" else self.future
            undo = stack[-1] if stack else None
            if not undo or args["patch_id"] != undo.token or (not local and undo.epoch != tools.epoch):
                raise Denied("历史操作编号不匹配或超出当前授权。")
            region = undo.region
            if not local and not undo.chunks <= tools.allowed:
                raise Denied("历史范围超出授权。")
        else:
            commands, cost = parts(operation,args,tools.allowed,tools.scopes,self.library)
            if operation=="copy_chunks" and len(self.library)>=8:
                raise Denied("会话剪贴库最多保留 8 个包。")
            region = commands[0][2] if len(commands)==1 else {"steps":len(commands)}
            if tools.spent + cost > BUDGET:
                raise Denied("本次授权剩余额度不足。")
        if not local and not tools.can_write():
            raise Denied("选区或授权已变更，请重新授权。")
        marker = tools.context()
        if not marker or marker[0][1] != "minecraft:overworld":
            raise Denied("仅支持主世界安全副本。")
        self.local = local
        self.marker = marker
        self.stop = Event()
        self.name = name
        if operation in DISK_ACTIONS:
            from core.mcp_library import LibraryTask
            tx = LibraryTask(operation,args,self.library)
            tx.step = host.render_step
        else:
            tx = Transaction(host.session, {"session_id": marker[0][0], "dimension": marker[0][1],
                                           "revision": marker[1]}, operation, args, region,
                             host.render_step, BUDGET-tools.spent)
            tx.review = undo.review if undo else any(c[0] in ART | CHUNKS | WORLD_WRITES.keys() for c in commands)
        tx.token = uuid4().hex
        tx.dry_run = args.get("dry_run", False)
        tx.epoch = -1 if local else tools.epoch
        tx.record_action = undo.record_action if undo else operation
        if self.record_busy(tx.record_action):
            raise Denied("请先关闭弹窗并处理存档信息、计分板或常加载区域的未保存修改。")
        tx.allowed = tools.allowed
        tx.commands, tx.cost, tx.stop = commands,cost,self.stop
        self.active = tx
        self.picture = None
        self.rows = []
        self.report = {} if local else {"patch_id": tx.token, "status": "preparing", "operation": name}
        if self.report:
            if request_id := args.get("request_id"):
                self.report["request_id"] = request_id
                payload = mcp_journal.digest([name, args])
                self.requests[request_id] = (payload, self.report)
                tx.receipt = {"grant":self.request_grant(), "payload":payload,
                              "result":dict(self.report, status="applied", progress=100)}
            self.tasks[tx.token] = self.report
            if len(self.tasks)>32:
                expired = self.tasks.pop(next(iter(self.tasks)))
                if "request_id" in expired:
                    self.requests.pop(expired["request_id"], None)
        def prepare():
            from ui.mcp_compare import compare
            tx.prepare(undo)
            tx.picture = None if tx.record_action in WORLD_WRITES or tx.operation in DISK_ACTIONS else compare(tx)
            tx.summary = describe(tx)

        self.run_job(prepare, self.prepared, "正在校验 MCP 修改")
        return dict(self.report)

    def run_job(self, operation, done, label):
        self.host.set_loading(True, label)
        job = self.bridge.job = _Work(self, operation)
        job.finished.connect(done, Qt.ConnectionType.QueuedConnection)
        self.bridge.changed.emit()
        self.poll.start(200)
        job.start()

    def end_job(self):
        job, self.bridge.job = self.bridge.job, None
        self.poll.stop()
        job.deleteLater()
        self.host.set_loading(False)
        return job.error

    def valid(self):
        if (self.stop.is_set() or self.marker != self.tools.context() or not self._available()
                or self.active.step != self.host.render_step or self.record_busy(self.active.record_action)):
            return False
        if self.local:
            return True
        if self.active.epoch != self.tools.epoch or not self.tools.can_write():
            return False
        if self.plugin is not None:
            try:
                return self.tools.writer(self.name) is self.plugin
            except Denied:
                return False
        return True

    def prepared(self):
        error = self.end_job()
        if self.stop.is_set():
            self.finish("cancelled", "任务已取消。")
            return
        if error or not self.valid():
            self.finish("failed", error or "授权、选区或存档状态已变化。")
            return
        tx = self.active
        if tx.operation=="copy_chunks":
            self.library[tx.package["package_id"]] = tx.package
            self.tools.spent += tx.cost
            self.report.update(package_id=tx.package["package_id"])
            self.finish("copied","已复制到本次授权的区块剪贴库。")
            return
        self.picture = tx.picture
        if not self.local:
            self.rows = tx.rows
            self.report.update(count=len(tx.rows), region=tx.region, progress=90, cost=tx.cost,
                               requires_review=tx.review or self.tools.mode != "auto")
            if getattr(tx, "receipt", None):
                tx.receipt["result"].update(count=len(tx.rows), cost=tx.cost, map_ids=[v[0] for v in tx.art])
            if tx.dry_run:
                self.report.update(status="preview_ready", expires_in_seconds=300)
                self.expiry.start(300000)
                self.bridge.changed.emit()
                return
        self.submit_prepared()

    def commit_preview(self, token):
        if not self.active or token != self.report.get("patch_id") or self.report.get("status") != "preview_ready":
            raise Denied("试运行不存在、已过期或已提交。")
        if not self.valid() or not self.expiry.isActive():
            self.finish("failed", "试运行已过期，或存档、选区、授权已变化。")
            raise Denied("试运行已失效，请重新预览。")
        self.expiry.stop()
        self.report.pop("expires_in_seconds", None)
        self.submit_prepared()
        return dict(self.report)

    def submit_prepared(self):
        tx = self.active
        if not self.local:
            self.report.update(status="pending_review")
        if not self.local and not tx.review and self.tools.mode == "auto":
            self.approve()
            return
        dialog = self.dialog = QDialog(self.host)
        disk = tx.operation in DISK_ACTIONS
        dialog.setWindowTitle("MCP · 审核本地区块库操作" if disk else "MCP · 审核临时存档修改")
        dialog.resize(810, 620 if self.picture is not None else 340)
        layout = QVBoxLayout(dialog)
        target = "本地区块库" if disk else "主世界安全副本"
        label = QLabel(f"{self.name}  |  {target}\n{tx.summary}")
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        caption = "地图画" if tx.art else "俯视图，青色标出影响范围"
        if self.picture is not None:
            layout.addWidget(QLabel(f"左：修改前      右：修改后（{caption}）"))
            view = QLabel()
            view.setPixmap(QPixmap.fromImage(self.picture))
            layout.addWidget(view)
        changes = QPlainTextEdit()
        changes.setReadOnly(True)
        changes.setPlainText("\n".join(detail(r) for r in tx.rows[:1000]))
        if len(tx.rows)>1000:
            changes.appendPlainText("仅显示前 1000 项，完整明细可分页查询。")
        layout.addWidget(changes)
        warning = "本地库跨存档保留，不随世界撤销。归档后可恢复。" if disk else "只修改临时副本。"
        layout.addWidget(QLabel(warning + "5 分钟未确认将取消。"))
        buttons = QDialogButtonBox()
        apply = buttons.addButton("确认区块库操作" if disk else "应用到临时副本", QDialogButtonBox.ButtonRole.AcceptRole)
        apply.setAutoDefault(False)
        buttons.addButton("拒绝", QDialogButtonBox.ButtonRole.RejectRole).setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.finished.connect(self.reviewed)
        self.expiry.start(300000)
        dialog.open()

    def reject(self):
        if self.dialog:
            self.dialog.reject()
        elif self.active and self.active.dry_run and not self.bridge.job and not self.applying:
            self.finish("cancelled", "试运行已取消或过期，未修改存档。")

    def reviewed(self, choice):
        self.expiry.stop()
        self.dialog.deleteLater()
        self.dialog = None
        if choice == QDialog.DialogCode.Accepted:
            self.approve()
        else:
            self.finish("cancelled" if self.stop.is_set() else "rejected", "已取消，未修改存档。")

    def approve(self):
        if not self.valid():
            self.finish("failed", "授权、选区或存档发生变化。")
            return
        if not self.local:
            self.report.update(status="applying", progress=95)
        self.applying = True
        self.active.progress = 95
        label = "正在处理本地区块库" if self.name in DISK_ACTIONS else "正在写入并验证临时副本"
        self.run_job(lambda: self.active.install(self.stop), self.installed, label)

    def installed(self):
        self.applying = False
        error = self.end_job()
        if error:
            self.finish("failed", error)
            return
        tx = self.active
        if tx.operation in DISK_ACTIONS:
            if tx.loaded and tx.epoch == self.tools.epoch and self.tools.can_write():
                self.library[tx.loaded["package_id"]] = tx.loaded
            if self.report:
                self.report.update(tx.result)
            message = "区块库操作完成。 " + tx.summary
            if not tx.loaded:
                try:
                    self.host.refresh_library()
                except Exception:
                    message += " 请重新加载区块库。"
            self.finish("applied",message)
            return
        if tx.operation in HISTORY:
            src,dst = (self.past,self.future) if tx.operation=="undo_patch" else (self.future,self.past)
            previous = src.pop()
            previous.cleanup()
            dst.append(tx)
            if src and src[-1].after==tx.after:
                src[-1].committed = tx.committed
        else:
            for previous in self.future:
                previous.cleanup()
            self.future.clear()
            if self.last and self.last.after!=tx.before:
                for previous in self.past:
                    previous.cleanup()
                self.past.clear()
            self.past.append(tx)
            if len(self.past)>5:
                self.past.pop(0).cleanup()
            if self.tools.epoch == tx.epoch:
                self.tools.spent += tx.cost
        # History needs the verified before/after data, not clipboard references.
        tx.commands = []
        tx.allowed = frozenset()
        tx.args = {}
        message = "临时副本已验证，尚未保存到原存档。 " + tx.summary
        try:
            self.refresh(tx)
        except Exception:
            message += " 界面刷新失败，请重新加载。"
        self.finish("applied", message)

    def refresh(self, tx):
        from core.bedrock_db import save_snapshot_chunk
        from core.cache_manager import invalidate_position_tiles
        host = self.host
        if tx.record_action in WORLD_WRITES:
            if tx.level_only:
                host.load_level_dat_info(reset_default=True)
            else:
                host._reset_world_tool_state()
                if tx.record_action in ("set_inventory_count","give_map_to_player"):
                    host._reset_player_state()
            host.more_functions_page.broadcast("on_world_saved")
            host.update_actions()
            return
        invalidate_position_tiles(host.map_cache_namespace, host.dimension, tx.chunks)
        for pair, records in tx.records.items():
            save_snapshot_chunk(*pair, records)
            if host.map_view.map_bounds:
                host.map_view.remove_tile(*pair, hide_future_tiles=False)
                if tx.images[pair] is not None:
                    host.map_view.set_tile(*pair, tx.images[pair], protect_from_background=True)
            if records:
                host._known_chunks.add(pair)
            else:
                host._known_chunks.discard(pair)
        if tx.art:
            host._reset_map_art_state()
        if tx.chunks and host.biome_result:
            host.biome_result = None
            host.biome_view.reset()
        host.map_view.viewport().update()
        host.more_functions_page.broadcast("on_world_saved")
        host.update_actions()

    def finish(self, status, message):
        self.expiry.stop()
        tx, self.active = self.active, None
        if not any(tx is item for item in self.past+self.future):
            tx.cleanup()
        if self.report:
            self.report.update(status=status, message=message, progress=100)
            self.report.pop("expires_in_seconds", None)
            if status == "applied" and tx.art:
                self.report["map_ids"] = [v[0] for v in tx.art]
        self.bridge.audit.emit(self.name, message)
        self.bridge.notice.emit(f"{self.name} · {message}")
        self.host.status.showMessage(message, 10000)
        self.bridge.changed.emit()
