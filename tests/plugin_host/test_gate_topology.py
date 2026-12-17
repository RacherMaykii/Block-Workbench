import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.block_editor import parse_subchunk
from core.plugin_addition_export import assess_addition_patch, apply_addition_patch
from core.plugin_connection_topology import connection_topology_errors
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.test_shape_edit import BOX, _change, _key, _state, _tag
from tests.plugin_host.test_trapdoor_write import _records
from tests.plugin_host.test_connection_topology import wall


AIR = {'name': 'minecraft:air', 'states': {}, 'version': 1}
FENCE = {'name': 'minecraft:oak_fence', 'states': {}, 'version': 1}


def gate(direction=0, opened=0, in_wall=0, modern=False):
    key = 'minecraft:cardinal_direction' if modern else 'direction'
    value = ('south', 'west', 'north', 'east')[direction] if modern else direction
    return {'name': 'minecraft:fence_gate', 'version': 1,
            'states': {key: value, 'open_bit': opened, 'in_wall_bit': in_wall}}


def gate_tag(state):
    values = state['states']
    direction = values.get('direction')
    if direction is None:
        direction = ('south', 'west', 'north', 'east').index(values['minecraft:cardinal_direction'])
    return _tag(state['name'], values, byte_keys={'open_bit', 'in_wall_bit'},
                val=direction + 4 * values['open_bit'] + 8 * values['in_wall_bit'])


def index(position):
    x, y, z = position
    return x * 256 + z * 16 + y


def fixture(extra=None, center=None):
    center = center or gate()
    tags = [gate_tag(center), gate_tag(gate(2, modern=True)), _tag(FENCE['name'], val=0)]
    values = [0] * 4096
    for position, item in (((5, 5, 5), 1), ((5, 5, 10), 2), ((4, 5, 5), 3), ((6, 5, 5), 3)):
        values[index(position)] = item
    for position, state in (extra or {}).items():
        tags.append(_tag(state['name'], state['states']))
        values[index(position)] = len(tags)
    return _records(tags, values)


class GateTopologyTests(unittest.TestCase):
    def assess(self, records, changes, box=BOX):
        with tempfile.TemporaryDirectory() as temporary, patch(
            'core.plugin_world_export.open_leveldb', return_value=_FakeDB(records),
        ):
            return assess_addition_patch(Path(temporary), 'minecraft:overworld', changes, _state, _key, box)

    def test_open_gate_between_aligned_fences_add_delete_and_raw_reopen(self):
        records, key = fixture()
        changes = [_change((5, 5, 5), gate(), gate(opened=1)),
                   _change((5, 5, 10), gate(2, modern=True), AIR),
                   _change((10, 5, 10), AIR, gate(3, 1, modern=True))]
        result = self.assess(records, changes)
        self.assertTrue(result['eligible'], result['errors'])
        before = parse_subchunk(records[key], 0).storages[0]
        with tempfile.TemporaryDirectory() as temporary, patch(
            'core.plugin_world_export.open_leveldb', return_value=_FakeDB(records),
        ):
            verified = apply_addition_patch(Path(temporary), 'minecraft:overworld', changes, _state, _key, BOX)
        self.assertTrue(verified['independent_reopen_readback'])
        after = parse_subchunk(records[key], 0).storages[0]
        expected = {index(change['pos']): change['after'] for change in changes}
        for cell in range(4096):
            self.assertEqual(_state(after.palette[after.indices[cell]]),
                             expected.get(cell, _state(before.palette[before.indices[cell]])))
        for pos, aux in (((5, 5, 5), 4), ((10, 5, 10), 7)):
            value = after.palette[after.indices[index(pos)]].compound['val']
            self.assertEqual((type(value).__name__, value.py_int), ('ShortTag', aux))

    def test_malformed_gate_states_return_error_without_crashing(self):
        from core.plugin_addition_export import ADDITION_BLOCKS
        from core.plugin_shape_transforms import shape_transition_error
        for values in (None, [], 'invalid'):
            malformed = {**gate(), 'states': values}
            for before, after in ((malformed, AIR), (AIR, malformed)):
                error = shape_transition_error(before, after, True, ADDITION_BLOCKS)
                self.assertEqual(error[0], 'UNPROVEN_GATE_STATE')

    def test_rotation_cannot_turn_known_side_fences_into_unproven_front_fences(self):
        records, _ = fixture()
        result = self.assess(records, [_change((5, 5, 5), gate(), gate(1))])
        self.assertFalse(result['eligible'])
        self.assertIn('GATE_CONTEXT_UNPROVEN', {item['code'] for item in result['errors']})

    def test_delete_keeps_original_unknown_relationships_visible(self):
        for neighbor in (FENCE, wall(), {'name': 'minecraft:nether_brick_fence', 'states': {}},
                         {'name': 'minecraft:glass_pane', 'states': {}}, gate(),
                         {'name': 'minecraft:unknown', 'states': {}}):
            records, _ = fixture({(5, 5, 4): neighbor})
            result = self.assess(records, [_change((5, 5, 5), gate(), AIR)])
            self.assertFalse(result['eligible'], neighbor)
            self.assertIn('GATE_CONTEXT_UNPROVEN', {item['code'] for item in result['errors']})

    def test_before_and_after_in_wall_are_preview_only(self):
        for before, after in ((gate(), gate(in_wall=1)), (gate(in_wall=1), AIR)):
            records, _ = fixture(center=before)
            result = self.assess(records, [_change((5, 5, 5), before, after)])
            self.assertFalse(result['eligible'])
            self.assertIn('GATE_IN_WALL_UNSUPPORTED', {item['code'] for item in result['errors']})

    def test_other_shape_conversion_and_boundary_are_rejected(self):
        records, _ = fixture()
        result = self.assess(records, [_change((5, 5, 5), gate(), FENCE)])
        self.assertFalse(result['eligible'])
        self.assertIn('GATE_SHAPE_TRANSITION_UNSUPPORTED', {item['code'] for item in result['errors']})
        result = self.assess(records, [_change((5, 5, 5), gate(), AIR)], ((5, 4, 4), (8, 7, 8)))
        self.assertFalse(result['eligible'])
        self.assertIn('GATE_CONTEXT_OUTSIDE_REGION', {item['code'] for item in result['errors']})

    def test_deleting_neighbor_does_not_hide_original_gate_context(self):
        records, _ = fixture({(5, 5, 4): FENCE})
        errors = connection_topology_errors(records, [_change((5, 5, 4), FENCE, AIR)], _state, BOX)
        self.assertIn('GATE_CONTEXT_UNPROVEN', {item['code'] for item in errors})

    def test_below_wall_unknown_storage_and_unreviewed_adjacent_gate(self):
        records, _ = fixture({(5, 4, 5): wall()})
        errors = connection_topology_errors(records, [_change((5, 5, 5), gate(), AIR)], _state, BOX)
        self.assertIn('GATE_CONTEXT_UNPROVEN', {item['code'] for item in errors})
        records, _ = fixture()
        errors = connection_topology_errors(records, [_change((10, 0, 10), AIR, gate())], _state, BOX)
        self.assertIn('GATE_CONTEXT_UNPROVEN', {item['code'] for item in errors})
        change = _change((5, 5, 4), AIR, {'name': 'minecraft:stone', 'states': {}, 'version': 1})
        errors = connection_topology_errors(records, [change], _state, ((4, 4, 3), (7, 7, 5)))
        self.assertIn('GATE_CONTEXT_OUTSIDE_REGION', {item['code'] for item in errors})


if __name__ == '__main__':
    unittest.main()
