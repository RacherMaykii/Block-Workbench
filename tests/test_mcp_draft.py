"""Cross-request staging on a real, disposable native database."""
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QMessageBox

from core import mcp_operations
from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import CompoundTag, IntTag, NamedTag, StringTag
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, SCOPES
from core.mcp_records import _encode
from core.plugin_baseline_files import _file_manifest
import test_mcp_library_entities as library
import test_mcp_records as records


class DraftFlow(unittest.TestCase):
    setUpClass = classmethod(records.RecordFlow.setUpClass.__func__)
    settle = records.RecordFlow.settle
    read = records.RecordFlow.read
    apply = records.RecordFlow.apply
    seed = library.LibraryActors.seed

    def setUp(self):
        records.RecordFlow.setUp(self)
        self.tools.authorize(SCOPES,"auto",continuous=True)

    def stage(self,op,**args):
        self.call(op,args)
        report = self.settle()
        self.assertEqual(report["status"],"staged",report)
        return report

    def test_continuous_biome_one_batch(self):
        with patch("core.mcp_operations.write_checked",wraps=mcp_operations.write_checked) as write:
            for i in range(100):
                label = 1+i%2
                self.stage("paint_biome",origin=[1,1],size=[1,1],biome_id=label,request_id=f"paint-{i:04}")
                self.assertEqual(self.read("get_biome",pos=[1,1])["biome_id"],label)
            self.assertEqual(self.read("get_edit_session")["steps"],100)
            retry = dict(origin=[1,1],size=[1,1],biome_id=1,request_id="paint-0000")
            self.assertTrue(self.call("paint_biome",retry)["replayed"])
            token = self.call("paint_biome",retry)["patch_id"]
            self.assertEqual(self.read("get_patch_status",patch_id=token)["status"],"staged")
            with self.assertRaises(Denied):
                self.call("paint_biome",dict(retry,biome_id=3))
            self.assertEqual(self.read("get_edit_session")["steps"],100)
            self.assertEqual(self.read("preview_edit_session",limit=3)["next_offset"],3)
            self.assertEqual(self.read("read_biome_region",origin=[0,1],size=[2,1])["biome_ids"],[0,2])
            self.stage("undo_edit_step")
            self.assertEqual(self.read("get_biome",pos=[1,1])["biome_id"],1)
            self.stage("redo_edit_step")
            self.call("commit_edit_session",{})
            self.assertEqual(self.settle()["status"],"pending_review")
            self.edits.dialog.reject()
            write.assert_not_called()
            self.assertEqual(_file_manifest(self.world),self.before)
            token = self.apply("commit_edit_session",request_id="final-0001")
            write.assert_called_once()
            self.assertEqual(len(write.call_args.args[1]),1)
        self.assertFalse(self.edits.draft_path().exists())
        self.assertTrue(self.call("commit_edit_session",dict(request_id="final-0001"))["replayed"])
        self.assertEqual(len(self.edits.past),1)
        self.assertEqual(self.read("get_biome",pos=[1,1])["biome_id"],2)
        self.apply("undo_patch",patch_id=token)
        self.assertEqual(_file_manifest(self.world),self.before)

    def test_overlay_blocks_and_readback(self):
        from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
        air = NamedTag(CompoundTag(name=StringTag("minecraft:air"),states=CompoundTag(),version=IntTag(1)))
        stone = NamedTag(CompoundTag(name=StringTag("minecraft:stone"),states=CompoundTag(),version=IntTag(1)))
        storage = BlockStorage(1,[1]+[0]*4095,[air,stone])
        data = {make_chunk_key(0,0,None,b"/\0"):encode_subchunk(SubchunkData(9,0,[storage])),
                make_chunk_key(0,0,None,b"+"):(65).to_bytes(2,"little")+bytes(510)+b"biomes",
                make_chunk_key(0,0,None,b","):b")",
                make_chunk_key(0,0,None,b"6"):b"\x02\0\0\0"}
        with closing(open_leveldb(self.world/"db")) as db:
            db.delete(bytes(8)+b"-")
            db.put_batch(data)
        before = _file_manifest(self.world)
        for x in (5,6,7):
            self.stage("set_block",pos=[x,0,6],block="minecraft:stone")
        self.stage("set_block",pos=[6,0,6],block="minecraft:air")
        query = dict(origin=[5,0,6],size=[3,1,1])
        preview = self.read("read_region",**query)
        self.assertEqual(preview["indices"],[0,1,0])
        self.assertEqual(self.read("get_block",pos=[6,0,6])["state"]["name"],"minecraft:air")
        self.assertIn("png_base64",self.read("preview_edit_session"))
        self.assertEqual(before,_file_manifest(self.world))
        token = self.apply("commit_edit_session")
        self.assertEqual(self.read("read_region",**query),preview)
        self.apply("undo_patch",patch_id=token)
        self.assertEqual(before,_file_manifest(self.world))

    def test_process_exit_after_durable_step(self):
        child = """
import os,sys,threading
from pathlib import Path
from types import SimpleNamespace
from core import constants
from core.session import SessionInfo
from core.mcp_draft import DraftTask
from core.mcp_operations import parts
from core.plugin_api import PluginHostAPI
from core.world_changes import revision
world = constants.SESSION_WORLD = Path(sys.argv[1])
info = SessionInfo(world.parent/'original',world,'minecraft:overworld',42)
ctx = dict(session_id=PluginHostAPI._session_id(info),dimension=info.dimension,revision=revision(world))
args = dict(chunk=[0,0],biome_id=1,request_id='crash-001')
tx = DraftTask(SimpleNamespace(info=info,lock=threading.RLock()),ctx,'set_biome',args,{},1,262144)
tx.grant,tx.draft,tx.token,tx.allowed = sys.argv[2],None,'1'*32,{(0,0)}
tx.commands,tx.cost = parts(tx.operation,args,tx.allowed,set(),{})
tx.prepare()
tx.publish()
os._exit(77)
"""
        result = subprocess.run([sys.executable,"-B","-c",child,str(self.world),self.edits.request_grant()],
                                cwd=Path(__file__).resolve().parents[1],timeout=30)
        self.assertEqual(result.returncode,77)
        self.assertTrue(self.read("get_edit_session")["recoverable"])
        self.stage("resume_edit_session")
        replay = self.call("set_biome",dict(chunk=[0,0],biome_id=1,request_id="crash-001"))
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["patch_id"],"1"*32)
        self.assertEqual(self.read("get_biome",pos=[1,1])["biome_id"],1)
        self.assertEqual(self.before,_file_manifest(self.world))

    @unittest.skipUnless(os.environ.get("BW_MCP_SOAK")=="1","Run with BW_MCP_SOAK=1")
    def test_full_log_recovery_and_single_commit(self):
        with patch("core.mcp_operations.write_checked",wraps=mcp_operations.write_checked) as write:
            for i in range(512):
                self.stage("paint_biome",origin=[i%16,(i//16)%16],size=[1,1],biome_id=1+i//256,
                           request_id=f"loop-{i:04d}")
            self.call("paint_biome",dict(origin=[0,0],size=[1,1],biome_id=3))
            self.assertEqual(self.settle()["status"],"failed")
            self.assertEqual(self.before,_file_manifest(self.world))
            self.bridge.disconnect_client()
            self.tools.authorize(SCOPES,"auto",continuous=True)
            self.stage("resume_edit_session")
            self.assertEqual(self.read("get_edit_session")["steps"],512)
            self.stage("undo_edit_step")
            self.assertEqual(self.read("get_biome",pos=[15,15])["biome_id"],1)
            self.stage("redo_edit_step")
            write.assert_not_called()
            token = self.apply("commit_edit_session")
            write.assert_called_once()
            self.assertEqual(len(write.call_args.args[1]),1)
            self.assertEqual(self.read("get_biome",pos=[15,15])["biome_id"],2)
            self.apply("undo_patch",patch_id=token)
            self.assertEqual(self.before,_file_manifest(self.world))

    def test_recover_selection_and_discard(self):
        self.stage("begin_edit_session")
        self.stage("set_biome",chunk=[0,0],biome_id=1)
        self.stage("set_biome",chunk=[0,0],biome_id=2)
        self.stage("undo_edit_step")
        self.bridge.disconnect_client()
        self.assertIsNone(self.edits.draft)
        self.host.map_view.selected = {(1,0)}
        self.tools.authorize(SCOPES,"review")
        self.call("resume_edit_session",{})
        self.assertEqual(self.settle()["status"],"failed")
        self.host.map_view.selected = {(0,0)}
        self.tools.authorize(SCOPES,"review")
        self.stage("resume_edit_session")
        self.assertEqual(self.read("get_biome",pos=[1,1])["biome_id"],1)
        self.stage("redo_edit_step")
        self.assertEqual(self.read("get_biome",pos=[1,1])["biome_id"],2)
        with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Yes):
            self.assertEqual(self.call("discard_edit_session",{})["status"],"discarded")
        self.assertFalse(self.edits.draft_path().exists())
        self.assertEqual(_file_manifest(self.world),self.before)

    def test_disconnected_local_discard_only(self):
        self.stage("set_biome",chunk=[0,0],biome_id=1)
        self.bridge.disconnect_client()
        with self.assertRaises(Denied):
            self.edits.discard()
        with patch.object(QMessageBox,"question",return_value=QMessageBox.StandardButton.Yes):
            self.assertEqual(self.edits.discard(local=True)["status"],"discarded")
        self.assertFalse(self.edits.draft_path().exists())
        self.assertEqual(self.before,_file_manifest(self.world))

    def test_record_overlay_and_branch(self):
        before = self.seed()
        actor = self.read("list_entities",chunk=[0,0])["items"][0]
        self.stage("set_entity_name",chunk=[0,0],entity_id=actor["entity_id"],name="Draft")
        current = self.read("list_entities",chunk=[0,0])["items"][0]
        self.assertEqual(current["name"],"Draft")
        self.stage("set_entity_name_visible",chunk=[0,0],entity_id=current["entity_id"],visible=True)
        self.stage("undo_edit_step")
        self.stage("add_objective",objective="draft")
        self.assertEqual(self.read("get_edit_session")["redo"],0)
        self.stage("set_score",objective="draft",scoreboard_id=self.sid,score=9)
        self.assertEqual(self.read("get_scores",objective="draft")["items"][0]["score"],9)
        pid = self.read("list_players")["items"][0]["player_id"]
        self.stage("set_inventory_count",player_id=pid,slot=0,count=1,expected_item="minecraft:stone",expected_count=3)
        self.assertEqual(self.read("get_inventory",player_id=pid)["items"][0]["count"],1)
        self.stage("set_biome",chunk=[0,0],biome_id=1)
        self.assertEqual(before,_file_manifest(self.world))
        token = self.apply("commit_edit_session")
        self.assertEqual(self.read("list_entities",chunk=[0,0])["items"][0]["name"],"Draft")
        self.assertEqual(self.read("get_scores",objective="draft")["items"][0]["score"],9)
        self.apply("undo_patch",patch_id=token)
        self.assertEqual(before,_file_manifest(self.world))

    def test_overlay_paste_copy_recovery(self):
        self.host.map_view.selected = {(0,0),(1,0)}
        self.tools.authorize(SCOPES,"auto",continuous=True)
        block = NamedTag(CompoundTag(name=StringTag("minecraft:stone"),states=CompoundTag(),version=IntTag(18168865)))
        raw = bytes([9,1,0,0])+_encode(block)
        with closing(open_leveldb(self.world/"db")) as db:
            db.put(make_chunk_key(0,0,None,b"/\x00"),raw)
        before = _file_manifest(self.world)
        self.stage("set_biome",chunk=[0,0],biome_id=1)
        self.call("copy_chunks",dict(chunk=[0,0],size=[1,1],title="copy"))
        self.assertEqual(self.settle()["status"],"copied",self.edits.report)
        self.stage("paste_chunks",chunk=[1,0],package_id=self.edits.report["package_id"])
        self.assertEqual(self.read("get_block",pos=[16,0,0])["state"]["name"],"minecraft:stone")
        self.assertEqual(self.read("read_region",origin=[16,0,0],size=[2,1,1])["indices"],[0,0])
        self.assertEqual(self.read("get_biome",pos=[16,0])["biome_id"],1)
        self.stage("delete_chunks",chunk=[0,0],size=[1,1])
        self.assertIn("unknown",self.read("get_block",pos=[0,0,0]))
        self.bridge.disconnect_client()
        self.tools.authorize(SCOPES,"auto")
        self.stage("resume_edit_session")
        self.assertEqual(self.read("get_block_statistics",origin=[16,0,0],size=[2,1,1])["counts"]["minecraft:stone"],2)
        token = self.apply("commit_edit_session")
        self.assertIn("unknown",self.read("get_block",pos=[0,0,0]))
        self.assertEqual(self.read("get_biome",pos=[16,0])["biome_id"],1)
        self.apply("undo_patch",patch_id=token)
        self.assertEqual(_file_manifest(self.world),before)

    def test_atomic_failure_and_corrupt_replay(self):
        self.stage("set_biome",chunk=[0,0],biome_id=1)
        path = self.edits.draft_path()
        saved = path.read_bytes()
        with patch("core.mcp_journal._atomic",side_effect=OSError("disk full")):
            self.call("set_biome",dict(chunk=[0,0],biome_id=2))
            self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual(path.read_bytes(),saved)
        self.assertEqual(self.read("get_biome",pos=[0,0])["biome_id"],1)
        with patch("core.mcp_operations.write_checked",side_effect=Denied("L0")):
            self.call("commit_edit_session",{})
            self.assertEqual(self.settle()["status"],"pending_review")
            self.edits.dialog.accept()
            self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual(_file_manifest(self.world),self.before)
        self.bridge.disconnect_client()
        data = json.loads(saved)
        data["payload"]["steps"][0]["args"]["biome_id"] = 3
        path.write_text(json.dumps(data))
        self.tools.authorize(SCOPES,"review")
        self.call("resume_edit_session",{})
        self.assertEqual(self.settle()["status"],"failed")
        self.assertIsNone(self.edits.draft)

    def test_external_edit_during_review(self):
        self.stage("set_biome",chunk=[0,0],biome_id=1)
        self.call("commit_edit_session",{})
        self.assertEqual(self.settle()["status"],"pending_review")
        (self.world/"levelname.txt").write_bytes(b"other")
        expected = _file_manifest(self.world)
        self.edits.dialog.accept()
        self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual(_file_manifest(self.world),expected)
        self.assertEqual(self.read("get_edit_session")["steps"],1)
