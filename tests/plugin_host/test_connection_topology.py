import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.plugin_addition_export import assess_addition_patch, apply_addition_patch
from core.plugin_connection_topology import connection_topology_errors, expected_wall_states
from core.plugin_connection_rules import connection_solid
from core.block_editor import parse_subchunk
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.test_shape_edit import BOX, _change, _key, _state, _tag
from tests.plugin_host.test_trapdoor_write import _records


AIR = {'name': 'minecraft:air', 'states': {}, 'version': 1}
STONE = {'name': 'minecraft:stone', 'states': {}, 'version': 1}
SIDES = ('north', 'east', 'south', 'west')


def wall(**arms):
    values = {'wall_connection_type_' + side: arms.get(side, 'none') for side in SIDES}
    values['wall_post_bit'] = arms.get('post', 1)
    return {'name': 'minecraft:cobblestone_wall', 'states': values, 'version': 1}


def raw_wall(state):
    codes = {'none': 0, 'short': 1, 'tall': 2}
    values = state['states']
    aux = values['wall_post_bit'] + sum(
        codes[values['wall_connection_type_' + side]] * weight
        for side, weight in zip(SIDES, (2, 8, 32, 128)))
    return _tag(state['name'], values, byte_keys={'wall_post_bit'}, val=aux)


def index(x, y, z):
    return x * 256 + z * 16 + y


class ConnectionTopologyTests(unittest.TestCase):
    def fixture(self):
        values = [0] * 4096
        values[index(5, 0, 5)] = 1
        return _records([raw_wall(wall())], values)

    def assess(self, records, changes, box=BOX):
        with tempfile.TemporaryDirectory() as temporary, patch(
            'core.plugin_world_export.open_leveldb', return_value=_FakeDB(records),
        ):
            return assess_addition_patch(Path(temporary), 'minecraft:overworld', changes, _state, _key, box)

    def test_wall_post_and_short_tall_for_complete_supported_context(self):
        for count, connected, post in (
            (0, (), 1), (1, ('east',), 1), (2, ('east', 'west'), 0),
            (2, ('east', 'north'), 1), (3, ('north', 'east', 'west'), 1),
            (4, SIDES, 1),
        ):
            for above, height in ((AIR, 'short'), (STONE, 'tall')):
                neighbors = {side: wall() if side in connected else AIR for side in SIDES}
                result = expected_wall_states(neighbors, above)
                self.assertEqual(result['wall_post_bit'], post, (count, above))
                for side in SIDES:
                    self.assertEqual(result['wall_connection_type_' + side], height if side in connected else 'none')
        self.assertIsNone(expected_wall_states({side: AIR for side in SIDES}, wall()))
        self.assertIsNone(expected_wall_states({side: None for side in SIDES}, AIR))

    def test_unknown_cube_is_not_full_support(self):
        self.assertIsNone(connection_solid({'name': 'minecraft:invented_cube', 'states': {}}))
        self.assertIsNone(connection_solid({'name': 'minecraft:rooted_dirt', 'states': {}}))
        self.assertIsNone(connection_solid({'name': 'minecraft:bricks', 'states': {}}))
        self.assertTrue(connection_solid(STONE))
        self.assertFalse(connection_solid(AIR))
        neighbors = {side: AIR for side in SIDES}
        neighbors['east'] = {'name': 'minecraft:oak_stairs', 'states': {'weirdo_direction': 0, 'upside_down_bit': 0}}
        self.assertIsNone(expected_wall_states(neighbors, AIR))

    def test_adding_wall_requires_reviewed_reciprocal_neighbor_update(self):
        records, key = self.fixture()
        add = _change((6, 0, 5), AIR, wall(west='short'))
        rejected = self.assess(records, [add])
        self.assertFalse(rejected['eligible'])
        self.assertIn('WALL_CONNECTION_MISMATCH', {item['code'] for item in rejected['errors']})
        changes = [add, _change((5, 0, 5), wall(), wall(east='short'))]
        accepted = self.assess(records, changes)
        self.assertTrue(accepted['eligible'], accepted['errors'])
        with tempfile.TemporaryDirectory() as temporary, patch(
            'core.plugin_world_export.open_leveldb', return_value=_FakeDB(records),
        ):
            applied = apply_addition_patch(Path(temporary), 'minecraft:overworld', changes, _state, _key, BOX)
        self.assertTrue(applied['independent_reopen_readback'])
        storage = parse_subchunk(records[key], 0).storages[0]
        for change in changes:
            tag = storage.palette[storage.indices[index(*change['pos'])]]
            self.assertEqual(_state(tag), change['after'])
        delete = _change((6, 0, 5), wall(west='short'), AIR)
        self.assertFalse(self.assess(records, [delete])['eligible'])
        result = self.assess(records, [delete, _change((5, 0, 5), wall(east='short'), wall())])
        self.assertTrue(result['eligible'], result['errors'])

    def test_boundary_unknown_cover_and_gate_are_actionable_rejections(self):
        records, key = self.fixture()
        delete = _change((5, 0, 5), wall(), AIR)
        errors = connection_topology_errors(records, [delete], _state, ((5, 0, 5), (7, 3, 7)))
        self.assertIn('CONNECTION_CONTEXT_OUTSIDE_REGION', {row['code'] for row in errors})
        gate = {'name': 'minecraft:oak_fence_gate', 'states': {}, 'version': 1}
        change_gate = _change((6, 0, 5), AIR, gate)
        errors = connection_topology_errors(records, [delete, change_gate], _state, BOX)
        self.assertIn('GATE_NEIGHBOR_UPDATE_UNSUPPORTED', {row['code'] for row in errors})
        stacked = [_change((5, 1, 5), AIR, wall())]
        errors = connection_topology_errors(records, stacked, _state, BOX)
        self.assertIn('CONNECTION_CONTEXT_UNPROVEN', {row['code'] for row in errors})

    def test_fence_groups_and_known_solid_faces_without_storage_arms(self):
        records, _ = _records([])
        def fence(name):
            return {'name': 'minecraft:' + name, 'states': {}, 'version': 1}
        changes = [_change((5, 0, 5), AIR, fence('oak_fence')),
                   _change((6, 0, 5), AIR, fence('nether_brick_fence')),
                   _change((5, 0, 6), AIR, STONE)]
        self.assertEqual(connection_topology_errors(records, changes, _state, BOX), [])
        changes.append(_change((5, 0, 4), AIR, {'name': 'minecraft:invented_cube', 'states': {}, 'version': 1}))
        errors = connection_topology_errors(records, changes, _state, BOX)
        self.assertIn('CONNECTION_CONTEXT_UNPROVEN', {row['code'] for row in errors})

    def test_partial_to_partial_at_unreadable_boundary_is_rejected(self):
        records, _ = _records([])
        before = {'name': 'minecraft:oak_slab', 'states': {'minecraft:vertical_half': 'bottom'}, 'version': 1}
        after = {**before, 'states': {'minecraft:vertical_half': 'top'}}
        # Remove neighboring evidence explicitly even if common fixture helpers
        # later provide complete surrounding air for their positive cases.
        from core.bedrock_db import make_chunk_key
        records.pop(make_chunk_key(-1, 0, None, b'/\0'), None)
        errors = connection_topology_errors(records, [_change((0, 0, 0), before, after)], _state, BOX)
        self.assertIn('CONNECTION_CONTEXT_OUTSIDE_REGION', {row['code'] for row in errors})


if __name__ == '__main__':
    unittest.main()
