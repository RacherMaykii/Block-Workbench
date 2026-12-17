"""Declared write policy and diagnostics, separate from NBT mutation."""
from typing import Any
from core.plugin_slab_states import SLAB_ADDITION_BLOCKS
from core.plugin_stair_states import STAIR_ADDITION_BLOCKS


def _policy(
    allows_omitted_creation: bool,
    contains_slab: bool = False,
    contains_stair: bool = False,
    edits_shape: bool = False,
    edits_cube: bool = False,
    template_count: int = 0,
    allowed_blocks: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    return {
        "id": "g7-template-cube-transition/v1" if edits_cube else "g6-versioned-block-state-templates/v1" if template_count else "g5-region-derived-shape-edit/v1" if edits_shape else (
            "g4-sampled-straight-stair-addition/v1" if contains_stair else (
            "g3-sampled-half-slab-addition/v1" if contains_slab else (
            "g2-omitted-air-subchunk-creation/v1" if allows_omitted_creation
            else "g1-static-air-addition-sampled-palette-heightmap/v1"
        ))),
        "template_target_count": template_count,
        "experimental": True,
        "game_validation_required": True,
        "allowed_blocks": sorted(allowed_blocks),
        "before": (
            "exact original air, supported cube or supported shape state"
            if edits_cube and edits_shape else
            "exact original air or supported cube state" if edits_cube else
            "exact original air or supported shape state" if edits_shape else
            "minecraft:air exact sampled state"
        ),
        "subchunk_version": 9,
        "writable_storage_layers": [0], "extra_layers": "preserve_exact_air_only",
        "block_entity_chunks": "verified-containers-signs-furnaces-and-neighbours",
        "omitted_air_subchunk_creation": allows_omitted_creation,
        "shape_edit": edits_shape,
        "cube_transition": edits_cube,
        "half_slab_states": {
            "blocks": sorted(SLAB_ADDITION_BLOCKS),
            "state_key": "minecraft:vertical_half",
            "values": ["bottom", "top"],
            "requires_region_template_nbt": not bool(template_count),
            "accepted_template_sources": ["region_sample", "versioned_canonical_palette"],
        } if contains_slab else None,
        "straight_stair_states": {
            "blocks": sorted(STAIR_ADDITION_BLOCKS),
            "keys": ["upside_down_bit", "weirdo_direction"],
            "upside_down_bit": {"0": "bottom", "1": "top"},
            "weirdo_direction": {"0": "east", "1": "west", "2": "south", "3": "north"},
            "facing_semantics": "full-height back/riser direction",
            "requires_region_template_nbt": not bool(template_count),
            "accepted_template_sources": ["region_sample", "versioned_canonical_palette"],
        } if contains_stair else None,
        "warnings": ["透明和发光方块必须在游戏内打开、保存并重新打开世界后验证。"],
    }
