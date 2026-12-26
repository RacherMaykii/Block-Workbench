"""MCP v2: no live files or network connection required."""
import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import base64
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PIL import Image, PngImagePlugin
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import delete

from core.mcp_contract import PluginSnapshots, Denied
from core.world_changes import changed
from ui.mcp_bridge import LocalBridge
from ui.plugins.tasks import PluginTasks


ROW = {"type":"object", "properties":{"n":{"type":"integer","minimum":0},
                                      "active":{"type":"boolean"}}, "required":["n"]}
EMPTY = {"type":"object","properties":{}}
INPUT = {"type":"object","properties":{"snapshot_id":{"type":"string"},"batch":{"type":"integer"}},
         "required":["snapshot_id","batch"]}


def png(width=4):
    buf = BytesIO()
    tags = PngImagePlugin.PngInfo()
    tags.add_text("source", "private")
    Image.new("RGB",(width,3)).save(buf,"PNG",pnginfo=tags)
    return buf.getvalue()


class PluginMCP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.host = h = QWidget()
        self.addCleanup(delete,h)
        info = SimpleNamespace(world_path=Path(temp.name)/"copy",original_path=Path(temp.name)/"original",
                               dimension="minecraft:overworld",opened_at=1,safe_operation_mode=True)
        h.session_info = lambda:info
        h.dimension = info.dimension
        h.map_view = SimpleNamespace(selected={(0,0)},map_bounds=(0,0,1,1))
        h.rendering = False
        h.content_busy = lambda:False
        h.more_functions_page = SimpleNamespace(pages={},_apis={},prefs=SimpleNamespace(enabled=lambda pid:True),
                                                tasks_running=PluginTasks.any_running)
        self.bridge = LocalBridge(h)
        self.tools = self.bridge.tools
        self.call = self.tools.request
        self.api = self.add("example")
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.bridge.stop()
        self.wait()

    def add(self, pid):
        panel = self.host.more_functions_page
        plugin = PluginSnapshots(pid,self.tools.context,PluginTasks(self.host,Mock(),Mock()))
        panel.pages[pid] = True
        panel._apis[pid] = SimpleNamespace(mcp=plugin)
        return plugin

    def grant(self,*kinds):
        self.tools.authorize(["plugins","selection","map"],permissions={self.api:{"read",*kinds}})

    def wait(self, predicate=lambda:not PluginTasks.any_running()):
        for _ in range(300):
            if predicate():
                return
            QTest.qWait(10)
        self.fail("timeout waiting for worker")

    def test_typed_query_paging_and_registration_errors(self):
        key = self.api.register_query("rows","Rows",ROW,filters=["active"],requires=["selection"])
        self.api.publish("rows",[{"n":1,"active":True},{"n":2,"active":False},{"n":3,"active":True}])
        self.tools.authorize(["plugins"],permissions={self.api:{"read"}})
        self.assertNotIn(key,self.tools.catalog())
        self.grant()
        self.assertEqual(self.call(key,{"active":True,"offset":1})["items"],[{"n":3,"active":True}])
        for args in ({"active":1},{"limit":129},{"offset":False},{"unknown":"x"}):
            with self.assertRaises(Denied):
                self.call(key,args)
        for row in ({},{"n":False},{"n":-1},{"n":0,"other":1}):
            with self.assertRaises(ValueError):
                self.api.publish("rows",[row])
        for schema in (dict(ROW,additionalProperties=True), dict(ROW,required=["missing"]),
                       dict(ROW,properties={"x":{"type":"string","pattern":".*"}})):
            with self.assertRaises(ValueError):
                self.api.register_query("bad","Bad",schema)
        self.tools.selection_changed()
        self.assertNotIn(key,self.tools.catalog())

    def test_cached_catalog_routes_only_authorized_live_entries(self):
        initial = set(self.tools.catalog())
        self.assertTrue({"describe_plugin_tool", "read_plugin_data", "get_plugin_image",
                         "submit_plugin_request"} <= initial)
        key = self.api.register("status", "Status")
        self.api.publish("status", [{"n":1}])
        image = self.api.register_image("view", "Diagram")
        draft = self.draft()
        with self.assertRaises(Denied):
            self.call("describe_plugin_tool", dict(tool=key))
        self.grant("request", "image")
        self.api.publish_image("view", "A", "top", png())
        self.assertEqual(self.call("describe_plugin_tool",dict(tool=draft))["plugin_kind"],"request")
        self.assertEqual(self.call("read_plugin_data",dict(tool=key, arguments={}))["items"],[{"n":1}])
        self.call("get_plugin_image",dict(tool=image, snapshot_id="A", view_id="top"))
        self.assertTrue(self.api.image_read("A","top"))
        args = dict(snapshot_id="A",batch=1)
        for name in (draft, image, "get_app_info", "submit_patch", "read_plugin_data", "plugin.other.status"):
            with self.assertRaises(Denied):
                self.call("read_plugin_data", dict(tool=name, arguments=args))
        for invalid in (None, [], {}, dict(args, batch=True), dict(args,snapshot_id="old")):
            with self.assertRaises(Denied):
                self.call("submit_plugin_request",dict(tool=draft,arguments=invalid))
        queued = self.call("submit_plugin_request",dict(tool=draft,arguments=args))
        self.assertEqual(self.api.take_request("draft"),(queued["ticket"],args))
        self.tools.revoke()
        with self.assertRaises(Denied):
            self.call("read_plugin_data",dict(tool=key,arguments={}))

    def test_identical_grant_preserves_published_tools_and_queue(self):
        key = self.draft()
        self.grant("request","image")
        self.api.publish_request("draft","A")
        args = dict(snapshot_id="A",batch=1)
        ticket = self.call(key,args)["ticket"]
        before = self.tools.epoch,self.api.request_epoch
        self.grant("image","request")
        self.assertEqual(before,(self.tools.epoch,self.api.request_epoch))
        self.assertEqual(self.api.take_request("draft"),(ticket,args))
        self.assertIn(key,self.call("list_plugin_tools",{})["tools"])
        self.grant("image")
        self.assertGreater(self.api.request_epoch,before[1])
        self.assertFalse(self.api.request_current(ticket))
        self.assertNotIn(key,self.tools.catalog())

    def test_shared_status_and_grant_binding(self):
        key = self.api.register_query("rows","Rows",ROW,requires=["selection"])
        self.grant()
        def status():
            return self.call("get_capabilities",{})["plugin_status"]["example"]["state"]
        self.assertEqual(status(),"not_shared")
        self.api.publish("rows",[])
        self.assertEqual(status(),"shared")
        epoch = self.tools.epoch
        self.host.map_view.selected = {(1,1)}
        self.tools.selection_changed()
        self.assertNotIn(key,self.tools.catalog())
        self.assertEqual(status(),"selection_changed")
        self.grant()
        self.assertGreater(self.tools.epoch,epoch)
        self.api.publish("rows",[])
        epoch = self.tools.epoch
        changed(self.host.session_info().world_path)
        self.assertEqual(status(),"revision_changed")
        self.grant()
        self.assertGreater(self.tools.epoch,epoch)
        self.assertNotIn(key,self.tools.catalog())

    def test_tool_discovery_is_silent(self):
        notices,logs = [],[]
        self.bridge.notice.connect(notices.append)
        self.bridge.audit.connect(lambda *args:logs.append(args))
        for keys in ([],[],["plugin.example.status"]):
            self.bridge.reply("list_plugin_tools",{"tools":keys})
        self.assertFalse(notices)
        self.assertFalse(logs)
        self.bridge.reply("list_plugin_tools",error="denied")
        self.assertEqual(logs,[("list_plugin_tools","denied")])

    def test_grant_does_not_transfer(self):
        key = self.api.register("status","Status")
        self.api.publish("status",[])
        other = self.add("other")
        hidden = other.register("status","Status")
        other.publish("status",[])
        self.grant()
        self.assertIn(key,self.tools.catalog())
        self.assertNotIn(hidden,self.tools.catalog())
        with self.assertRaises(Denied):
            self.call(hidden,{})
        replacement = self.add("example")
        replacement.register("status","New")
        replacement.publish("status",[])
        self.assertNotIn(key,self.tools.catalog())
        self.assertFalse(self.tools.grant)

    def test_image_grant_freshness_and_png_limits(self):
        key = self.api.register_image("view","Diagram")
        metadata = self.api.publish_image("view","A","top",png(), {"label":"top"})
        self.assertFalse(self.api.image_read("A","top"))
        self.grant("image")
        delivered = self.call(key,dict(snapshot_id="A",view_id="top"))
        self.assertEqual(metadata["sha256"],sha256(base64.b64decode(delivered["png_base64"])).hexdigest())
        self.assertTrue(self.api.image_read("A","top",name="view"))
        self.assertFalse(self.api.image_read("A","top",name="other"))
        metadata["metadata"].clear()
        self.assertEqual(delivered["metadata"], {"label":"top"})
        args = dict(snapshot_id="A",view_id="top")
        self.grant()
        self.assertFalse(self.api.image_read("A","top"))
        self.assertNotIn(key,self.tools.catalog())
        self.grant("image")
        self.api.publish_image("view","A","top",png())
        reply = self.call(key,args)
        data = base64.b64decode(reply["png_base64"])
        self.assertNotIn(b"private",data)
        self.assertTrue(reply["preview_only"])
        self.assertEqual(Image.open(BytesIO(data)).size,(4,3))
        for value in ("user-path", b"bad", png(1601), b"x"*(1024**2+1)):
            with self.assertRaises(ValueError):
                self.api.publish_image("view","A","invalid",value)
        with self.assertRaises(ValueError):
            self.api.publish_image("view","A","top",png())
        self.api.publish_image("view","B","top",png())
        self.assertFalse(self.api.image_read("A","top"))
        self.assertFalse(self.api.image_read("B","top"))
        with self.assertRaises(Denied):
            self.call(key,args)
        changed(self.host.session_info().world_path)
        self.assertNotIn(key,self.tools.catalog())
        self.bridge.disconnect_client()
        self.assertFalse(self.api.images)

    def draft(self):
        key = self.api.register_request("draft","Submit a draft",INPUT,ROW,requires=["selection"])
        self.api.publish_request("draft","A")
        return key

    def test_request_permissions_and_delivery(self):
        with self.assertRaises(ValueError):
            self.api.register_request("draft","Bad",EMPTY,ROW)
        key = self.draft()
        for scopes,kinds in ((["plugins","selection"],{"read"}),(["plugins"],{"read","request"}),
                            (["plugins","selection"],{"request"}),(["selection"],{"request","read"})):
            self.tools.authorize(scopes,permissions={self.api:kinds})
            self.assertNotIn(key,self.tools.catalog())
        self.grant("request")
        self.assertFalse(self.tools.can_write())
        self.assertNotIn("submit_patch",self.tools.catalog())
        self.assertIn("request",self.call("get_capabilities",{})["plugin_permissions"]["example"])
        for args in ({"batch":1},dict(snapshot_id="B",batch=1),dict(snapshot_id="A",batch=True),
                     dict(snapshot_id="A",batch=1,callback="function")):
            with self.assertRaises(Denied):
                self.call(key,args)
        args = dict(snapshot_id="A",batch=1)
        queued = self.call(key,args)
        ticket = queued["ticket"]
        args["batch"] = 9
        self.assertEqual(queued["status"],"queued")
        self.api.publish_request("draft","A")
        self.assertEqual(self.api.take_request("draft"),(ticket,{"snapshot_id":"A","batch":1}))
        self.assertIsNone(self.api.take_request("draft"))
        self.assertTrue(self.api.request_current(ticket))
        status = lambda: self.call("get_plugin_request",dict(ticket=ticket))
        self.assertEqual(status()["status"],"processing")
        with self.assertRaises(ValueError):
            self.api.reply_request(ticket,dict(n=1,private="secret"))
        with self.assertRaises(ValueError):
            self.api.reject_request(ticket,"private/file")
        result = dict(n=1)
        self.assertTrue(self.api.reply_request(ticket,result))
        result["n"] = 2
        self.assertFalse(self.api.reply_request(ticket,result))
        self.api.publish_request("draft","B")
        self.assertEqual(status()["result"],dict(n=1))
        self.assertEqual(status()["status"],"completed")
        self.bridge.disconnect_client()
        self.grant("request")
        with self.assertRaises(Denied):
            status()

    def test_request_cancellation_revoke_and_late_completion(self):
        key = self.draft()
        self.grant("request")
        for invalidation in ("cancel","grant","selection","invalidate","replacement","revision"):
            self.api.publish_request("draft","A")
            ticket = self.call(key,dict(snapshot_id="A",batch=2))["ticket"]
            self.api.take_request("draft")
            args = dict(ticket=ticket)
            epoch = self.api.request_epoch
            if invalidation == "cancel":
                self.assertEqual(self.call("cancel_plugin_request",args)["status"],"cancelled")
            elif invalidation == "grant":
                self.bridge.disconnect_client()
                self.grant("request")
                self.assertGreater(self.api.request_epoch,epoch)
            elif invalidation == "selection":
                self.tools.selection_changed()
            elif invalidation == "invalidate":
                self.api.invalidate("draft")
            elif invalidation == "replacement":
                self.api.publish_request("draft","B")
            else:
                changed(self.host.session_info().world_path)
            self.assertFalse(self.api.request_current(ticket))
            self.assertFalse(self.api.reply_request(ticket,dict(n=1)))
            if invalidation!="cancel":
                with self.assertRaises(Denied):
                    self.call("get_plugin_request",args)

    def test_bounded_queue_and_receipts(self):
        key = self.draft()
        self.grant("request")
        send = lambda n:self.call(key,dict(snapshot_id="A",batch=n))["ticket"]
        fifo = [send(n) for n in range(8)]
        with self.assertRaises(Denied):
            send(9)
        for i in range(33):
            ticket = fifo[i] if i<8 else send(i)
            self.assertEqual(self.api.take_request("draft")[0],ticket)
            self.assertTrue(self.api.reject_request(ticket,"invalid_draft"))
            receipt = self.call("get_plugin_request",dict(ticket=ticket))
            self.assertEqual((receipt["status"],receipt["code"]),("rejected","invalid_draft"))
        with self.assertRaises(Denied):
            self.call("get_plugin_request",dict(ticket=fifo[0]))

    def register(self,worker):
        key = self.api.register_task("analysis","Analyze",EMPTY,ROW,worker)
        self.api.publish_task("analysis",{"n":3})
        self.grant("task")
        return key

    def test_task_progress_cancel_and_revoke(self):
        def work(task,args,payload):
            for _ in range(500):
                task.progress(45)
                time.sleep(.005)
            return payload
        key = self.register(work)
        ident = {"task_id":self.call(key,{})["task_id"]}
        self.wait(lambda:self.call("get_plugin_task",ident)["progress"]==45)
        with self.assertRaises(Denied):
            self.call(key,{})
        self.call("cancel_plugin_task",ident)
        self.wait()
        self.assertEqual(self.call("get_plugin_task",ident)["status"],"cancelled")
        self.call(key,{})
        self.bridge.disconnect_client()
        self.wait()
        self.assertFalse(self.tools.jobs.history)

    def test_task_results_are_checked_and_detached(self):
        threads = []
        def work(task,args,payload):
            threads.append(threading.get_ident())
            payload["n"] += 1
            return payload
        key = self.register(work)
        for _ in range(2):
            ident = {"task_id":self.call(key,{})["task_id"]}
            self.wait()
            self.assertEqual(self.call("get_plugin_task",ident)["result"],{"n":4})
        self.assertNotIn(threading.get_ident(),threads)
        self.api.publish_task("analysis",{"n":1,"secret":"private"})
        with self.assertRaises(Denied):
            self.call("get_plugin_task",ident)
        ident = {"task_id":self.call(key,{})["task_id"]}
        self.wait()
        reply = self.call("get_plugin_task",ident)
        self.assertEqual(reply["status"],"failed")
        self.assertNotIn("private",str(reply))

    def test_task_republish_discards_late_results(self):
        key = self.register(lambda t,a,p:p)
        job = self.call(key,{})
        self.api.publish_task("analysis",{"n":5})
        self.wait()
        with self.assertRaises(Denied):
            self.call("get_plugin_task",{"task_id":job["task_id"]})
