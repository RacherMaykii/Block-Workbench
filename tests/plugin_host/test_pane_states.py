from __future__ import annotations

import unittest

from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, IntTag, LongTag, ShortTag, StringTag
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk
from core.plugin_pane_states import (
    GLASS_PANES,
    IRON_BARS,
    PANE_BLOCKS,
    PANE_TEXTURES,
    pane_aux,
    pane_material,
    pane_shape,
    pane_state_error,
    pane_variants,
)
from core.plugin_shape_transforms import build_shape_tag_catalog
from core.plugin_world_export import _tag_bytes
from tests.plugin_host.test_shape_edit import _key, _state, _tag


def _pane(name="minecraft:glass_pane", *, version=1, states=None):
    return {"name": name, "version": version, "states": {} if states is None else states}


def _catalog(tag):
    palette = [_tag("minecraft:air"), tag]
    records = {
        make_chunk_key(0, 0, None, b"/\0"): encode_subchunk(
            SubchunkData(9, 0, [BlockStorage(1, [1] + [0] * 4095, palette)])
        )
    }
    return build_shape_tag_catalog(
        records, "minecraft:overworld", ((0, 0, 0), (16, 16, 16)),
        _state, _key, _tag_bytes,
    )


class PaneStateTests(unittest.TestCase):
    def test_explicit_classic_id_sets_exclude_unproven_families(self):
        self.assertEqual(len(PANE_BLOCKS), 18)
        self.assertEqual(len(GLASS_PANES), 17)
        self.assertEqual(IRON_BARS, frozenset({"minecraft:iron_bars"}))
        self.assertEqual(PANE_BLOCKS, frozenset(PANE_TEXTURES))
        self.assertIn("minecraft:white_stained_glass_pane", GLASS_PANES)
        self.assertNotIn("minecraft:stained_glass_pane", PANE_BLOCKS)
        self.assertNotIn("minecraft:copper_bars", PANE_BLOCKS)
        self.assertNotIn("minecraft:made_up_stained_glass_pane", PANE_BLOCKS)

    def test_schema_is_exactly_empty_states(self):
        self.assertIsNone(pane_state_error(_pane()))
        self.assertIsNone(pane_state_error(_pane("minecraft:iron_bars")))
        invalid = [
            {"name": "minecraft:glass_pane", "version": 1},
            _pane(states=None) | {"states": []},
            _pane(states={"color": "white"}),
            _pane(states={"waterlogged_bit": 0}),
        ]
        self.assertTrue(all(pane_state_error(state) is not None for state in invalid))
        self.assertIsNone(pane_state_error(_pane("minecraft:stained_glass_pane", states={"color": "white"})))

    def test_only_exact_sample_variant_and_aux_zero(self):
        sample = _pane("minecraft:cyan_stained_glass_pane", version=18100737)
        self.assertEqual(pane_variants(sample), [sample])
        self.assertEqual(pane_aux(sample), 0)
        self.assertEqual(pane_variants(_pane(states={"direction": 0})), [])
        with self.assertRaisesRegex(ValueError, "UNPROVEN_PANE_STATE"):
            pane_aux(_pane(states={"direction": 0}))

    def test_shapes_keep_glass_and_iron_groups_separate(self):
        self.assertEqual(pane_shape(_pane()), {"kind": "pane", "connection_group": "glass"})
        self.assertEqual(
            pane_shape(_pane("minecraft:iron_bars")),
            {"kind": "pane", "connection_group": "iron"},
        )
        self.assertIsNone(pane_shape(_pane(states={"waterlogged_bit": 0})))
        self.assertIsNone(pane_shape(_pane("minecraft:copper_bars")))

    def test_official_face_and_edge_texture_keys(self):
        cases = {
            "glass_pane": ("glass", "glass_pane_top", "glass"),
            "light_blue_stained_glass_pane": (
                "light_blue_stained_glass", "light_blue_stained_glass_pane_top", "glass",
            ),
            "iron_bars": ("iron_bars", "iron_bars_edge", "iron"),
        }
        for base, (face, edge, group) in cases.items():
            with self.subTest(base=base):
                material_faces, shape = pane_material(base, {})
                self.assertEqual(material_faces["north"], ([face], 0))
                self.assertEqual(material_faces["south"], ([face], 0))
                self.assertEqual(material_faces["up"], ([edge], 0))
                self.assertEqual(material_faces["down"], ([edge], 0))
                self.assertEqual(material_faces["east"], ([face], 0))
                self.assertEqual(material_faces["west"], ([face], 0))
                self.assertEqual(shape, {"kind": "pane", "connection_group": group})
        self.assertIsNone(pane_material("stained_glass_pane", {}))

    def test_raw_template_allows_no_val_and_preserves_integral_zero_type(self):
        state = _pane("minecraft:cyan_stained_glass_pane", version=18100737)
        no_val = _tag(state["name"], version=state["version"])
        derived = _catalog(no_val).derived[_key(state)]
        self.assertNotIn("val", derived.compound)

        for tag_type in (ByteTag, ShortTag, IntTag, LongTag):
            with self.subTest(tag_type=tag_type.__name__):
                template = _tag(state["name"], version=state["version"])
                template.compound["val"] = tag_type(0)
                derived = _catalog(template).derived[_key(state)]
                self.assertIsInstance(derived.compound["val"], tag_type)
                self.assertEqual(derived.compound["val"].py_int, 0)

    def test_raw_template_rejects_wrong_val_type_value_unknown_root_and_states(self):
        state = _pane("minecraft:iron_bars", version=18100737)
        wrong_value = _tag(state["name"], version=state["version"])
        wrong_value.compound["val"] = ShortTag(1)
        wrong_type = _tag(state["name"], version=state["version"])
        wrong_type.compound["val"] = StringTag("0")
        unknown_root = _tag(state["name"], version=state["version"], extra=1)
        extra_state = _tag(state["name"], {"waterlogged_bit": 0}, version=state["version"])
        for label, template in (
            ("wrong_value", wrong_value), ("wrong_type", wrong_type),
            ("unknown_root", unknown_root), ("extra_state", extra_state),
        ):
            with self.subTest(label=label):
                catalog = _catalog(template)
                self.assertNotIn(_key(state), catalog.derived)
                self.assertNotIn(state, catalog.derived_states)


if __name__ == "__main__":
    unittest.main()
