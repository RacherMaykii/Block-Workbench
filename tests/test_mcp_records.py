"""Host MCP records, exercised through real staging, review, and native DB reads."""
import base64
from contextlib import closing
import struct
import unittest
from unittest.mock import patch

from core import mcp_journal, scoreboard_tools
from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ListTag, NamedTag, StringTag
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, SCOPES, WORLD_WRITES
from core.mcp_records import _encode, _slice
from core.player_data import LOCAL_PLAYER_KEY
from core.plugin_api import PluginHostAPI
from core.plugin_baseline_files import _file_manifest
import test_mcp_reliability as reliability


class RecordFlow(unittest.TestCase):
    setUpClass = classmethod(reliability.EditFlow.setUpClass.__func__)
    settle = reliability.EditFlow.settle

    def setUp(self):
        reliability.EditFlow.setUp(self)
        self.tools.api = PluginHostAPI(self.world.parent/"api",session_provider=lambda:self.host.session)
        self.tools.authorize(SCOPES,"auto")
        payload = _encode(NamedTag(CompoundTag(Difficulty=IntTag(1),GameType=IntTag(0),
                          daylightCycle=ByteTag(1),Untouched=StringTag("keep"))))
        (self.world/"level.dat").write_bytes(struct.pack("<ii",10,len(payload))+payload)
        (self.world/"levelname.txt").write_bytes(b"custom")
        inv = ListTag([CompoundTag(Slot=ByteTag(0),Count=ByteTag(3),Name=StringTag("minecraft:stone"),
                                    tag=CompoundTag(Custom=StringTag("keep")))],10)
        player = NamedTag(CompoundTag(Inventory=inv,Other=IntTag(9)))
        board = scoreboard_tools._empty_scoreboard()
        identity = scoreboard_tools.add_subject(board.compound,"fake","test")
        self.sid = str(identity["ScoreboardId"].py_int)
        with closing(open_leveldb(self.world/"db")) as db:
            db.put_batch({LOCAL_PLAYER_KEY:_encode(player), b"player_bad":b"bad",
                          b"scoreboard":_encode(board)})
        self.before = _file_manifest(self.world)

    def read(self, name, **args):
        result = self.call(name,args)
        if isinstance(result,tuple):
            op,current = result
            result = op()
            self.assertTrue(current())
        return result

    def apply(self, operation, **args):
        report = self.call(operation,args)
        self.assertEqual(self.settle()["status"],"pending_review",self.edits.report)
        self.assertTrue(self.edits.dialog.isVisible())
        self.edits.dialog.accept()
        self.assertEqual(self.settle()["status"],"applied",self.edits.report)
        return report["patch_id"]

    def test_review_score_without_loaded_map(self):
        self.host.map_view.selected.clear()
        self.host.map_view.map_bounds = None
        self.tools.authorize(["scores","score_write"], "review")
        token = self.apply("add_objective", objective="no_map")
        self.assertIn("no_map", str(self.read("list_objectives")))
        self.apply("undo_patch", patch_id=token)
        self.assertEqual(_file_manifest(self.world), self.before)

    def test_permissions_and_nested_writes(self):
        self.tools.authorize(SCOPES)
        self.assertFalse(set(WORLD_WRITES) & self.tools.catalog().keys())
        self.tools.authorize(self.scopes,"auto")
        for key in ("get_inventory","get_world_health","list_objectives","list_ticking_areas",*WORLD_WRITES):
            self.assertNotIn(key,self.tools.catalog())
        with self.assertRaises(Denied):
            self.call("submit_transaction",{"steps":[dict(operation="add_objective",args={"objective":"test"})]})
        self.tools.authorize(SCOPES,"auto")
        self.host._score_pending = True
        with self.assertRaises(Denied):
            self.call("add_objective",{"objective":"test"})

    def test_inventory_expected_and_preserved(self):
        player,bad = self.read("list_players")["items"]
        self.assertTrue(player["local"])
        self.assertEqual(self.read("get_inventory",player_id=bad["player_id"])["status"],"unsupported")
        args = dict(player_id=player["player_id"],slot=0,count=2,expected_item="minecraft:stone",expected_count=3)
        self.call("set_inventory_count",dict(args,player_id=bad["player_id"]))
        self.assertEqual(self.settle()["status"],"failed")
        self.call("set_inventory_count",dict(args,expected_count=4))
        self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual(_file_manifest(self.world),self.before)
        token = self.apply("set_inventory_count",**args)
        self.assertEqual(self.read("get_inventory",player_id=player["player_id"])["items"][0]["count"],2)
        self.apply("undo_patch",patch_id=token)
        self.assertEqual(_file_manifest(self.world),self.before)

    def test_review_refusal_and_revoke(self):
        for revoke in (False, True):
            self.tools.authorize(SCOPES,"auto")
            self.call("set_level_settings",{"fields":{"SpawnX":10}})
            self.assertEqual(self.settle()["status"],"failed")
            self.call("set_level_settings",{"fields":{"GameType":1}})
            self.assertEqual(self.settle()["status"],"pending_review")
            if revoke:
                self.bridge.disconnect_client()
            else:
                self.edits.dialog.reject()
            self.assertIsNone(self.edits.active)
            self.assertEqual(_file_manifest(self.world),self.before)

    def test_independent_write_scopes(self):
        for action,(required,_,_) in WORLD_WRITES.items():
            for missing in required:
                self.tools.authorize(set(SCOPES)-{missing},"auto")
                self.assertNotIn(action,self.tools.catalog())

    def test_give_map_empty_only(self):
        self.apply("import_map_art",rgba_base64=base64.b64encode(bytes(65536)).decode())
        mid = self.edits.report["map_ids"][0]
        pid = self.read("list_players")["items"][0]["player_id"]
        self.call("give_map_to_player",dict(player_id=pid,slot=0,map_id=mid))
        self.assertEqual(self.settle()["status"],"failed")
        self.apply("give_map_to_player",player_id=pid,slot=2,map_id=mid)
        rows = self.read("get_inventory",player_id=pid)["items"]
        self.assertEqual([(i["slot"],i["name"]) for i in rows],[(0,"minecraft:stone"),(2,"minecraft:filled_map")])

    def test_score_links(self):
        self.apply("add_objective",objective="points")
        self.apply("set_score",objective="points",scoreboard_id=self.sid,score=-10)
        self.assertEqual(self.read("get_scores",objective="points")["items"][0]["score"],-10)
        self.call("remove_objective",{"objective":"points"})
        self.assertEqual(self.settle()["status"],"failed")
        self.apply("remove_score",objective="points",scoreboard_id=self.sid)
        self.assertFalse(self.read("list_score_subjects")["items"][0]["linked"])
        self.apply("remove_objective",objective="points")
        self.assertEqual(self.read("list_objectives")["total"],0)

    def test_area_and_health(self):
        self.call("add_ticking_area",dict(name="far",min=[0,0],max=[16,1]))
        self.assertEqual(self.settle()["status"],"failed")
        self.apply("add_ticking_area",name="home",min=[0,0],max=[15,15])
        self.assertEqual(self.read("get_world_health")["ticking_area"],1)
        area = self.read("list_ticking_areas")["items"][0]
        self.apply("remove_ticking_area",area_id=area["area_id"])
        self.assertEqual(self.read("list_ticking_areas")["total"],0)

    def test_level_preview_and_history(self):
        for fields in ({},{"RandomSeed":42},{"commandsEnabled":1},{"GameType":True},{"Difficulty":4}):
            with self.assertRaises(Denied):
                self.call("set_level_settings",{"fields":fields})
        token = self.call("set_level_settings",dict(fields={"Difficulty":3,"daylightCycle":0},dry_run=True))
        self.assertEqual(self.settle()["status"],"preview_ready",self.edits.report)
        token = {"patch_id":token["patch_id"]}
        self.assertEqual(self.call("preview_patch",token)["total"],2)
        self.assertEqual(_file_manifest(self.world),self.before)
        self.call("commit_patch",token)
        self.assertEqual(self.edits.report["status"],"pending_review")
        self.edits.dialog.accept()
        self.assertEqual(self.settle()["status"],"applied",self.edits.report)
        self.assertEqual(self.read("get_level_settings")["fields"]["Difficulty"],3)
        self.assertEqual([r for r in self.before if r["path"]!="level.dat"],
                         [r for r in _file_manifest(self.world) if r["path"]!="level.dat"])
        undo = self.apply("undo_patch",**token)
        self.assertEqual(_file_manifest(self.world),self.before)
        self.apply("redo_patch",patch_id=undo)
        self.assertEqual(self.read("get_level_settings")["fields"]["daylightCycle"],0)

    def test_level_crash_after_replace(self):
        self.call("set_level_settings",dict(fields={"Difficulty":2},request_id="world-config"))
        self.assertEqual(self.settle()["status"],"pending_review")
        with patch.object(mcp_journal,"complete",side_effect=OSError):
            self.edits.dialog.accept()
            self.assertEqual(self.settle()["status"],"failed")
        sid = self.tools.grant[0]
        mcp_journal.recover(self.world,sid)
        self.tools.authorize(SCOPES,"auto")
        self.assertEqual(self.call("get_request_status",{"request_id":"world-config"})["status"],"applied")
        self.assertEqual(self.read("get_level_settings")["fields"]["Difficulty"],2)

    def test_biome_surface_height_and_selection(self):
        self.assertEqual(self.read("get_biome",pos=[0,0])["source"],"legacy2d")
        self.assertIsNone(self.read("get_biome",pos=[0,0],y=320)["biome_id"])
        with self.assertRaises(Denied):
            self.call("read_biome_region",dict(origin=[15,0],size=[2,1]))
        raw = bytes(512)+bytes([1])+struct.pack("<i",6)+bytes([255])*24
        with closing(open_leveldb(self.world/"db")) as db:
            db.put(make_chunk_key(0,0,None,b"+"),raw)
        self.assertEqual(self.read("get_biome",pos=[0,0])["biome_id"],6)
        self.assertEqual(self.read("read_biome_region",origin=[0,0],size=[2,2],y=70)["biome_ids"],[6]*4)
        self.assertTrue(self.read("list_biomes")["items"])
        raw = bytes(512)+bytes([3])+struct.pack("<I",2)+bytes(508)+struct.pack("<iii",2,5,7)
        self.assertEqual(_slice(raw,"minecraft:overworld",-63)[:2],[7,5])
        self.assertEqual(_slice(raw,"minecraft:overworld",-64)[0],5)
