"""MCP session recovery, retry, preview and bounded LevelDB scans."""
import base64
import json
import os
from contextlib import closing
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import delete

from core import constants, mcp_journal, session
from core.bedrock_db import make_chunk_key
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, MUTATIONS, validate
from core.mcp_operations import get_chunks
from core.plugin_baseline_files import _file_manifest
from core.world_changes import revision
from ui.mcp_bridge import LocalBridge


CRASH = """
import os,sys,threading
from pathlib import Path
from types import SimpleNamespace
from core import constants
from core.mcp_edits import Transaction
from core.plugin_baseline_files import _file_manifest
from core.plugin_api import PluginHostAPI
world = constants.SESSION_WORLD = Path(sys.argv[1])
info = SimpleNamespace(original_path=world.parent/'original', world_path=world, opened_at=42,
                       dimension='minecraft:overworld',safe_operation_mode=True)
ctx = dict(session_id=PluginHostAPI._session_id(info),dimension=info.dimension,revision='')
tx = Transaction(SimpleNamespace(info=info,lock=threading.RLock()),ctx,'set_block',{}, {},1,4096)
tx.root = world.parent/'.mcp-test'
tx.stage = tx.root/'verified'
tx.before,tx.after = _file_manifest(world),_file_manifest(tx.stage)
tx.receipt = dict(grant='same',payload='edit',result=dict(request_id='retry-101',status='applied'))
rename = Path.rename
def interrupted(src,dst):
    if sys.argv[2]=='before':
        os._exit(77)
    rename(src,dst)
    if sys.argv[2]=='between' or src==tx.stage/'db':
        os._exit(77)
Path.rename = interrupted
tx.install(threading.Event())
"""


class CrashRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.world = root/"world"
        self.stage = root/".mcp-test"/"verified"
        for directory, value in [(self.world,b"old"),(self.stage,b"new")]:
            (directory/"db").mkdir(parents=True)
            (directory/"level.dat").write_bytes(b"info")
            (directory/"db"/"LOCK").touch()
            (directory/"db"/"record").write_bytes(value)
        paths = patch.multiple(session, CURRENT_SESSION=root, SESSION_WORLD=self.world, SESSION_FILE=root/"session.json",
                               ensure_app_dirs=lambda:None)
        paths.start()
        self.addCleanup(paths.stop)
        current = session.WorldSession()
        current.info = session.SessionInfo(root/"original",self.world,"minecraft:overworld",42)
        current._write_session()

    def crash(self, point):
        proc = subprocess.run([sys.executable,"-B","-c",CRASH,str(self.world),point],
                              cwd=Path(__file__).resolve().parents[1], timeout=30)
        self.assertEqual(proc.returncode,77)
        self.assertTrue(mcp_journal.pending(self.world).exists())
        self.entry = json.loads(mcp_journal.pending(self.world).read_text())

    def restore(self, expected):
        session.WorldSession().recover()
        self.assertEqual((self.world/"db"/"record").read_bytes(),expected)
        self.assertFalse(mcp_journal.pending(self.world).exists())
        result = mcp_journal.lookup(self.world,self.entry["session"],"retry-101","same")
        self.assertEqual(bool(result),expected==b"new")

    def test_before_first_rename(self):
        self.crash("before")
        self.restore(b"old")

    def test_between_renames(self):
        self.crash("between")
        self.assertFalse((self.world/"db").exists())
        self.restore(b"old")

    def test_installed_before_receipt(self):
        snapshot = self.world.parent/"snapshot"/"metadata.json"
        snapshot.parent.mkdir()
        snapshot.write_text("{}")
        self.crash("after")
        self.restore(b"new")
        self.assertFalse(snapshot.exists())

    def test_damaged_backup_blocks_discard_and_save(self):
        self.crash("between")
        backup = self.stage.parent/"previous"/"record"
        backup.write_bytes(b"damaged")
        s = session.WorldSession()
        for action in (s.recover, s.clear_temporary_session, s.save_to_original):
            with self.assertRaises(Denied):
                action()
        self.assertEqual(backup.read_bytes(),b"damaged")
        self.assertTrue(mcp_journal.pending(self.world).exists())


class EditFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        world = self.world = root/"world"
        world.mkdir()
        override = patch.object(constants,"SESSION_WORLD",world)
        override.start()
        self.addCleanup(override.stop)
        try:
            db = open_leveldb(world/"db",create_if_missing=True)
        except (ImportError, OSError, RuntimeError) as exc:
            self.skipTest(f"Test backend unavailable: {exc}")
        with closing(db):
            db.put(make_chunk_key(0,0,None,b"-"),bytes(768))
        self.before = _file_manifest(world)
        host = self.host = QWidget()
        self.addCleanup(delete,host)
        host.dimension = "minecraft:overworld"
        info = session.SessionInfo(root/"original",world,host.dimension,42)
        host.session = SimpleNamespace(info=info,lock=threading.RLock())
        host.session_info = lambda:info
        host.map_view = SimpleNamespace(selected={(0,0)},map_bounds=(0,0,0,0))
        host.more_functions_page = SimpleNamespace(tasks_running=lambda:False)
        host.biome_view = SimpleNamespace(has_changes=lambda:False)
        host.rendering = host._preview_partial = False
        host.content_busy = lambda:False
        host.render_step = 1
        host.status = host.progress = host.set_loading = Mock()
        self.bridge = LocalBridge(host)
        self.edits = self.bridge.edits
        self.edits.refresh = Mock()
        self.addCleanup(self.edits.reset)
        self.tools = self.bridge.tools
        self.call = self.tools.request
        self.scopes = {"selection","blocks"}
        self.tools.authorize(self.scopes,"auto")
        self.args = dict(chunk=[0,0],biome_id=1,dry_run=True,request_id="test-0001")

    def settle(self):
        until = time.monotonic()+15
        while self.bridge.job and time.monotonic()<until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(self.bridge.job)
        return self.edits.report

    def preview(self):
        result = self.call("set_biome",self.args)
        self.assertEqual(self.call("set_biome",self.args)["patch_id"],result["patch_id"])
        report = self.settle()
        self.assertEqual(report["status"],"preview_ready",report)
        self.assertEqual(_file_manifest(self.world),self.before)
        self.assertEqual(self.tools.spent,0)
        return {"patch_id":result["patch_id"]}

    def test_commit_retry_and_reconnect(self):
        token = self.preview()
        self.assertEqual(self.call("preview_patch",token)["total"],1)
        self.assertTrue(self.call("compare_patch",token)["png_base64"])
        self.call("commit_patch",token)
        self.assertEqual(self.settle()["status"],"applied")
        self.assertEqual(self.tools.spent,4096)
        self.assertEqual(len(self.edits.past),1)
        after = revision(self.world)
        self.bridge.disconnect_client()
        with self.assertRaises(Denied):
            self.call("get_request_status",{"request_id":"test-0001"})
        self.tools.authorize(self.scopes,"review")
        retry = self.call("set_biome",self.args)
        self.assertTrue(retry["replayed"])
        self.assertEqual(retry["patch_id"],token["patch_id"])
        self.assertEqual(self.call("get_request_status",{"request_id":"test-0001"})["status"],"applied")
        with self.assertRaises(Denied):
            self.call("set_biome",dict(self.args,biome_id=2))
        self.host.map_view.selected.add((1,0))
        self.tools.authorize(self.scopes,"auto")
        with self.assertRaises(Denied):
            self.call("set_biome",self.args)
        self.assertEqual(revision(self.world),after)

    def test_cancel_expire_and_disconnect(self):
        for i, stop in enumerate((lambda:self.call("cancel_patch",token),self.edits.expiry.timeout.emit,
                                  self.bridge.disconnect_client)):
            self.args["request_id"] = f"stop-000{i}"
            token = self.preview()
            folder = self.edits.active.root
            stop()
            self.assertIsNone(self.edits.active)
            self.assertFalse(folder.exists())
            with self.assertRaises(Denied):
                self.call("commit_patch",token)

    def test_conflict_not_overwritten(self):
        token = self.preview()
        (self.world/"level.dat").write_bytes(b"changed")
        self.call("commit_patch",token)
        self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual((self.world/"level.dat").read_bytes(),b"changed")
        self.assertEqual(self.tools.spent,0)

    def test_undo_redo_with_nested_files(self):
        nested = self.world/"packs"/"sample"
        nested.mkdir(parents=True)
        (nested/"meta").write_bytes(b"also preserved")
        self.before = _file_manifest(self.world)
        self.call("commit_patch",self.preview())
        self.assertEqual(self.settle()["status"],"applied")
        applied = _file_manifest(self.world)
        for operation,expected in [("undo_patch",self.before),("redo_patch",applied)]:
            token = self.edits.report["patch_id"]
            self.call(operation,{"patch_id":token})
            self.assertEqual(self.settle()["status"],"applied",self.edits.report)
            self.assertEqual(_file_manifest(self.world),expected)

    def test_art_still_needs_review(self):
        self.tools.authorize(self.scopes | {"art_read","art_write"},"auto")
        args = dict(dry_run=True,request_id="insert-map",rgba_base64=base64.b64encode(bytes(65536)).decode())
        result = self.call("import_map_art",args)
        self.assertEqual(self.settle()["status"],"preview_ready",self.edits.report)
        self.call("commit_patch",{"patch_id":result["patch_id"]})
        self.assertEqual(self.edits.report["status"],"pending_review")
        self.edits.dialog.accept()
        first = self.settle()
        self.assertEqual(first["status"],"applied",first)
        self.tools.authorize(self.scopes | {"art_read","art_write"},"auto")
        self.assertEqual(self.call("import_map_art",args)["map_ids"],first["map_ids"])
        self.assertEqual(len(self.edits.past),1)

    def test_capabilities_and_validation(self):
        limits = self.call("get_capabilities",{})["limits"]
        self.assertNotIn("paste_chunks",limits["transaction_tools"])
        self.assertIn("set_biome",limits["staged_tools"])
        for arg in [dict(self.args,dry_run=1),dict(self.args,request_id="../123456")]:
            with self.assertRaises(Denied):
                self.call("set_biome",arg)
        with self.assertRaises(Denied):
            validate({"steps":[{"operation":"set_biome","args":self.args}]},
                     MUTATIONS["submit_transaction"]["inputSchema"])

    def test_prefix_scan_matches_full_scan(self):
        with closing(open_leveldb(self.world/"db")) as db:
            if not hasattr(db,"iterate_prefix"):
                self.skipTest("Backend without prefix scans")
            db.put_batch({make_chunk_key(-1,0,None,b"/\xff"):b"\x00b",
                          make_chunk_key(-1,0,1,b"-"):b"other dimension",
                          b"digp"+bytes(8):b"entity",
                          **{make_chunk_key(x,0,None,b"-"):b"x" for x in range(1,301)}})
        args = (self.world,{(0,0),(-1,0)},lambda:None)
        with patch("core.leveldb_backend.BWNativeBackend.iterate",side_effect=AssertionError("full scan")):
            actual = get_chunks(*args,radius=2)
        with patch("core.leveldb_backend.BWNativeBackend.iterate_prefix",None):
            self.assertEqual(actual,get_chunks(*args,radius=2))
        self.assertEqual(actual[0,0][b"digp"],b"entity")
        self.assertEqual(actual[-1,0],{b"/\xff":b"\x00b"})
