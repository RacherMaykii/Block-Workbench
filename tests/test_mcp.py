import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import delete

from core.mcp_contract import Denied, PluginSnapshots, TOOLS
from core.world_changes import changed
from ui.mcp_bridge import LocalBridge
from ui.mcp_panel import config_text


class MCPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        host = self.host = QWidget()
        self.addCleanup(delete, host)
        self.info = SimpleNamespace(original_path=root / "original", world_path=root / "copy",
                                    dimension="minecraft:overworld", opened_at=5, safe_operation_mode=True)
        host.session = SimpleNamespace(info=self.info)
        host.session_info = lambda: host.session.info
        host.dimension = self.info.dimension
        host.content_busy = lambda: False
        host.rendering = False
        host.level_info = None
        host.map_view = SimpleNamespace(map_bounds=(-2, -2, 2, 2), selected={(-1, 0), (1, 1)})
        host.more_functions_page = SimpleNamespace(
            manager=SimpleNamespace(data_root=root), _apis={}, pages={}, prefs=Mock(),
            tasks_running=lambda: False, _selection_snapshot=lambda: {
                "chunks": sorted(host.map_view.selected), "map_loaded": True, "loaded_map_bounds": [-2, -2, 2, 2]})
        self.bridge = LocalBridge(host)
        self.tools = self.bridge.tools

    def test_no_authorization_and_direct_mode(self):
        self.assertFalse(self.bridge.server.isListening())
        self.assertFalse(self.tools.request("get_app_info", {})["authorized"])
        for key in ("get_world_info", "get_selection", "get_map_preview", "list_plugin_tools", "write_patch"):
            with self.assertRaises(Denied):
                self.tools.request(key, {})
        self.info.safe_operation_mode = False
        with self.assertRaises(Denied):
            self.tools.authorize(["world"])
        self.info.safe_operation_mode = True
        self.info.original_path = self.info.world_path
        with self.assertRaises(Denied):
            self.tools.authorize(["world"])

    def test_grant_scope_session_and_disconnect(self):
        self.tools.authorize(["world"])
        self.assertNotIn("original", json.dumps(self.tools.request("get_world_info", {})))
        with self.assertRaises(Denied):
            self.tools.request("get_selection", {})
        self.info.opened_at += 1
        with self.assertRaises(Denied):
            self.tools.request("get_world_info", {})
        self.assertFalse(self.tools.scopes)
        self.tools.authorize(["world"])
        self.bridge.disconnect_client()
        self.assertFalse(self.tools.grant)

    def test_pagination_and_region_boundaries(self):
        self.tools.authorize(["selection", "blocks"])
        self.assertEqual(self.tools.request("get_selection", {"limit": 1})["next_offset"], 1)
        self.assertEqual(self.tools.request("get_selection", {"offset": 1})["items"], [[1, 1]])
        for args in ({"limit": 129}, {"offset": False}, {"path": "/tmp"}, {"limit": -1}):
            with self.assertRaises(Denied):
                self.tools.request("get_selection", args)
        for args in ({"origin": [-1, 0, 0], "size": [2, 1, 1]},
                     {"origin": [-16, 0, 0], "size": [1, 17, 1]},
                     {"origin": [-16, 0, 0], "size": [0, 1, 1]}):
            with self.assertRaises(Denied):
                self.tools.request("read_region", args)
        read, current = self.tools.request("get_block", {"pos": [-1, 4, 0]})
        self.assertTrue(current())
        self.host.map_view.selected.clear()
        self.assertFalse(current())

    def test_large_preview_rejected_before_capture(self):
        self.tools.authorize(["map"])
        self.host._preview_partial = False
        view = self.host.map_view
        view.chunk_pixels = 16
        view.map_bounds = (0, 0, 512, 512)
        with patch("ui.mcp_tools.capture_preview") as capture:
            for view.selected in (set(), {(0, 0), (512, 512)}):
                with self.assertRaises(Denied):
                    self.tools.request("get_map_preview", {})
            capture.assert_not_called()

    def test_pending_sample_cannot_cross_grants_or_connections(self):
        bridge = self.bridge
        sock = bridge.client = Mock()
        for reconnect in (False, True):
            self.tools.authorize(["blocks"])
            epoch = self.tools.epoch
            bridge.job = Mock(result={"value": "private"})
            if reconnect:
                bridge.disconnect_client()
                bridge.client = Mock()
            else:
                bridge.revoke()
            self.tools.authorize(["blocks"])
            bridge.complete(sock, epoch, "get_block", lambda: True)
            if reconnect:
                sock.write.assert_not_called()
                bridge.client.write.assert_not_called()
            else:
                reply = json.loads(sock.write.call_args.args[0])
                self.assertEqual(set(reply), {"error"})
                sock.reset_mock()

    def test_plugin_snapshot_lifecycle(self):
        api = PluginSnapshots("demo", self.tools.context)
        panel = self.host.more_functions_page
        panel._apis["demo"] = SimpleNamespace(mcp=api)
        panel.pages["demo"] = True
        key = api.register("stations", "Station list")
        rows = [{"station": "A"}]
        api.publish("stations", rows)
        rows.clear()
        self.assertNotIn(key, self.tools.catalog())
        self.tools.authorize(["plugins"])
        self.assertEqual(self.tools.request(key, {})["items"], [{"station": "A"}])
        changed(self.info.world_path)
        self.assertNotIn(key, self.tools.catalog())
        api.publish("stations", [])
        self.assertIn(key, self.tools.catalog())
        self.bridge.reset_world()
        self.tools.authorize(["plugins"])
        self.assertNotIn(key, self.tools.catalog())
        api.publish("stations", [])
        panel._apis.clear()
        self.assertNotIn(key, self.tools.catalog())
        api.unregister("stations")
        self.assertFalse(api.entries)

    def test_protocol_limits_and_no_writes(self):
        self.assertEqual(set(TOOLS), {"get_app_info", "get_capabilities", "get_world_info",
                                     "get_selection", "get_map_preview", "get_block", "read_region",
                                     "get_block_statistics", "list_plugin_tools"})
        plugin = PluginSnapshots("demo", self.tools.context)
        with self.assertRaises(ValueError):
            plugin.register("../not-a-tool", "invalid")
        plugin.register("items", "test")
        with self.assertRaises(ValueError):
            plugin.publish("items", ["x" * 600000])
        with self.assertRaises(TypeError):
            plugin.publish("items", [lambda: None])

    def test_edit_grant_cannot_expand_or_survive_disconnect(self):
        self.assertNotIn("set_block", self.tools.catalog())
        self.tools.authorize(["selection", "blocks"], "review")
        self.assertIn("set_block", self.tools.catalog())
        self.host.map_view.selected.add((2, 2))
        self.assertNotIn("set_block", self.tools.catalog())
        self.assertFalse(self.tools.grant)
        self.tools.authorize(["selection", "blocks"], "auto")
        self.bridge.disconnect_client()
        self.assertFalse(self.tools.can_write())
        self.assertTrue(self.bridge.edits.stop.is_set())

    def test_plugin_writes_are_separate(self):
        api = PluginSnapshots("demo", self.tools.context)
        panel = self.host.more_functions_page
        panel._apis["demo"] = SimpleNamespace(mcp=api)
        panel.pages["demo"] = True
        key = api.register_patch("post", "Post", [{"pos": [0, 0, 0], "block": "minecraft:stone"}])
        scopes = ["selection", "blocks", "plugins"]
        self.tools.authorize(scopes, "auto")
        self.assertNotIn(key, self.tools.catalog())
        self.tools.authorize(scopes + ["plugin_edits"], "review")
        self.assertIn(key, self.tools.catalog())
        panel._apis.clear()
        self.assertNotIn(key, self.tools.catalog())

    def test_history_is_bound_to_the_grant(self):
        scopes = ["selection", "blocks"]
        self.tools.authorize(scopes, "review")
        edits = self.bridge.edits
        token = "a"*32
        edits.tasks[token] = {"patch_id":token, "status":"applied"}
        edits.past.append(SimpleNamespace(token=token, epoch=self.tools.epoch, summary="test"))
        self.assertEqual(len(self.tools.request("list_history", {})["undo"]), 1)
        self.tools.authorize(scopes, "auto")
        self.assertEqual(self.tools.request("list_history", {})["undo"], [])
        with self.assertRaises(Denied):
            self.tools.request("get_patch_status", {"patch_id":token})

    def test_config_formats(self):
        import tomllib
        endpoint = "bw-mcp-" + "1" * 32
        with patch("ui.mcp_panel.find_spec", return_value=True):
            codex = tomllib.loads(config_text(endpoint, True))
            other = json.loads(config_text(endpoint, False))
        self.assertEqual(codex["mcp_servers"], other["mcpServers"])
        self.assertEqual(codex["mcp_servers"]["block_workbench"]["args"][-1], endpoint)
