"""Explicit vanilla trapdoor IDs and conservative modern state validation."""
from __future__ import annotations

from collections.abc import Mapping


# Pinned official blocks.json from the 0.15 evidence, intersected with bundled
# terrain textures. Oak uses the historical ID trapdoor, not oak_trapdoor.
TRAPDOOR_TEXTURES = {
    'minecraft:trapdoor': 'trapdoor',
    'minecraft:acacia_trapdoor': 'acacia_trapdoor',
    'minecraft:bamboo_trapdoor': 'bamboo_trapdoor',
    'minecraft:birch_trapdoor': 'birch_trapdoor',
    'minecraft:cherry_trapdoor': 'cherry_trapdoor',
    'minecraft:crimson_trapdoor': 'crimson_trapdoor',
    'minecraft:dark_oak_trapdoor': 'dark_oak_trapdoor',
    'minecraft:iron_trapdoor': 'iron_trapdoor',
    'minecraft:jungle_trapdoor': 'jungle_trapdoor',
    'minecraft:mangrove_trapdoor': 'mangrove_trapdoor',
    'minecraft:pale_oak_trapdoor': 'pale_oak_trapdoor',
    'minecraft:spruce_trapdoor': 'spruce_trapdoor',
    'minecraft:warped_trapdoor': 'warped_trapdoor',
    'minecraft:copper_trapdoor': 'copper_trapdoor',
    'minecraft:exposed_copper_trapdoor': 'exposed_copper_trapdoor',
    'minecraft:weathered_copper_trapdoor': 'weathered_copper_trapdoor',
    'minecraft:oxidized_copper_trapdoor': 'oxidized_copper_trapdoor',
    'minecraft:waxed_copper_trapdoor': 'copper_trapdoor',
    'minecraft:waxed_exposed_copper_trapdoor': 'exposed_copper_trapdoor',
    'minecraft:waxed_weathered_copper_trapdoor': 'weathered_copper_trapdoor',
    'minecraft:waxed_oxidized_copper_trapdoor': 'oxidized_copper_trapdoor',
}
TRAPDOOR_BLOCKS = frozenset(TRAPDOOR_TEXTURES)
TRAPDOOR_KEYS = frozenset({'direction', 'open_bit', 'upside_down_bit'})
# Modern Bedrock named state -> PMMP read5MinusHorizontalFacing -> AABB trim.
# The facing value is opposite the edge occupied by the open panel. It is NOT
# the old numeric damage mapping, nor the stair high-back direction.
TRAPDOOR_PANEL_EDGES = {0: 'west', 1: 'east', 2: 'north', 3: 'south'}


def trapdoor_state_error(state):
    if state.get('name') not in TRAPDOOR_BLOCKS:
        return None
    values = state.get('states')
    if not isinstance(values, Mapping) or set(values) != TRAPDOOR_KEYS:
        return 'UNPROVEN_TRAPDOOR_STATE', '活板门只支持 direction、open_bit、upside_down_bit 三个完整状态键。'
    if type(values['direction']) is not int or values['direction'] not in range(4):
        return 'UNPROVEN_TRAPDOOR_DIRECTION', '活板门 direction 必须为整数 0、1、2 或 3。'
    for key in ('open_bit', 'upside_down_bit'):
        if type(values[key]) is not int or values[key] not in (0, 1):
            return 'UNPROVEN_TRAPDOOR_BIT', f'活板门 {key} 必须为整数 0 或 1。'
    return None


def trapdoor_variants(sample):
    return [
        {'name': sample['name'], 'version': sample['version'],
         'states': {'direction': direction, 'open_bit': opened, 'upside_down_bit': half}}
        for direction in range(4) for opened in (0, 1) for half in (0, 1)
    ]


def trapdoor_aux(state):
    # Verified against 98 raw sampled variants in isolated Bedrock artifacts.
    # Unlike stairs, trapdoors use bit 2 for upper and bit 3 for open.
    values = state['states']
    return values['direction'] + 4 * values['upside_down_bit'] + 8 * values['open_bit']


def trapdoor_shape(state):
    if state.get('name') not in TRAPDOOR_BLOCKS or trapdoor_state_error(state):
        return None
    values = state['states']
    return {'kind': 'trapdoor', 'half': 'top' if values['upside_down_bit'] else 'bottom',
            'facing': TRAPDOOR_PANEL_EDGES[values['direction']], 'open': bool(values['open_bit'])}


def trapdoor_material(base, states):
    name = 'minecraft:' + base
    texture = TRAPDOOR_TEXTURES.get(name)
    if texture is None:
        return None
    faces = {face: ([texture], 0) for face in ('up', 'down', 'north', 'south', 'east', 'west')}
    return faces, trapdoor_shape({'name': name, 'states': states})
