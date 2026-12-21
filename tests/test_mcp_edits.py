"""MCP edit bounds, isolated DB transactions and failure recovery."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core import constants
from core.mcp_contract import Denied, MUTATIONS, PluginSnapshots, validate
from core.mcp_edits import Transaction, bounds
from core.plugin_api import PluginHostAPI
from core.plugin_baseline_files import _file_manifest
from core.world_changes import revision


class Transactions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.world = self.root / "safe"
        (self.world / "db").mkdir(parents=True)
        (self.world / "db" / "record").write_bytes(b"old")
        (self.world / "level.dat").write_bytes(b"info")
        self.before = _file_manifest(self.world)
        info = SimpleNamespace(world_path=self.world, original_path=self.root / "original",
                               safe_operation_mode=True, opened_at=5, dimension="minecraft:overworld")
        context = dict(session_id=PluginHostAPI._session_id(info), dimension=info.dimension, revision="")
        session = SimpleNamespace(info=info, lock=threading.RLock())
        self.tx = Transaction(session, context, "set_block", {}, {}, 1, 4096)
        self.tx.root = self.root / "stage"
        self.tx.stage = self.tx.root / "verified"
        (self.tx.stage / "db").mkdir(parents=True)
        (self.tx.stage / "db" / "record").write_bytes(b"new")
        (self.tx.stage / "level.dat").write_bytes(b"info")
        self.tx.before = self.before
        self.tx.after = _file_manifest(self.tx.stage)
        self.stop = threading.Event()
        patcher = patch.object(constants, "SESSION_WORLD", self.world)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_success_retains_prior_database(self):
        self.tx.install(self.stop)
        self.assertEqual(_file_manifest(self.world), self.tx.after)
        self.assertEqual((self.tx.root / "previous" / "record").read_bytes(), b"old")
        self.assertTrue(revision(self.world))

    def test_cancelled_and_direct_mode(self):
        self.stop.set()
        with self.assertRaises(Denied):
            self.tx.install(self.stop)
        self.stop.clear()
        self.tx.session.info.safe_operation_mode = False
        with self.assertRaises(Denied):
            self.tx.install(self.stop)
        self.assertEqual(_file_manifest(self.world), self.before)

    def test_world_changed_during_review(self):
        (self.world / "level.dat").write_bytes(b"edited")
        with self.assertRaises(Denied):
            self.tx.install(self.stop)
        self.assertEqual((self.world / "level.dat").read_bytes(), b"edited")
        self.assertFalse((self.tx.root / "previous").exists())

    def test_failed_swap_rolls_back(self):
        rename = Path.rename

        def fail_install(src, dst):
            if src == self.tx.stage / "db":
                raise PermissionError("simulated")
            return rename(src, dst)

        with patch.object(Path, "rename", fail_install), self.assertRaises(PermissionError):
            self.tx.install(self.stop)
        self.assertEqual(_file_manifest(self.world), self.before)
        self.assertFalse(revision(self.world))

    def test_failed_readback_rolls_back(self):
        with patch("core.mcp_edits._file_manifest", side_effect=[self.tx.after, self.before, []]):
            with self.assertRaises(Denied):
                self.tx.install(self.stop)
        self.assertEqual(_file_manifest(self.world), self.before)


class EditContract(unittest.TestCase):
    def test_bounds_and_gaps(self):
        allowed = {(-1, 0), (1, 0)}
        region = bounds("set_block", {"pos": [-1,-64,0]}, allowed)
        self.assertEqual(region["max"], [0,-63,1])
        for name, args in [
            ("set_block", {"pos": [-1,320,0]}),
            ("set_biome", {"chunk": [0,0]}),
            ("fill_region", {"origin": [-1,1,0], "size": [2,1,1]}),
            ("replace_blocks", {"origin": [-16,1,0], "size": [16,17,16]}),
            ("submit_patch", {"changes": [{"pos": [-1,1,0]}]*2}),
            ("submit_patch", {"changes": [{"pos": [-1,1,0]}, {"pos": [16,1,0]}]}),
        ]:
            with self.assertRaises(Denied):
                bounds(name, args, allowed)

    def test_exact_state_keeps_properties_on_same_block(self):
        from core.mcp_edits import _changes
        before = {"name":"minecraft:oak_log", "states":{"pillar_axis":"x"}, "version":1}
        after = dict(before, states={"pillar_axis":"y"})
        scene = {"template_states":[], "blocks":[{"pos":[0,0,0],"state":before}]}
        api = SimpleNamespace(read_region_preview=lambda *args: scene)
        region = {"min":[0,0,0],"max":[1,1,1]}
        _,changes = _changes(api, "id", region, {"pos":[0,0,0], "state":after})
        self.assertEqual(changes,[{"pos":[0,0,0],"before":before,"after":after}])

    def test_template_and_nested_validation(self):
        plugin = PluginSnapshots("demo", lambda: None)
        row = {"block": "minecraft:stone", "pos": [1, 2, 3]}
        key = plugin.register_patch("post", "A post", [row])
        row["block"] = "changed"
        self.assertEqual(plugin.writers[key][1][0]["block"], "minecraft:stone")
        plugin.unregister("post")
        self.assertFalse(plugin.writers)
        for changes in ([], [row], [dict(row, block="minecraft:stone", override=True)],
                        [dict(row, block="minecraft:stone", pos=[False,1,2])]):
            with self.assertRaises(Denied):
                validate({"changes": changes}, MUTATIONS["submit_patch"]["inputSchema"])
