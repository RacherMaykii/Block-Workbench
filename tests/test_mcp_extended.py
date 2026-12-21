"""MCP contract, isolated execution and authority boundaries."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.biome_editor import _decode_3d_biomes
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, MUTATIONS, SCOPES, validate
from core.mcp_edits import Transaction, _batches
from core.mcp_operations import _paint3d, check_write_pressure, parts, write_checked
from core.plugin_api import PluginHostAPI
from core.plugin_baseline_files import _file_manifest
from core.session import SessionInfo, WorldSession
from core.world_changes import revision
from ui.mcp_tools import ReadTools


def step(action, **args):
    return {"operation": action, "args": args}


class ExtendedTools(unittest.TestCase):
    def test_native_level_zero_backpressure(self):
        check_write_pressure(SimpleNamespace())
        check_write_pressure(SimpleNamespace(level_zero_files=lambda:11))
        with self.assertRaises(Denied):
            check_write_pressure(SimpleNamespace(level_zero_files=lambda:12))

    def test_nested_contract(self):
        schema = MUTATIONS["submit_transaction"]["inputSchema"]
        edit = step("set_block", pos=[0, 1, 2], block="minecraft:stone")
        validate({"steps": [edit]}, schema)
        for invalid in [step("undo_patch"), step("submit_transaction"), step("set_block", **edit["args"], path="x"),
                        step("paint_biome", **edit["args"]), step("copy_chunks"), step("import_map_art")]:
            with self.subTest(invalid=invalid), self.assertRaises(Denied):
                validate({"steps": [edit, invalid]}, schema)
        with self.assertRaises(Denied):
            validate({"steps": [edit]*17}, schema)

    def test_exact_state(self):
        schema = MUTATIONS["set_block_state"]["inputSchema"]
        state = dict(name="minecraft:stone", version=1, states={"stone_type": "stone"})
        validate({"pos": [0,0,0], "state": state}, schema)
        for states in ({"a": True}, {"": 0}, {"test": []}, "invalid"):
            with self.assertRaises(Denied):
                validate({"pos": [0,0,0], "state": dict(state, states=states)}, schema)

    def test_area_grant_and_work_limit(self):
        data = dict(origin=[-16,0,0], size=[48,32,16], block="minecraft:stone")
        allowed = {(-1,0), (1,0)}
        with self.assertRaises(Denied):
            parts("edit_area", data, allowed, set(), {})
        allowed.add((0,0))
        commands, cost = parts("edit_area", data, allowed, set(), {})
        self.assertEqual(cost, 24576)
        self.assertEqual(len(list(_batches(commands[0][2]))), 6)
        with self.assertRaises(Denied):
            parts("submit_transaction", {"steps":[step("edit_area", **data)]*3}, allowed, set(), {})

    def test_grants_and_revocation(self):
        info = SimpleNamespace(original_path=Path("original"), world_path=Path("copy"),
                               dimension="minecraft:overworld", opened_at=5, safe_operation_mode=True)
        host = SimpleNamespace(session_info=lambda:info, dimension=info.dimension, more_functions_page=None,
                               map_view=SimpleNamespace(map_bounds=(0,0,0,0), selected={(0,0)}))
        tools = ReadTools(host)
        tools.authorize(SCOPES, "read")
        self.assertIn("get_map_art", tools.catalog())
        self.assertNotIn("import_map_art", tools.catalog())
        tools.authorize(["selection","blocks"], "auto")
        self.assertNotIn("delete_chunks", tools.catalog())
        args = {"steps": [step("delete_chunks", chunk=[0,0], size=[1,1])]}
        with self.assertRaises(Denied):
            parts("submit_transaction", args, tools.allowed, tools.scopes, {})
        tools.authorize(SCOPES,"review")
        self.assertIn("import_map_art", tools.catalog())
        self.assertIn("copy_chunks", tools.catalog())
        host.map_view.selected.clear()
        self.assertNotIn("submit_transaction", tools.catalog())
        self.assertFalse(tools.grant)

    def test_fine_biome_preserves_other_cells_and_inheritance(self):
        raw = bytes(512) + bytes([1])+bytes(4)+bytes([255])*24
        data, before = _paint3d(raw, range(4,8), range(8,12), 1)
        self.assertEqual(before, {0})
        self.assertTrue(data.endswith(bytes([255])*24))
        _, sections, _, _ = _decode_3d_biomes(data, -4)
        self.assertEqual(sum(sections[-4]), 4)
        self.assertEqual(sections[-4][18], 1)
        again, _ = _paint3d(data, range(8,12), range(4,8), 2)
        _, sections, _, _ = _decode_3d_biomes(again, -4)
        self.assertEqual(sum(sections[-4]), 12)
        with self.assertRaises(Denied):
            _paint3d(raw+b"extra", range(4), range(4), 1)


class Staging(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.world = root/"copy"
        self.world.mkdir()
        try:
            db = open_leveldb(self.world/"db",create_if_missing=True)
        except (ImportError, OSError, RuntimeError) as exc:
            self.skipTest(f"Native test backend unavailable: {type(exc).__name__}")
        with closing(db):
            db.put(make_chunk_key(0,0,None,b"-"), bytes(768))
        self.before = _file_manifest(self.world)
        override = patch("core.constants.SESSION_WORLD", self.world)
        override.start()
        self.addCleanup(override.stop)
        self.session = WorldSession()
        self.session.info = SessionInfo(root/"original", self.world, "minecraft:overworld", 42)

    def transaction(self, *steps):
        info = self.session.info
        ctx = dict(session_id=PluginHostAPI._session_id(info),dimension=info.dimension,revision=revision(self.world))
        args = {"steps":list(steps)}
        tx = Transaction(self.session,ctx,"submit_transaction",args,{},1,65536)
        tx.commands, tx.cost = parts(tx.operation,args,{(0,0),(1,0)},set(),{})
        tx.stop = Event()
        self.addCleanup(tx.cleanup)
        return tx

    def test_failed_second_step_and_cancellation(self):
        tx = self.transaction(step("set_biome",chunk=[0,0],biome_id=1),step("set_biome",chunk=[1,0],biome_id=1))
        with self.assertRaisesRegex(Denied, "缺少生物群系"):
            tx.prepare()
        self.assertFalse(tx.root.exists())
        self.assertEqual(_file_manifest(self.world), self.before)
        tx = self.transaction(step("set_biome",chunk=[0,0],biome_id=1))
        tx.prepare()
        tx.stop.set()
        with self.assertRaises(Denied):
            tx.install(tx.stop)
        self.assertEqual(_file_manifest(self.world), self.before)

    def test_ordered_operations_share_one_verified_write(self):
        tx = self.transaction(step("paint_biome", origin=[0,0], size=[2,1], biome_id=1),
                              step("paint_biome", origin=[1,0], size=[2,1], biome_id=2))
        with patch("core.mcp_operations.write_checked", wraps=write_checked) as write:
            tx.prepare()
            write.assert_called_once()
        self.assertEqual(tx.rows[1]["before"], [0,1])
        self.assertEqual(dict(tx.records[0,0])[b"-"][512:516], bytes([1,2,2,0]))
        self.assertEqual(_file_manifest(self.world), self.before)

    def test_preview_race_rejected(self):
        tx = self.transaction(step("set_biome",chunk=[0,0],biome_id=1))
        tx.prepare()
        (self.world/"level.dat").write_bytes(b"manual change")
        manual = _file_manifest(self.world)
        with self.assertRaises(Denied):
            tx.install(tx.stop)
        self.assertEqual(_file_manifest(self.world), manual)
