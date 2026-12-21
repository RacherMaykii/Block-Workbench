"""Reviewed disk library and actor workflows using isolated native DB copies."""
from contextlib import closing
import os
import unittest
from unittest.mock import Mock, patch

from core import chunk_package, constants
from core.bedrock_nbt import ByteTag, CompoundTag, FloatTag, ListTag, LongTag, NamedTag, StringTag
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, DISK_ACTIONS, SCOPES
from core.mcp_records import _encode
from core.plugin_baseline_files import _file_manifest
import test_mcp_records as records


class LibraryActors(unittest.TestCase):
    setUpClass = classmethod(records.RecordFlow.setUpClass.__func__)
    settle = records.RecordFlow.settle
    read = records.RecordFlow.read
    apply = records.RecordFlow.apply

    def setUp(self):
        records.RecordFlow.setUp(self)
        self.host.refresh_library = Mock()
        self.root = self.world.parent/"library"
        self.root.mkdir()
        for module in (constants, chunk_package):
            override = patch.object(module, "CHUNK_LIBRARY", self.root)
            override.start()
            self.addCleanup(override.stop)
        setup = patch.object(chunk_package, "ensure_app_dirs", lambda:None)
        setup.start()
        self.addCleanup(setup.stop)

    def store(self):
        block = NamedTag(CompoundTag(name=StringTag("minecraft:stone"),states=CompoundTag()))
        raw = bytes([9,1,0,0])+_encode(block)
        self.clip = {(0,0):{b"/\x00":raw, b"-":bytes(768)}}
        token = "a"*32
        self.edits.library[token] = dict(package_id=token, title="sample", chunk=[0,0],
                                         size=[1,1], records=self.clip)
        self.apply("store_library_package",package_id=token)
        return self.edits.report["library_id"]

    def test_library_round_trip(self):
        handle = self.store()
        self.apply("rename_library_package",library_id=handle,title="example")
        updated = self.edits.report["library_id"]
        self.assertNotEqual(updated,handle)
        self.call("archive_library_package",{"library_id":handle})
        self.assertEqual(self.settle()["status"],"failed")
        self.apply("archive_library_package",library_id=updated)
        self.assertEqual(self.read("list_library_packages")["total"],0)
        archived = self.read("list_library_packages",archived=True)["items"][0]
        self.assertEqual(archived["title"],"example")
        self.apply("restore_library_package",library_id=archived["library_id"])
        self.bridge.disconnect_client()
        self.tools.authorize(SCOPES,"auto")
        self.assertFalse(self.edits.library)
        handle = self.read("list_library_packages")["items"][0]["library_id"]
        self.apply("load_library_package",library_id=handle)
        self.assertEqual(self.edits.library[self.edits.report["package_id"]]["records"],self.clip)
        self.assertFalse(self.edits.past)
        self.assertEqual(_file_manifest(self.world),self.before)

    def test_library_cancel_injection_and_conflict(self):
        handle = self.store()
        args = dict(library_id=handle)
        folder = next(self.root.iterdir())
        before = (folder/"metadata.json").read_bytes()
        self.call("archive_library_package",dict(args,dry_run=True))
        self.assertEqual(self.settle()["status"],"preview_ready")
        self.bridge.disconnect_client()
        self.tools.authorize(SCOPES,"auto")
        self.call("rename_library_package",dict(args,title="new"))
        self.assertEqual(self.settle()["status"],"pending_review")
        with patch("core.mcp_library._atomic",side_effect=PermissionError("read only")):
            self.edits.dialog.accept()
            self.assertEqual(self.settle()["status"],"failed")
        target = folder.parent.with_name(".chunk_library_archive")/folder.name
        target.mkdir(parents=True)
        self.call("archive_library_package",args)
        self.assertEqual(self.settle()["status"],"failed")
        self.assertTrue(target.exists())
        self.assertEqual((folder/"metadata.json").read_bytes(),before)
        (folder/"records"/"other").touch()
        self.call("load_library_package",args)
        self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual(_file_manifest(self.world),self.before)

    def test_library_grants(self):
        for missing in ("library_read","library_write"):
            self.tools.authorize(set(SCOPES)-{missing},"auto")
            self.assertFalse(DISK_ACTIONS.keys() & self.tools.catalog().keys())
        self.tools.authorize(set(SCOPES)-{"chunk_write"},"auto")
        self.assertNotIn("load_library_package",self.tools.catalog())
        with self.assertRaises(Denied):
            self.call("submit_transaction",{"steps":[dict(operation="archive_library_package",
                                                           args={"library_id":"b"*32})]})

    def test_damaged_chunk_refused(self):
        handle = self.store()
        record = next(self.root.glob("*/records/*.bin"))
        import json
        entries = json.loads(record.read_bytes())
        entries[0]["value"] = "CQ=="
        record.write_bytes(json.dumps(entries).encode())
        self.call("load_library_package",dict(library_id=handle))
        self.assertEqual(self.settle()["status"],"failed")
        self.assertEqual(len(self.edits.library),1)
        self.assertEqual(_file_manifest(self.world),self.before)

    def seed(self):
        def actor(identifier,x):
            return _encode(NamedTag(CompoundTag(identifier=StringTag(identifier),UniqueID=LongTag(42),
                       Pos=ListTag([FloatTag(x),FloatTag(64),FloatTag(0)],5),
                       CustomNameVisible=ByteTag(0),CustomName=StringTag("original"))))
        with closing(open_leveldb(self.world/"db")) as db:
            db.put_batch({b"digp"+bytes(8):b"12345678abcdefgh00000000",
                          b"actorprefix12345678":actor("minecraft:armor_stand",1),
                          b"actorprefixabcdefgh":actor("minecraft:player",1),
                          b"actorprefix00000000":actor("minecraft:armor_stand",-1)})
        return _file_manifest(self.world)

    def test_actor_name_visible_stale_and_undo(self):
        before = self.seed()
        result = self.read("list_entities",chunk=[0,0])
        self.assertEqual((result["total"],result["skipped"]),(1,2))
        args = dict(chunk=[0,0],entity_id=result["items"][0]["entity_id"])
        self.assertEqual(self.read("get_entity",**args)["name"],"original")
        token = self.apply("set_entity_name",name="updated",**args)
        self.call("set_entity_name",dict(args,name="stale"))
        self.assertEqual(self.settle()["status"],"failed")
        current = self.read("list_entities",chunk=[0,0])["items"][0]
        self.assertEqual(current["name"],"updated")
        visibility = self.apply("set_entity_name_visible",visible=True,chunk=[0,0],entity_id=current["entity_id"])
        self.assertTrue(self.read("list_entities",chunk=[0,0])["items"][0]["visible"])
        self.apply("undo_patch",patch_id=visibility)
        self.apply("undo_patch",patch_id=token)
        self.assertEqual(_file_manifest(self.world),before)

    def test_selected_only(self):
        with self.assertRaises(Denied):
            self.call("list_entities",{"chunk":[1,0]})
        self.seed()
        row = self.read("list_entities",chunk=[0,0])["items"][0]
        self.host.map_view.selected = {(1,0)}
        with self.assertRaises(Denied):
            self.call("set_entity_name",dict(chunk=[0,0],entity_id=row["entity_id"],name="changed"))

    def test_pressure_during_staging_keeps_world(self):
        with patch("core.mcp_operations.check_write_pressure",side_effect=Denied("L0")):
            self.call("set_biome",dict(chunk=[0,0],biome_id=1))
            self.assertEqual(self.settle()["status"],"failed")
        self.assertFalse(self.edits.past)
        self.assertEqual(_file_manifest(self.world),self.before)

    @unittest.skipUnless(os.environ.get("BW_MCP_SOAK")=="1","Run with BW_MCP_SOAK=1")
    def test_database_undo_redo_cycles(self):
        # Return to identical database bytes on each cycle, without compaction.
        for i in range(100):
            if i and i%40==0:
                self.tools.authorize(self.scopes,"auto")
            args = dict(chunk=[0,0],biome_id=1+i%3,request_id=f"db-loop-{i:05d}")
            token = self.call("set_biome",args)["patch_id"]
            self.assertEqual(self.settle()["status"],"applied",self.edits.report)
            self.assertTrue(self.call("set_biome",args)["replayed"])
            for action in ("undo_patch","redo_patch","undo_patch"):
                token = self.call(action,{"patch_id":token})["patch_id"]
                self.assertEqual(self.settle()["status"],"applied",self.edits.report)
            self.assertEqual(_file_manifest(self.world),self.before)
            self.assertFalse(self.edits.past)
            self.assertEqual(len(self.edits.future),1)
            self.assertLessEqual(len(self.edits.tasks),32)

    @unittest.skipUnless(os.environ.get("BW_MCP_SOAK")=="1","Run with BW_MCP_SOAK=1")
    def test_continuous_review_retry_and_readback(self):
        for i in range(200):
            if i and i%50==0:
                self.tools.authorize(SCOPES,"auto")
            args = dict(fields={"Difficulty":2-i%2},request_id=f"loop-{i:05d}")
            token = self.apply("set_level_settings",**args)
            retry = self.call("set_level_settings",args)
            self.assertTrue(retry["replayed"])
            self.assertEqual(retry["patch_id"],token)
            self.assertEqual(self.read("get_level_settings")["fields"]["Difficulty"],2-i%2)
            self.assertLessEqual(len(self.edits.past),5)
            self.assertLessEqual(len(self.edits.tasks),32)
