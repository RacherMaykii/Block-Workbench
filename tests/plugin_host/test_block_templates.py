from __future__ import annotations

from contextlib import contextmanager
from io import BytesIO
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ListTag, NamedTag, StringTag
from core.plugin_api import _canonical_state
from core import plugin_block_templates as templates


VERSION = [1, 21, 90, 0, 0]
PALETTE_SHA = "1" * 64


def _write_world(path: Path, version=VERSION, tag_type=IntTag) -> None:
    path.mkdir(parents=True)
    values = ListTag([tag_type(value) for value in version], element_type=tag_type.tag_id)
    root = NamedTag(CompoundTag({"lastOpenedWithVersion": values}))
    buffer = BytesIO()
    root.save_to(buffer, compressed=False, little_endian=True)
    payload = buffer.getvalue()
    (path / "level.dat").write_bytes(struct.pack("<ii", 10, len(payload)) + payload)


def _template(name="minecraft:white_concrete", states=None, version=18168865):
    typed = {
        key: {"nbt_type": kind, "value": value}
        for key, (kind, value) in sorted((states or {}).items())
    }
    entry = {
        "name": name,
        "version": {"nbt_type": "IntTag", "value": version},
        "states": typed,
        "val": {"present": False},
    }
    encoded = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {**entry, "template_sha256": hashlib.sha256(encoded.encode()).hexdigest()}


def _resource(root: Path, entries: dict[str, list[dict]]) -> None:
    profile = {
        "schema": "block-workbench/typed-block-templates/v1",
        "profile_id": "bedrock-1.21.90",
        "source_game_version": "1.21.90",
        "source": {"compressed_sha256": PALETTE_SHA},
        "templates": entries,
    }
    raw = json.dumps(profile, ensure_ascii=False, indent=2).encode()
    (root / "bedrock-1.21.90.json").write_bytes(raw)
    manifest = {
        "schema": "block-workbench/block-template-profiles/v1",
        "profiles": [{
            "id": "bedrock-1.21.90",
            "last_opened_with_version": VERSION,
            "template_file": "bedrock-1.21.90.json",
            "template_sha256": hashlib.sha256(raw).hexdigest(),
            "source_game_version": "1.21.90",
            "palette_sha256": PALETTE_SHA,
        }],
    }
    (root / "profiles.json").write_text(json.dumps(manifest), encoding="utf-8")


@contextmanager
def _fixed_resource(root: Path):
    templates._load_profile_cached.cache_clear()
    with patch.object(templates, "TEMPLATE_RESOURCE_ROOT", root):
        yield
    templates._load_profile_cached.cache_clear()


class BlockTemplateTests(unittest.TestCase):
    def test_exact_profile_loads_typed_nbt_with_api_canonical_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            world, resource = root / "world", root / "resource"
            resource.mkdir()
            _write_world(world)
            entry = _template()
            _resource(resource, {"minecraft:white_concrete": [entry]})
            with _fixed_resource(resource):
                catalog = templates.load_template_catalog(world)
        state = {"name": "minecraft:white_concrete", "states": {}, "version": 18168865}
        self.assertTrue(catalog.info["supported"])
        self.assertEqual(catalog.info["profile_id"], "bedrock-1.21.90")
        self.assertEqual(catalog.states, [state])
        tag = catalog.tags[_canonical_state(state)].compound
        self.assertIs(type(tag["version"]), IntTag)
        self.assertEqual(dict(tag["states"]), {})
        self.assertNotIn("val", tag)

    def test_returned_catalog_does_not_mutate_cached_templates(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            world, resource = root / "world", root / "resource"
            resource.mkdir()
            _write_world(world)
            _resource(resource, {"minecraft:white_concrete": [_template()]})
            with _fixed_resource(resource):
                first = templates.load_template_catalog(world)
                key = next(iter(first.tags))
                first.states[0]["name"] = "minecraft:dirt"
                first.tags[key].compound["name"] = StringTag("minecraft:dirt")
                second = templates.load_template_catalog(world)
        self.assertEqual(second.states[0]["name"], "minecraft:white_concrete")
        self.assertEqual(second.tags[key].compound["name"].py_str, "minecraft:white_concrete")

    def test_unknown_version_does_not_choose_nearest_profile(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            world, resource = root / "world", root / "resource"
            resource.mkdir()
            _write_world(world, [1, 21, 91, 0, 0])
            _resource(resource, {"minecraft:white_concrete": [_template()]})
            with _fixed_resource(resource):
                catalog = templates.load_template_catalog(world)
        self.assertFalse(catalog.info["supported"])
        self.assertEqual(catalog.info["reason"], "PROFILE_NOT_AVAILABLE")
        self.assertEqual(catalog.states, [])

    def test_malformed_level_version_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            world, resource = root / "world", root / "resource"
            resource.mkdir()
            _write_world(world, tag_type=ByteTag)
            _resource(resource, {"minecraft:white_concrete": [_template()]})
            with _fixed_resource(resource):
                catalog = templates.load_template_catalog(world)
        self.assertEqual(catalog.info["reason"], "LAST_OPENED_VERSION_MALFORMED")
        self.assertTrue(catalog.info["requires_region_sample"])

    def test_profile_hash_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            world, resource = root / "world", root / "resource"
            resource.mkdir()
            _write_world(world)
            _resource(resource, {"minecraft:white_concrete": [_template()]})
            profile = resource / "bedrock-1.21.90.json"
            profile.write_bytes(profile.read_bytes() + b" ")
            with _fixed_resource(resource):
                catalog = templates.load_template_catalog(world)
        self.assertEqual(catalog.info["reason"], "TEMPLATE_RESOURCE_INVALID")
        self.assertIn("SHA-256 mismatch", catalog.info["detail"])

    def test_unauthorized_block_and_in_wall_gate_fail_closed(self):
        cases = [
            {"minecraft:not_a_real_block": [_template("minecraft:not_a_real_block")]},
            {"minecraft:fence_gate": [_template("minecraft:fence_gate", {
                "minecraft:cardinal_direction": ("StringTag", "north"),
                "in_wall_bit": ("ByteTag", 1),
                "open_bit": ("ByteTag", 0),
            })]},
        ]
        for entries in cases:
            with self.subTest(entries=next(iter(entries))), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                world, resource = root / "world", root / "resource"
                resource.mkdir()
                _write_world(world)
                _resource(resource, entries)
                with _fixed_resource(resource):
                    catalog = templates.load_template_catalog(world)
                self.assertEqual(catalog.info["reason"], "TEMPLATE_RESOURCE_INVALID")

    def test_bundled_profile_matches_target_world_and_filters_in_wall(self):
        with tempfile.TemporaryDirectory() as temporary:
            world = Path(temporary) / "world"
            _write_world(world)
            catalog = templates.load_template_catalog(world)
        self.assertTrue(catalog.info["supported"], catalog.info)
        self.assertEqual(catalog.info["state_count"], 6071)
        self.assertEqual(catalog.info["block_count"], 509)
        self.assertEqual(catalog.info["covered_block_count"], 509)
        self.assertEqual(catalog.info["allowed_block_count"], 517)
        self.assertEqual(catalog.info["requires_region_sample_scope"], "advertised template_states only")
        self.assertEqual(catalog.info["unavailable_blocks"], [
            "minecraft:cinnabar_brick_wall",
            "minecraft:cinnabar_wall",
            "minecraft:cobblestone_stairs",
            "minecraft:iron_chain",
            "minecraft:polished_cinnabar_wall",
            "minecraft:polished_sulfur_wall",
            "minecraft:sulfur_brick_wall",
            "minecraft:sulfur_wall",
        ])
        gate_states = [state for state in catalog.states if state["name"].endswith("_fence_gate")]
        self.assertTrue(gate_states)
        self.assertTrue(all(state["states"]["in_wall_bit"] == 0 for state in gate_states))


if __name__ == "__main__":
    unittest.main()
