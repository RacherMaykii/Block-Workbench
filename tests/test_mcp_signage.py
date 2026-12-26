"""Station signage and map batch reads through the host on a disposable DB."""
import base64
from contextlib import closing
import unittest
from unittest.mock import patch

from core import bedrock_nbt as n
from core.bedrock_db import make_chunk_key
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied
from core.mcp_records import _encode
from core.plugin_api import PluginHostAPI
from core.plugin_baseline_files import _file_manifest
from core.world_changes import changed
import test_mcp_reliability as reliability


MID = "-9007199254740993"


def record(kind, x, **fields):
    return _encode(n.NamedTag(n.CompoundTag(id=n.StringTag(kind), x=n.IntTag(x), y=n.IntTag(-1),
                                           z=n.IntTag(2), **fields)))


def layer(name, **states):
    entry = n.CompoundTag(name=n.StringTag("minecraft:"+name), states=n.CompoundTag(states),
                          version=n.IntTag(17959425))
    return BlockStorage(0, [0]*4096, [n.NamedTag(entry)])


class Signage(unittest.TestCase):
    setUpClass = classmethod(reliability.EditFlow.setUpClass.__func__)

    def setUp(self):
        reliability.EditFlow.setUp(self)
        self.tools.api = PluginHostAPI(self.world.parent/"api", session_provider=lambda:self.host.session)
        (self.world/"level.dat").write_bytes(b"test")
        self.host.map_view.selected = {(-1,0)}
        self.host.map_view.map_bounds = (-1,0,0,0)
        item = n.CompoundTag(Name=n.StringTag("minecraft:filled_map"), Damage=n.ShortTag(2),
                             tag=n.CompoundTag(map_name_index=n.IntTag(3),map_uuid=n.LongTag(int(MID))))
        raw = b"".join([
            record("HangingSign",-2, FrontText=n.CompoundTag(Text=n.StringTag("Central\nA")),
                   BackText=n.CompoundTag(Text=n.StringTag("Exit 1"))),
            record("Sign",-4,Text=n.StringTag("Old")),
            record("Sign",3,Text=n.StringTag("Outside")),
            record("GlowItemFrame",-1,Item=item,ItemRotation=n.FloatTag(135)),
            record("ItemFrame",-3,Item=n.CompoundTag(Name=n.StringTag("minecraft:stone"),
                                                     Damage=n.ShortTag(3))),
        ])
        layers = [layer("glow_frame",facing_direction=n.IntTag(4)), layer("water")]
        with closing(open_leveldb(self.world/"db")) as db:
            db.put_batch({
                make_chunk_key(-1,0,None,b"1"):raw,
                make_chunk_key(-1,0,None,b"/\xff"):encode_subchunk(SubchunkData(9,-1,layers)),
                make_chunk_key(-1,0,1,b"1"):record("Sign",-1,Text=n.StringTag("Other dimension")),
                make_chunk_key(0,0,None,b"1"):record("Sign",1,Text=n.StringTag("Not selected")),
                ("map_"+MID).encode():_encode(n.NamedTag(n.CompoundTag(colors=n.ByteArrayTag(bytes(65536))))),
                b"map_2":b"invalid",
            })
        self.before = _file_manifest(self.world)
        self.tools.authorize(["signage","art_read"])

    def read(self, name, **args):
        result = self.call(name,args)
        if isinstance(result,tuple):
            op,current = result
            result = op()
            self.assertTrue(current())
        return result

    def test_sign_text_bounds_and_page_cache(self):
        first = self.read("read_signs",limit=1)
        self.assertEqual(first["total"],2)
        self.assertEqual(first["skipped_records"],1)
        self.assertEqual(first["items"][0]["front_text"],"Old")
        with patch("core.mcp_signage.scan",side_effect=AssertionError):
            second = self.call("read_signs",{"offset":first["next_offset"]})
        sign, = second["items"]
        self.assertEqual((sign["pos"],sign["front_text"],sign["back_text"]),([-2,-1,2],"Central\nA","Exit 1"))
        changed(self.world)
        self.assertIsInstance(self.call("read_signs",{}),tuple)

    def test_frame_to_image(self):
        stone, frame = self.read("read_item_frames")["items"]
        self.assertIsNone(stone["map_id"])
        self.assertEqual(frame["pos"],[-1,-1,2])
        self.assertEqual(frame["map_id"],MID)
        self.assertEqual((frame["facing"],frame["rotation_degrees"]),("west",135))
        self.assertEqual(self.read("read_item_frames",maps_only=True)["items"],[frame])
        batch = self.read("get_map_art_batch",map_ids=[MID,"1","2",MID])
        self.assertEqual([r["status"] for r in batch["items"]],["ok","missing","invalid","ok"])
        self.assertEqual([r.get("image_index") for r in batch["items"]],[0,None,None,0])
        self.assertEqual(batch["image_count"],1)
        self.assertTrue(base64.b64decode(batch["images_base64"][0]).startswith(b"\x89PNG"))
        self.assertEqual(self.before,_file_manifest(self.world))

    def test_permission_boundaries(self):
        op,current = self.call("read_signs",{})
        op()
        self.host.map_view.selected.add((0,0))
        self.assertFalse(current())
        self.tools.authorize(["signage"])
        with self.assertRaises(Denied):
            self.call("get_map_art_batch",{"map_ids":[MID]})
        self.host.map_view.selected.clear()
        self.tools.authorize(["art_read"])
        for name in ("read_signs","read_item_frames"):
            with self.assertRaises(Denied):
                self.call(name,{})
        for ids in ([],[MID]*17,[123],["../map_2"]):
            with self.assertRaises(Denied):
                self.call("get_map_art_batch",{"map_ids":ids})
        self.assertEqual(self.read("get_map_art_batch",map_ids=[MID])["image_count"],1)
