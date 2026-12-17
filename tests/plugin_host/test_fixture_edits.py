"""Door pairs, support semantics and tag round-trips for decoration edits."""
from pathlib import Path
import tempfile
import unittest

from core.bedrock_nbt import IntTag, ShortTag
from core.plugin_api import _canonical_state, _state_from_palette
from core.plugin_block_templates import load_template_catalog
from core.plugin_fixture_states import (
    CARDINAL, DOOR_BITS, FIXTURES, fixture_aux, fixture_error, fixture_raw_error, fixture_variants,
)
from core.plugin_fixture_topology import fixture_errors
from core.plugin_materials import BlockMaterialResolver
from core.plugin_shape_transforms import _derive_tag
from tests.plugin_host.test_block_templates import _write_world
from tests.plugin_host.test_shape_edit import _tag


def state(name, **values):
    return {"name": "minecraft:" + name, "states": values, "version": 1}


AIR = state("air")
STONE = state("stone")
BOX = ((0, 0, 0), (10, 32, 10))


def door(upper, opened=0, hinge=0):
    return state("wooden_door", **{CARDINAL: "north"}, door_hinge_bit=hinge,
                 open_bit=opened, upper_block_bit=upper)


def check(old, new, box=BOX):
    changes = [{"pos": list(p), "before": old.get(p, AIR), "after": s} for p, s in new.items()]
    return [e["code"] for e in fixture_errors(changes, old.get, box)]


class FixtureTests(unittest.TestCase):
    def test_all_templates_have_textures_shapes_and_typed_states(self):
        with tempfile.TemporaryDirectory() as tmp:
            world = Path(tmp) / "world"
            _write_world(world)
            cat = load_template_catalog(world)
            resolver = BlockMaterialResolver(Path(tmp))
            states = [s for s in cat.states if s["name"] in FIXTURES]
            self.assertEqual({s["name"] for s in states}, FIXTURES - {"minecraft:iron_chain"})
            self.assertEqual(len(states), 461)
            for s in states:
                tag = cat.tags[_canonical_state(s)]
                self.assertIsNone(fixture_raw_error(tag.compound, s))
                material = resolver.get(s)
                self.assertFalse(material["missing"], s)
                self.assertIn(material["shape"]["kind"], ("door", "carpet", "ladder", "lantern", "chain", "plant", "torch"))

    def test_pair_crossing_subchunks_can_be_replaced_together_only(self):
        floor, bottom, top = (3, 14, 2), (3, 15, 2), (3, 16, 2)
        old = {floor: STONE, bottom: STONE, top: STONE}
        pair = {bottom: door(0), top: door(1)}
        self.assertFalse(check(old, pair))
        self.assertIn("DOOR_PAIR_REQUIRED", check(old, {bottom: door(0)}))
        self.assertIn("DOOR_PAIR_REQUIRED", check(old, {bottom: door(0), top: door(1, hinge=1)}))
        old.update(pair)
        self.assertFalse(check(old, {bottom: STONE, top: STONE}))
        self.assertFalse(check(old, {bottom: door(0, 1), top: door(1, 1)}))
        self.assertIn("DOOR_PAIR_REQUIRED", check(old, {top: AIR}))
        self.assertIn("FIXTURE_SUPPORT_REQUIRED", check(old, {floor: AIR}))
        self.assertFalse(check(old, {floor: AIR, top: AIR, bottom: AIR}))

    def test_attach_to_final_support_and_reject_unsupported_changes(self):
        p, back, above = (2, 1, 2), (2, 1, 1), (2, 2, 2)
        ladder = state("ladder", facing_direction=3)
        self.assertFalse(check({}, {p: ladder, back: STONE}))
        self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({back: STONE}, {p: state("ladder", facing_direction=2)}))
        self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({p: ladder, back: STONE}, {back: AIR}))
        self.assertIn("FIXTURE_CONTEXT_OUTSIDE_REGION", check({p: ladder, back: STONE}, {back: AIR},
                                                               ((0, 0, 0), (4, 3, 2))))
        lamp = state("soul_lantern", hanging=1)
        upright = state("chain", pillar_axis="y")
        self.assertFalse(check({}, {p: lamp, above: upright}))
        self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({p: lamp, above: upright},
                                                         {above: state("chain", pillar_axis="x")}))
        for decoration in (state("red_carpet"), state("lantern", hanging=0)):
            self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({}, {above: decoration}))
            self.assertFalse(check({}, {above: decoration, p: STONE}))
            self.assertIn("FIXTURE_SUPPORT_REQUIRED", check({above: decoration, p: STONE}, {p: AIR}))

    def test_malformed_properties_are_not_coerced(self):
        for s in (state("iron_door"), state("lantern", hanging=True), state("ladder", facing_direction=0),
                  state("red_carpet", color=1), state("chain", pillar_axis="z1"), door(2)):
            self.assertIsNotNone(fixture_error(s), s)

    def test_actual_legacy_layouts_preserve_raw_tags_and_aux(self):
        for s in (state("spruce_door", direction=0, door_hinge_bit=0, open_bit=0, upper_block_bit=0),
                  door(0), state("chain", pillar_axis="z"), state("ladder", facing_direction=4),
                  state("lantern", hanging=1), state("red_carpet")):
            source = _tag(s["name"], s["states"], byte_keys=(*DOOR_BITS, "hanging"), val=fixture_aux(s))
            for variant in fixture_variants(s):
                derived = _derive_tag(source, variant, _state_from_palette, _canonical_state)
                self.assertEqual(_state_from_palette(derived), variant)
                self.assertIs(type(derived.compound["val"]), ShortTag)
                self.assertEqual(derived.compound["val"].py_int, fixture_aux(variant))
            source.compound["val"] = ShortTag(55)
            self.assertIsNotNone(fixture_raw_error(source.compound, s))
        malformed = _tag("minecraft:wooden_door", door(0)["states"], byte_keys=DOOR_BITS)
        malformed.compound["states"]["open_bit"] = IntTag(0)
        self.assertIsNotNone(fixture_raw_error(malformed.compound, door(0)))
