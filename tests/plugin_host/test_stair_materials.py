"""Known stair state shapes, texture paths and conservative unknown fallback."""
from pathlib import Path
import tempfile
import unittest
from core.plugin_materials import BlockMaterialResolver


class StairMaterialTests(unittest.TestCase):
    def test_all_known_families_halves_and_directions(self):
        with tempfile.TemporaryDirectory() as root:
            resolver = BlockMaterialResolver(Path(root))
            for family in ('oak', 'quartz', 'smooth_quartz', 'stone_brick', 'spruce', 'birch', 'cobblestone', 'brick', 'sandstone', 'dark_oak'):
                for bit in (0, 1):
                    for direction, facing in enumerate(('east', 'west', 'south', 'north')):
                        state = {'name': 'minecraft:'+family+'_stairs', 'states': {'weirdo_direction': direction, 'upside_down_bit': bit}, 'version': 1}
                        result = resolver.get(state)
                        self.assertEqual(result['shape'], {'kind': 'stairs', 'half': 'top' if bit else 'bottom', 'facing': facing})
                        self.assertFalse(result['missing'])
                        self.assertFalse(result['approximate'])
                        self.assertEqual(len(result['faces']), 6)
                        result['shape']['facing'] = 'bad'
                        self.assertEqual(resolver.get(state)['shape']['facing'], facing)

    def test_unknown_states_not_guessed(self):
        with tempfile.TemporaryDirectory() as root:
            resolver = BlockMaterialResolver(Path(root))
            for states in ({}, {'weirdo_direction': 4, 'upside_down_bit': 0}, {'weirdo_direction': 0, 'upside_down_bit': 2}, {'weirdo_direction': 0, 'upside_down_bit': 0, 'minecraft:corner': 'inner_left'}):
                result = resolver.get({'name': 'minecraft:quartz_stairs', 'states': states, 'version': 1})
                self.assertTrue(result['approximate'])
                self.assertNotIn('shape', result)
