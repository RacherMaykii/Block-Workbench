"""Explicit full-face support evidence for conservative connected-block edits.

Unknown models are deliberately not inferred from the renderer's cube fallback.
This small list describes solid support faces, not the export allowlist.
"""
from collections.abc import Mapping
from core.plugin_cube_states import CUBE_BLOCKS, EXTRA_SOLIDS, COPPER_BLOCKS, cube_state_error


AIR_NAMES = frozenset({'minecraft:air', 'minecraft:cave_air', 'minecraft:void_air'})
_SOLID_NAMES = (
    *EXTRA_SOLIDS, *COPPER_BLOCKS, 'grass_block', 'podzol', 'mycelium', 'bookshelf', 'basalt', 'polished_basalt',
    'bamboo_block', 'stripped_bamboo_block', 'purpur_pillar', 'crimson_nylium', 'warped_nylium',
    'ochre_froglight', 'verdant_froglight', 'pearlescent_froglight',
    'stone', 'dirt', 'coarse_dirt', 'cobblestone', 'mossy_cobblestone',
    'smooth_stone', 'stone_bricks', 'mossy_stone_bricks', 'cracked_stone_bricks',
    'chiseled_stone_bricks', 'brick_block', 'granite', 'polished_granite',
    'andesite', 'polished_andesite', 'diorite', 'polished_diorite', 'bedrock',
    'deepslate', 'cobbled_deepslate', 'polished_deepslate', 'deepslate_bricks',
    'deepslate_tiles', 'blackstone', 'polished_blackstone', 'polished_blackstone_bricks',
    'sandstone', 'smooth_sandstone', 'red_sandstone', 'smooth_red_sandstone',
    'nether_brick', 'red_nether_brick', 'end_stone', 'end_bricks', 'purpur_block',
    'quartz_block', 'smooth_quartz', 'mud_bricks', 'tuff', 'polished_tuff',
    'tuff_bricks', 'resin_bricks', 'iron_block', 'gold_block', 'diamond_block',
    'copper_block', 'cut_copper', 'sea_lantern', 'glowstone', 'hardened_clay',
    'oak_planks', 'spruce_planks', 'birch_planks', 'jungle_planks', 'acacia_planks',
    'dark_oak_planks', 'mangrove_planks', 'cherry_planks', 'bamboo_planks',
    'bamboo_mosaic', 'crimson_planks', 'warped_planks', 'pale_oak_planks',
    'oak_log', 'spruce_log', 'birch_log', 'jungle_log', 'acacia_log', 'dark_oak_log',
    'stripped_oak_log', 'stripped_spruce_log', 'stripped_oak_wood',
)
_COLORS = ('white', 'orange', 'magenta', 'light_blue', 'yellow', 'lime', 'pink',
           'gray', 'light_gray', 'cyan', 'purple', 'blue', 'brown', 'green', 'red', 'black')
SOLID_CONNECTION_BLOCKS = frozenset(
    {'minecraft:' + name for name in _SOLID_NAMES}
    | {'minecraft:' + color + '_' + family for color in _COLORS
       for family in ('concrete', 'terracotta', 'wool')}
)


def connection_solid(state):
    """True=verified full side, False=air, None=unknown; no guessed models."""
    if not isinstance(state, Mapping) or not isinstance(state.get('states'), Mapping):
        return None
    name = state.get('name')
    if name in AIR_NAMES:
        return False
    if name in SOLID_CONNECTION_BLOCKS:
        return True if name not in CUBE_BLOCKS or cube_state_error(state) is None else None
    return None
