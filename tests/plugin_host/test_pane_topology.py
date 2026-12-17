import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.block_editor import parse_subchunk, encode_subchunk
from core.plugin_addition_export import assess_addition_patch, apply_addition_patch
from core.plugin_connection_topology import connection_topology_errors, pane_neighbor_connection
from tests.plugin_host.test_addition_export import _FakeDB
from tests.plugin_host.test_shape_edit import BOX, _change, _key, _state, _tag
from tests.plugin_host.test_trapdoor_write import _records
from tests.plugin_host.test_connection_topology import raw_wall, wall


AIR = {'name': 'minecraft:air', 'states': {}, 'version': 1}
GLASS = {'name': 'minecraft:glass_pane', 'states': {}, 'version': 1}
BLUE = {'name': 'minecraft:blue_stained_glass_pane', 'states': {}, 'version': 1}
IRON = {'name': 'minecraft:iron_bars', 'states': {}, 'version': 1}
STONE = {'name': 'minecraft:stone', 'states': {}, 'version': 1}


def index(position):
    x, y, z = position
    return x * 256 + z * 16 + y


def fixture(neighbor=None):
    tags = [_tag(state['name'], val=0) for state in (GLASS, BLUE, IRON)]
    values = [0] * 4096
    for position, entry in (((5, 5, 5), 1), ((10, 5, 10), 2), ((2, 5, 2), 3)):
        values[index(position)] = entry
    if neighbor:
        tags.append(_tag(neighbor['name'], neighbor['states']))
        values[index((6, 5, 5))] = len(tags)
    return _records(tags, values)


class PaneTopologyTests(unittest.TestCase):
    def assess(self, records, changes, box=BOX):
        with tempfile.TemporaryDirectory() as temporary, patch(
            'core.plugin_world_export.open_leveldb', return_value=_FakeDB(records),
        ):
            return assess_addition_patch(Path(temporary), 'minecraft:overworld', changes, _state, _key, box)

    def test_add_replace_delete_and_reopen_preserve_other_cells(self):
        records, key = fixture()
        changes = [_change((5, 5, 5), GLASS, BLUE),
                   _change((6, 5, 5), AIR, GLASS),
                   _change((2, 5, 2), IRON, AIR),
                   _change((3, 5, 2), AIR, IRON)]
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
            value = _state(after.palette[after.indices[cell]])
            self.assertEqual(value, expected.get(cell, _state(before.palette[before.indices[cell]])))
        for change in changes:
            if change['after']['name'] != 'minecraft:air':
                tag = after.palette[after.indices[index(change['pos'])]]
                self.assertEqual(tag.compound['val'].py_int, 0)
                self.assertEqual(type(tag.compound['val']).__name__, 'ShortTag')

    def test_mixed_and_unknown_neighbors_reject_instead_of_disconnect(self):
        for neighbor in (IRON, {'name': 'minecraft:oak_fence', 'states': {}},
                         {'name': 'minecraft:fence_gate', 'states': {}},
                         {'name': 'minecraft:invented_block', 'states': {}}):
            records, _ = fixture(neighbor)
            result = self.assess(records, [_change((5, 5, 5), GLASS, BLUE)])
            self.assertFalse(result['eligible'], neighbor)
            self.assertIn('PANE_CONTEXT_UNPROVEN', {item['code'] for item in result['errors']})
        self.assertTrue(pane_neighbor_connection(GLASS, BLUE))
        self.assertTrue(pane_neighbor_connection(GLASS, STONE))
        self.assertFalse(pane_neighbor_connection(GLASS, AIR))

    def test_cross_group_replacement_is_not_enabled_by_shape_policy(self):
        records, _ = fixture()
        result = self.assess(records, [_change((5, 5, 5), GLASS, IRON)])
        self.assertFalse(result['eligible'])
        self.assertIn('PANE_GROUP_TRANSITION_UNSUPPORTED', {item['code'] for item in result['errors']})

    def test_missing_or_outside_neighbors_also_reject_deletion(self):
        records, _ = fixture()
        change = _change((5, 5, 5), GLASS, AIR)
        for box in (((5, 4, 4), (7, 7, 7)), ((4, 4, 4), (6, 7, 7))):
            errors = connection_topology_errors(records, [change], _state, box)
            self.assertIn('CONNECTION_CONTEXT_OUTSIDE_REGION', {item['code'] for item in errors})
        errors = connection_topology_errors({}, [change], _state, BOX)
        self.assertTrue(errors)

    def test_ordinary_support_change_checks_adjacent_unreviewed_pane(self):
        records, _ = fixture()
        change = _change((6, 5, 5), AIR, STONE)
        errors = connection_topology_errors(records, [change], _state, ((6, 4, 4), (9, 7, 7)))
        self.assertIn('CONNECTION_CONTEXT_OUTSIDE_REGION', {item['code'] for item in errors})
        self.assertEqual(connection_topology_errors(records, [change], _state, BOX), [])

    def test_target_material_sample_must_be_inside_reviewed_region(self):
        records, _ = fixture()
        result = self.assess(records, [_change((5, 5, 5), GLASS, BLUE)], ((4, 4, 4), (8, 8, 8)))
        self.assertFalse(result['eligible'])
        self.assertIn('REGION_SHAPE_TEMPLATE_NOT_SAMPLED', {item['code'] for item in result['errors']})

    def test_deletion_does_not_erase_unsupported_original_relationships(self):
        neighbors = (IRON, wall(), {'name': 'minecraft:fence_gate', 'states': {}},
                     {'name': 'minecraft:unknown', 'states': {}})
        for neighbor in neighbors:
            records, _ = fixture(neighbor)
            errors = connection_topology_errors(records, [_change((5, 5, 5), GLASS, AIR)], _state, BOX)
            self.assertIn('PANE_CONTEXT_UNPROVEN', {item['code'] for item in errors}, neighbor)

    def test_removing_pane_above_wall_or_unknown_lower_storage_is_rejected(self):
        records, key = fixture()
        sub = parse_subchunk(records[key], 0)
        sub.storages[0].palette.append(raw_wall(wall()))
        sub.storages[0].indices[index((5, 4, 5))] = len(sub.storages[0].palette) - 1
        records[key] = encode_subchunk(sub)
        errors = connection_topology_errors(records, [_change((5, 5, 5), GLASS, AIR)], _state, BOX)
        self.assertIn('PANE_CONTEXT_UNPROVEN', {item['code'] for item in errors})
        records, _ = fixture()
        errors = connection_topology_errors(records, [_change((5, 0, 5), AIR, GLASS)], _state, BOX)
        self.assertIn('PANE_CONTEXT_UNPROVEN', {item['code'] for item in errors})


if __name__ == '__main__':
    unittest.main()
