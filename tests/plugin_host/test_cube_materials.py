"""Canonical cube states must resolve all bundled faces without shape guesses."""
import tempfile
import unittest
from pathlib import Path

from core.plugin_block_templates import load_template_catalog
from core.plugin_cube_states import CUBE_BLOCKS
from core.plugin_materials import BlockMaterialResolver, FACES
from tests.plugin_host.test_template_api import level_bytes


class CubeMaterialTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / 'level.dat').write_bytes(level_bytes())
        self.catalog = load_template_catalog(self.root)
        self.resolver = BlockMaterialResolver(self.root / 'materials')

    def tearDown(self):
        self.temporary.cleanup()

    def test_every_advertised_cube_has_six_existing_texture_faces(self):
        covered = set()
        for state in self.catalog.states:
            if state['name'] not in CUBE_BLOCKS:
                continue
            covered.add(state['name'])
            with self.subTest(state=state):
                material = self.resolver.get(state)
                self.assertFalse(material['missing'])
                # Random texture variants and animation first frames remain
                # explicitly approximate even when the cube geometry is exact.
                self.assertEqual(set(material['faces']), set(FACES))
                if state['name'] == 'minecraft:quartz_block' and state['states']['pillar_axis'] != 'y':
                    self.assertTrue(material['approximate'])
                else:
                    self.assertEqual(material.get('shape', {}).get('kind'), 'cube')
                for face in material['faces'].values():
                    self.assertTrue(Path(face['path']).is_file())
        self.assertEqual(covered, CUBE_BLOCKS)

    def test_colored_glass_remains_transparent_and_wool_is_opaque(self):
        for name, expected in [('cyan_stained_glass', 'blend'), ('glass', 'blend'),
                               ('yellow_wool', 'opaque'), ('blue_concrete', 'opaque')]:
            state = next(s for s in self.catalog.states if s['name'] == 'minecraft:' + name)
            self.assertEqual(self.resolver.get(state)['alpha_mode'], expected)

    def test_horizontal_log_uses_end_grain_on_axis_faces(self):
        for name in ('spruce_log', 'stripped_birch_log'):
            variants = {s['states']['pillar_axis']: s for s in self.catalog.states
                        if s['name'] == 'minecraft:' + name}
            material = {axis: self.resolver.get(state)['faces'] for axis, state in variants.items()}
            end = material['y']['up']['source']
            side = material['y']['north']['source']
            self.assertNotEqual(end, side)
            self.assertEqual(material['x']['east']['source'], end)
            self.assertEqual(material['x']['up']['source'], side)
            self.assertEqual(material['z']['north']['source'], end)


if __name__ == '__main__':
    unittest.main()
