import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QWidget
from shiboken6 import delete

from core.mcp_contract import Denied, PluginSnapshots, QUICK_SCOPES, TOOLS, pairing_proof
from core.settings import AppSettings
from core.world_changes import changed
from ui.mcp_bridge import LocalBridge
from ui.mcp_panel import MCPPanel, config_text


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

    def pair(self):
        self.host.settings = AppSettings(mcp_pairing_key="a"*64)
        challenge = self.bridge.pairing({"op":"challenge"})
        proof = pairing_proof(self.host.settings.mcp_pairing_key,challenge["nonce"],"client")
        self.bridge.pairing({"op":"pair","proof":proof})
        self.bridge.refresh_access()

    def connection_info(self):
        sock = self.bridge.client = Mock()
        sock.bytesAvailable.side_effect = [1, 1, 0]
        sock.bytesToWrite.return_value = 0
        sock.readLine.return_value = b'{"op":"call","name":"get_app_info","args":{}}\n'
        self.bridge.receive(sock)
        return json.loads(sock.write.call_args.args[0])["result"]

    def waiting_panel(self):
        host = self.host
        host.settings = AppSettings(mcp_pairing_key="a"*64)
        host.mcp_bridge = self.bridge
        host.persist_workspace = Mock()
        host._separator = QWidget
        host._section_note = QLabel
        listening = patch.object(self.bridge.server, "isListening", return_value=True)
        listening.start()
        self.addCleanup(listening.stop)
        panel = MCPPanel(host)
        self.addCleanup(delete, panel)
        return panel

    def test_preapproval_without_selection_is_exact_and_resumable(self):
        self.host.map_view.selected.clear()
        self.host.map_view.map_bounds = None
        panel = self.waiting_panel()
        panel.clear_all.click()
        panel.mode.button(1).click()
        for scope in ("players","scores","score_write"):
            panel.checks[scope].click()
        self.assertFalse(panel.checks["signage"].isEnabled())
        self.assertTrue(panel.grant.isEnabled())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            panel.grant.click()
        self.assertTrue(panel.revoke.isEnabled())
        self.assertIsNotNone(self.bridge.preapproval)
        self.assertFalse(self.connection_info()["authorized"])
        self.bridge.disconnect_client(unexpected=True)
        self.pair()
        info = self.connection_info()
        self.assertTrue(info["authorized"] and info["preauthorized"] and info["auto_authorized"])
        self.assertEqual(self.tools.mode, "review")
        self.assertEqual(self.tools.scopes, {"players","scores","score_write","write"})
        self.assertNotIn("set_block",self.tools.catalog())
        self.assertIsNone(self.bridge.preapproval)
        self.bridge.disconnect_client(unexpected=True)
        self.pair()
        self.assertTrue(self.connection_info()["authorization_restored"])
        self.assertEqual(self.tools.scopes, {"players","scores","score_write","write"})

    def test_preapproval_scope_changes_and_revoke(self):
        panel = self.waiting_panel()
        panel.mode.button(2).click()
        self.assertFalse(panel.grant.isEnabled())
        with self.assertRaises(Denied):
            self.bridge.preauthorize(["selection","blocks"],"auto",{},False)
        panel.mode.button(0).click()
        panel.checks["signage"].click()
        with patch.object(QMessageBox,"question",return_value=QMessageBox.Yes):
            panel.grant.click()
            self.assertIsNotNone(self.bridge.preapproval)
            panel.checks["players"].click()
            self.assertIsNone(self.bridge.preapproval)
            panel.grant.click()
            panel.revoke.click()
            self.assertIsNone(self.bridge.preapproval)
            panel.grant.click()
            self.bridge.reset_world()
            self.assertIsNone(self.bridge.preapproval)
            panel.grant.click()
            self.assertIsNotNone(self.bridge.preapproval)
        self.host.map_view.selected.clear()
        self.pair()
        self.assertIsNone(self.bridge.preapproval)
        self.assertFalse(self.tools.grant)

    def test_preapproval_read_only_does_not_expand_to_default_edits(self):
        panel = self.waiting_panel()
        panel.checks["signage"].click()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            panel.grant.click()
        self.pair()
        self.bridge.refresh_access()
        self.assertEqual(self.tools.mode, "read")
        self.assertIn("read_signs", self.tools.catalog())
        self.assertFalse(self.tools.can_write())

    def test_service_initializes_pairing_before_copy(self):
        from core.settings import load_settings, save_settings
        host = self.host
        host.settings = AppSettings(mcp_enabled=True, mcp_endpoint="bw-mcp-"+"1"*32)
        host.mcp_bridge = self.bridge
        host.persist_workspace = lambda: save_settings(host.settings)
        host._separator = QWidget
        host._section_note = QLabel
        target = self.info.world_path.parent / "settings.json"
        with patch("core.settings.SETTINGS_FILE",target), patch.object(self.bridge,"start") as listen:
            panel = MCPPanel(host)
            self.addCleanup(delete,panel)
            listen.assert_called_once_with("bw-mcp-"+"1"*32)
            saved = load_settings()
            self.assertRegex(saved.mcp_pairing_key, "^[a-f0-9]{64}$")
            host.settings = saved
            panel.enabled.setChecked(False)
            panel.enabled.setChecked(True)
            self.assertEqual(load_settings().mcp_pairing_key, saved.mcp_pairing_key)

    def test_unpaired_grant_is_not_restored(self):
        self.host.settings = AppSettings(mcp_pairing_key="a"*64)
        self.tools.authorize(["scores"])
        info = self.connection_info()
        self.assertFalse(info["paired"])
        self.assertTrue(info["authorized"])
        self.assertFalse(info["auto_authorized"])
        self.assertIn("pairing_hint", info)
        self.bridge.disconnect_client(unexpected=True)
        self.assertIsNone(self.bridge.saved)
        self.assertFalse(self.connection_info()["authorized"])

    def test_pairing_no_replay_and_explicit_revocation(self):
        self.host.settings = AppSettings(mcp_pairing_key="a"*64)
        challenge = self.bridge.pairing({"op":"challenge"})
        with self.assertRaises(Denied):
            self.bridge.pairing({"op":"pair","proof":challenge["proof"]})
        self.bridge.refresh_access()
        self.assertIsNone(self.tools.grant)
        self.pair()
        self.assertTrue(self.tools.continuous)
        self.assertEqual(self.tools.mode,"review")
        self.assertEqual(self.tools.scopes,QUICK_SCOPES | {"write"})
        epoch = self.tools.epoch
        self.bridge.refresh_access()
        self.assertEqual(self.tools.epoch,epoch)
        self.bridge.revoke()
        self.bridge.refresh_access()
        self.assertIsNone(self.tools.grant)
        self.bridge.disconnect_client(unexpected=True)
        self.pair()
        self.assertIsNone(self.tools.grant)

    def test_no_selection_grants_and_reconnect_without_map(self):
        self.host.map_view.selected.clear()
        self.host.map_view.map_bounds = None
        self.pair()
        self.assertEqual(self.tools.scopes, {"world","map","art_read"})
        with self.assertRaises(Denied):
            self.tools.authorize(["blocks","selection"], "review")
        self.bridge.automatic = False
        self.tools.authorize(["scores","score_write"], "review")
        self.assertFalse(self.connection_info()["auto_authorized"])
        self.bridge.disconnect_client(unexpected=True)
        self.pair()
        info = self.connection_info()
        self.assertTrue(info["paired"] and info["auto_authorized"] and info["authorization_restored"])
        self.assertEqual(info["mode"], "review")
        self.assertNotIn("a"*64, str(info))
        self.assertTrue(self.tools.can_write())
        self.assertIn("add_objective", self.tools.catalog())
        self.host.map_view.map_bounds = (0,0,1,1)
        self.host.map_view.selected.add((0,0))
        self.bridge.refresh_access()
        self.assertFalse(self.tools.allowed)
        catalog = self.tools.catalog()
        for name in ("set_block","submit_transaction","set_biome","add_ticking_area",
                     "set_entity_name","copy_chunks","delete_chunks","set_inventory_count"):
            self.assertNotIn(name, catalog)

    def test_plugin_only_grant_expires_with_required_selection(self):
        slot = PluginSnapshots("sample", self.tools.context)
        slot.requires_selection = True
        self.host.more_functions_page.mcp_slots = {"sample":slot}
        self.tools.authorize(["plugins"], permissions={slot:{"read"}})
        self.host.map_view.selected.clear()
        self.tools.selection_changed()
        self.assertFalse(self.tools.grant)
        with self.assertRaises(Denied):
            self.tools.authorize(["plugins"], permissions={slot:{"read"}})
        self.tools.authorize(["world"])
        self.assertEqual(self.tools.scopes, {"world"})

    def test_reconnect_scope_and_budget(self):
        self.pair()
        self.bridge.automatic = False
        self.tools.authorize(["selection","blocks","players"],"review",continuous=True)
        self.tools.spent = 777
        self.bridge.disconnect_client(unexpected=True)
        self.assertFalse(self.tools.can_write())
        self.pair()
        self.assertEqual(self.tools.spent,777)
        self.assertIn("players",self.tools.scopes)
        self.bridge.disconnect_client(unexpected=True)
        self.host.map_view.selected.clear()
        self.pair()
        self.assertEqual(self.tools.mode,"read")
        self.assertNotIn("players",self.tools.scopes)
        self.host.map_view.selected={(2,1)}
        self.bridge.refresh_access()
        self.assertEqual(self.tools.allowed,{(2,1)})
        self.bridge.disconnect_client(unexpected=True)
        self.info.safe_operation_mode=False
        self.pair()
        self.assertFalse(self.tools.grant)

    def test_paired_config(self):
        import tomllib
        key = "a"*64
        with patch("ui.mcp_panel.find_spec", return_value=True):
            a = tomllib.loads(config_text("test",True,key))["mcp_servers"]
            b = json.loads(config_text("test",False,key))["mcpServers"]
        self.assertEqual(a,b)
        self.assertNotIn(key,a["block_workbench"]["args"])
        self.assertEqual(a["block_workbench"]["env"]["BW_MCP_PAIRING_KEY"],key)

    def test_config_formats(self):
        import tomllib
        endpoint = "bw-mcp-" + "1" * 32
        with patch("ui.mcp_panel.find_spec", return_value=True):
            codex = tomllib.loads(config_text(endpoint, True))
            other = json.loads(config_text(endpoint, False))
        self.assertEqual(codex["mcp_servers"], other["mcpServers"])
        self.assertEqual(codex["mcp_servers"]["block_workbench"]["args"][-1], endpoint)
