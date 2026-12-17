from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, NamedTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_addition_export import assess_addition_patch
from core.plugin_connection_states import (
    CONNECTION_BLOCKS,
    FENCE_BLOCKS,
    FENCE_TEXTURES,
    LEGACY_FENCE_BLOCK,
    WALL_BLOCKS,
    WALL_DIRECTIONS,
    WALL_TEXTURES,
    connection_aux,
    connection_material,
    connection_shape,
    connection_state_error,
    connection_variants,
)
from core.plugin_materials import BlockMaterialResolver
from core.plugin_shape_transforms import build_shape_tag_catalog
from core.plugin_world_export import _tag_bytes


BOX = ((0, 0, 0), (16, 16, 16))


class _FakeDB:
    def __init__(self, records):
        self.records = records

    def iterate(self):
        return iter(self.records.items())

    def put_batch(self, updates):
        self.records.update(updates)

    def close(self):
        pass


def _tag(name, states=None, *, byte_keys=(), version=1, val=None):
    state_tags = CompoundTag()
    for key, value in (states or {}).items():
        state_tags[key] = StringTag(value) if isinstance(value, str) else (
            ByteTag(value) if key in byte_keys else IntTag(value)
        )
    root = CompoundTag({"name": StringTag(name), "states": state_tags, "version": IntTag(version)})
    if val is not None:
        root["val"] = ShortTag(val)
    return NamedTag(root)


def _state(tag):
    root = tag.compound
    values = {key: value.py_str if isinstance(value, StringTag) else value.py_int
              for key, value in root["states"].items()}
    return {"name": root["name"].py_str, "states": values, "version": root["version"].py_int}


def _key(state):
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def _change(position, before, after):
    return {"pos": list(position), "before": before, "after": after}


def _heights(indices, palette):
    tops = [-65] * 256
    for index, palette_index in enumerate(indices):
        if _state(palette[palette_index])["name"] != "minecraft:air":
            x, z, y = index // 256, index // 16 % 16, index % 16
            tops[z * 16 + x] = max(tops[z * 16 + x], y)
    return b"".join((top + 65).to_bytes(2, "little") for top in tops) + b"biomes"


def _wall(name="minecraft:andesite_wall", *, north="none", south="none", west="none", east="none", post=1, version=1):
    return {"name": name, "version": version, "states": {
        "wall_connection_type_north": north,
        "wall_connection_type_south": south,
        "wall_connection_type_west": west,
        "wall_connection_type_east": east,
        "wall_post_bit": post,
    }}


def _fence(name="minecraft:oak_fence", *, version=1):
    return {"name": name, "version": version, "states": {}}


def _legacy_wall(wall_type="andesite"):
    state = _wall("minecraft:cobblestone_wall")
    state["states"]["wall_block_type"] = wall_type
    return state


def _state_tag(state, val):
    return _tag(
        state["name"], state["states"], byte_keys={"wall_post_bit"},
        version=state["version"], val=val,
    )


class ConnectionStateTests(unittest.TestCase):
    def test_explicit_id_sets_and_local_texture_scope(self):
        self.assertEqual(len(WALL_TEXTURES), 32)
        self.assertEqual(len(WALL_BLOCKS), 32)
        self.assertEqual(len(FENCE_TEXTURES), 14)
        self.assertEqual(len(FENCE_BLOCKS), 13)
        self.assertEqual(CONNECTION_BLOCKS, WALL_BLOCKS | FENCE_BLOCKS)
        self.assertIn("minecraft:cinnabar_wall", WALL_BLOCKS)
        self.assertIn("minecraft:oak_fence", FENCE_BLOCKS)
        self.assertNotIn("minecraft:poplar_fence", FENCE_TEXTURES)
        self.assertIn(LEGACY_FENCE_BLOCK, FENCE_TEXTURES)
        self.assertNotIn(LEGACY_FENCE_BLOCK, FENCE_BLOCKS)

    def test_modern_wall_and_fence_schemas_are_exact(self):
        self.assertIsNone(connection_state_error(_wall()))
        self.assertIsNone(connection_state_error(_fence()))
        invalid_walls = [
            {**_wall(), "states": {}},
            {**_wall(), "states": {**_wall()["states"], "waterlogged_bit": 0}},
            _wall(north="low"),
            _wall(post=True),
            _wall(post=2),
        ]
        self.assertTrue(all(connection_state_error(state) is not None for state in invalid_walls))
        self.assertEqual(connection_state_error({
            **_fence(), "states": {"wood_type": "oak"},
        })[0], "UNPROVEN_FENCE_STATE")
        self.assertEqual(connection_state_error({
            "name": LEGACY_FENCE_BLOCK, "states": {}, "version": 1,
        })[0], "UNPROVEN_LEGACY_FENCE_STATE")

    def test_wall_variants_and_verified_aux_formula(self):
        variants = connection_variants(_wall())
        self.assertEqual(len(variants), 162)
        self.assertEqual(len({_key(state) for state in variants}), 162)
        self.assertEqual(connection_aux(_wall(north="short", south="short", post=0)), 34)
        self.assertEqual(connection_aux(_wall(west="short", east="short", post=0)), 136)
        self.assertEqual(connection_aux(_wall(
            north="short", south="short", west="short", east="short", post=1,
        )), 171)
        self.assertEqual(connection_aux(_wall(
            north="tall", south="tall", west="tall", east="tall", post=1,
        )), 341)
        self.assertEqual(connection_variants(_fence()), [_fence()])
        self.assertEqual(connection_aux(_fence()), 0)

    def test_shape_and_material_contracts(self):
        state = _wall(north="short", east="tall", post=0)
        self.assertEqual(connection_shape(state), {
            "kind": "wall", "post": False,
            "arms": {"north": "short", "south": "none", "west": "none", "east": "tall"},
        })
        self.assertEqual(connection_shape(_fence()), {"kind": "fence", "connection_group": "wood"})
        self.assertEqual(connection_shape(_fence("minecraft:nether_brick_fence")), {
            "kind": "fence", "connection_group": "nether",
        })
        faces, shape = connection_material("andesite_wall", state["states"])
        self.assertEqual({item[0][0] for item in faces.values()}, {"andesite_wall"})
        self.assertEqual(shape, connection_shape(state))

    def test_all_writable_materials_resolve_files_and_exact_shapes(self):
        with tempfile.TemporaryDirectory() as temporary:
            resolver = BlockMaterialResolver(Path(temporary))
            for name in sorted(CONNECTION_BLOCKS):
                state = _wall(name) if name in WALL_BLOCKS else _fence(name)
                with self.subTest(name=name):
                    material = resolver.get(state)
                    self.assertFalse(material["missing"])
                    self.assertIn("shape", material)
                    self.assertTrue(all(Path(face["path"]).is_file() for face in material["faces"].values()))

    def test_legacy_wall_and_fence_are_preview_only(self):
        legacy = _legacy_wall("andesite")
        self.assertEqual(connection_state_error(legacy)[0], "UNPROVEN_LEGACY_WALL_STATE")
        self.assertEqual(connection_variants(legacy), [])
        with self.assertRaises(ValueError):
            connection_aux(legacy)
        shape = connection_shape(legacy)
        self.assertEqual(shape["kind"], "wall")
        faces, material_shape = connection_material("cobblestone_wall", legacy["states"])
        self.assertEqual({item[0][0] for item in faces.values()}, {"andesite_wall"})
        self.assertEqual(material_shape, shape)
        unknown = _legacy_wall("unverified_type")
        self.assertIsNone(connection_shape(unknown))
        self.assertIsNone(connection_material("cobblestone_wall", unknown["states"])[1])

        generic = {"name": LEGACY_FENCE_BLOCK, "states": {"wood_type": "spruce"}, "version": 1}
        self.assertEqual(connection_state_error(generic)[0], "UNPROVEN_LEGACY_FENCE_STATE")
        self.assertEqual(connection_shape(generic), {"kind": "fence", "connection_group": "wood"})
        generic_faces, _shape = connection_material("fence", generic["states"])
        self.assertEqual({item[0][0] for item in generic_faces.values()}, {"spruce_planks"})

    def test_raw_catalog_preserves_tag_types_and_excludes_legacy(self):
        modern = _wall(north="short", east="tall", post=1)
        fence = _fence()
        legacy = _legacy_wall("andesite")
        tags = [_tag("minecraft:air"), _state_tag(modern, connection_aux(modern)),
                _state_tag(fence, 0), _state_tag(legacy, 20)]
        indices = [0] * 4096
        indices[0], indices[1], indices[2] = 1, 2, 3
        key = make_chunk_key(0, 0, None, b"/\0")
        records = {key: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, tags)]))}
        catalog = build_shape_tag_catalog(records, "minecraft:overworld", BOX, _state, _key, _tag_bytes)
        self.assertEqual(len([state for state in catalog.derived_states if state["name"] == modern["name"]]), 162)
        self.assertEqual(len([state for state in catalog.derived_states if state["name"] == fence["name"]]), 1)
        self.assertFalse(any(
            state["name"] == legacy["name"] and "wall_block_type" in state["states"]
            for state in catalog.derived_states
        ))
        desired = _wall(north="tall", south="tall", west="tall", east="tall", post=1)
        derived = catalog.derived[_key(desired)]
        self.assertIsInstance(derived.compound["val"], ShortTag)
        self.assertEqual(derived.compound["val"].py_int, 341)
        self.assertIsInstance(derived.compound["states"]["wall_post_bit"], ByteTag)
        self.assertTrue(all(isinstance(
            derived.compound["states"][f"wall_connection_type_{direction}"], StringTag,
        ) for direction in WALL_DIRECTIONS))

    def test_legacy_wall_deletion_and_generic_fence_write_are_rejected(self):
        legacy = _legacy_wall("andesite")
        air = {"name": "minecraft:air", "states": {}, "version": 1}
        palette = [_tag("minecraft:air"), _state_tag(legacy, 20)]
        indices = [0] * 4096
        indices[0] = 1
        target = make_chunk_key(0, 0, None, b"/\0")
        records = {
            target: encode_subchunk(SubchunkData(9, 0, [BlockStorage(1, indices, palette)])),
            make_chunk_key(0, 0, None, b"+"): _heights(indices, palette),
            make_chunk_key(0, 0, None, b","): b")",
            make_chunk_key(0, 0, None, b"6"): b"\x02\0\0\0",
        }
        with tempfile.TemporaryDirectory() as temporary, patch(
            "core.plugin_world_export.open_leveldb", return_value=_FakeDB(records),
        ):
            report = assess_addition_patch(
                Path(temporary), "minecraft:overworld", [_change((0, 0, 0), legacy, air)], _state, _key, BOX,
            )
        self.assertFalse(report["eligible"])
        self.assertEqual(report["errors"][0]["code"], "UNPROVEN_LEGACY_WALL_STATE")
        self.assertNotIn(LEGACY_FENCE_BLOCK, CONNECTION_BLOCKS)


if __name__ == "__main__":
    unittest.main()
