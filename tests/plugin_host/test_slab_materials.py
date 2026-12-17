"""Slab face textures and state-specific geometry exposed by the host."""
import tempfile
from pathlib import Path
import unittest
from core.plugin_materials import BlockMaterialResolver


class SlabMaterialTests(unittest.TestCase):
    def test_known_half_faces_and_double(self):
        with tempfile.TemporaryDirectory() as root:
            resolver=BlockMaterialResolver(Path(root))
            for family in ('smooth_stone','brick','spruce','oak','birch','cobblestone','stone_brick','sandstone','quartz','dark_oak'):
                for half in ('top','bottom'):
                    state={'name':'minecraft:'+family+'_slab','states':{'minecraft:vertical_half':half},'version':1}
                    result=resolver.get(state)
                    self.assertEqual(result['shape'],{'kind':'slab','half':half})
                    self.assertFalse(result['missing']);self.assertFalse(result['approximate'])
                    self.assertEqual(len(result['faces']),6)
                    if family in {'smooth_stone','sandstone','quartz'}:
                        self.assertNotEqual(result['faces']['up']['path'],result['faces']['north']['path'])
                    if family == 'smooth_stone':
                        self.assertEqual(result['faces']['north']['source'], 'smooth_stone_slab_side')
                    result['shape']['half']='changed'
                    self.assertEqual(resolver.get(state)['shape']['half'],half)
                result=resolver.get({'name':'minecraft:'+family+'_double_slab','states':{},'version':1})
                self.assertEqual(result['shape']['kind'],'cube')
                self.assertFalse(result['approximate'])

    def test_unknown_half_is_not_guessed(self):
        with tempfile.TemporaryDirectory() as root:
            resolver=BlockMaterialResolver(Path(root))
            for states in ({},{'minecraft:vertical_half':'side'},{'top_slot_bit':2},
                           {'minecraft:vertical_half':'bottom','top_slot_bit':1},
                           {'minecraft:vertical_half':'bottom','unknown':0}):
                result=resolver.get({'name':'minecraft:smooth_stone_slab','states':states,'version':1})
                self.assertTrue(result['approximate']);self.assertNotIn('shape',result)
            legacy=resolver.get({'name':'minecraft:smooth_stone_slab','states':{'top_slot_bit':1},'version':1})
            self.assertEqual(legacy['shape']['half'],'top')


if __name__=='__main__':unittest.main()
