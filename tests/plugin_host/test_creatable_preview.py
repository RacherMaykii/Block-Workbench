import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from tests.plugin_host.connection_fixtures import add_known_air_neighbors
from tests.plugin_host.test_region_preview import PluginRegionPreviewTests, _FakeDB, _palette


class CreatablePreviewTests(unittest.TestCase):
    def test_host_proves_creation_and_rejects_forged_air_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline, records = PluginRegionPreviewTests()._fixture(Path(temporary))
            del records[make_chunk_key(0, 0, None, b"/\x01")]
            add_known_air_neighbors(records, _palette("minecraft:air"), [(0, 0, 0), (0, 17, 0)])
            height_key = make_chunk_key(0, 0, None, b"+")
            records[height_key] = (80).to_bytes(2, "little") * 256 + b"biomes"
            region = {"min": [0, 0, 0], "max": [1, 18, 1]}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                scene = api.read_region_preview(baseline, region)
                self.assertEqual(scene["excluded_regions"], [])
                self.assertEqual(scene["blocks"][-1]["read_status"], "creatable_air")
                change = {"pos": [0, 17, 0], "before": scene["blocks"][-1]["state"],
                          "after": scene["blocks"][0]["state"]}
                result = api.validate_patch(baseline, region, [change])
                self.assertTrue(result["valid"], result)
                self.assertEqual(result["warnings"][0]["code"], "INFERRED_AIR_TARGET")
                with patch("core.plugin_world_export.open_leveldb", return_value=_FakeDB(records)):
                    eligibility = api.validate_export_patch(
                        baseline, {"min": [-1, 0, -1], "max": [2, 18, 2]}, [change],
                    )
                self.assertTrue(eligibility["eligible"], eligibility)
                self.assertEqual(eligibility["policy"]["id"], "g2-omitted-air-subchunk-creation/v1")
                self.assertEqual(eligibility["created_subchunk_keys"], [make_chunk_key(0, 0, None, b"/\x01").hex()])
                change["before"] = {**change["before"], "version": 999}
                result = api.validate_patch(baseline, region, [change])
                self.assertFalse(result["valid"])
                self.assertEqual(result["errors"][0]["code"], "BEFORE_MISMATCH")

    def test_unproven_height_stays_excluded(self):
        with tempfile.TemporaryDirectory() as temporary:
            api, baseline, records = PluginRegionPreviewTests()._fixture(Path(temporary))
            region = {"min": [0, 0, 0], "max": [1, 33, 1]}
            with patch("core.plugin_region_reader.open_leveldb", return_value=_FakeDB(records)):
                scene = api.read_region_preview(baseline, region)
                self.assertEqual(scene["blocks"][-1]["read_status"], "omitted_layer")
                self.assertTrue(scene["excluded_regions"])
