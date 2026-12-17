"""Public capability contract and conservative patch-policy routing."""
from core.plugin_addition_export import ADDITION_BLOCKS, apply_addition_patch, assess_addition_patch
from core.plugin_shape_transforms import SUPPORTED_SHAPE_BLOCKS, derived_shape_states_from_blocks, uses_shape_policy
from core.plugin_shape_catalog import shape_catalog_info
from core.plugin_trapdoor_states import TRAPDOOR_BLOCKS
from core.plugin_connection_states import WALL_BLOCKS, FENCE_BLOCKS
from core.plugin_pane_states import PANE_BLOCKS
from core.plugin_fixture_states import FIXTURES, DOORS, TORCHES, PLANTS, SOILS
from core.plugin_gate_states import GATE_BLOCKS
from core.plugin_world_export import G0_SOLID_CUBES, apply_g0_patch, assess_g0_patch
from core.plugin_transition import uses_cube_transition
from core.plugin_cube_states import CUBE_BLOCKS
from core.plugin_block_templates import load_template_catalog


EXPORT_POLICIES = [
    "g0-existing-palette-opaque-substitution/v1",
    "g1-static-air-addition-sampled-palette-heightmap/v1",
    "g2-omitted-air-subchunk-creation/v1",
    "g3-sampled-half-slab-addition/v1",
    "g4-sampled-straight-stair-addition/v1",
    "g5-region-derived-shape-edit/v1",
    "g6-versioned-block-state-templates/v1",
    "g7-template-cube-transition/v1",
]


def assess_supported_patch(world, dimension, changes, state_reader, state_key, region_box, overrides=frozenset()):
    if overrides or _uses_addition_policy(world, changes):
        return assess_addition_patch(world, dimension, changes, state_reader, state_key, region_box, overrides)
    return assess_g0_patch(world, dimension, changes, state_reader, state_key)


def apply_supported_patch(world, dimension, changes, state_reader, state_key, region_box, overrides=frozenset()):
    if overrides or _uses_addition_policy(world, changes):
        return apply_addition_patch(world, dimension, changes, state_reader, state_key, region_box, overrides)
    return apply_g0_patch(world, dimension, changes, state_reader, state_key)


def _uses_addition_policy(world, changes):
    if not isinstance(changes, list) or not changes:
        return False
    if _g0_substitution_only(changes):
        # The profile's immutable tags allow new G0 palette entries.  Without
        # that exact-version evidence, retain the old same-palette route.
        return bool(load_template_catalog(world).info.get("supported"))
    return (all(isinstance(item, dict) and item.get("before", {}).get("name") == "minecraft:air"
                for item in changes)
            or uses_shape_policy(changes) or uses_cube_transition(changes))


def _g0_substitution_only(changes):
    return all(
        isinstance(item, dict)
        and item.get("before", {}).get("name") in G0_SOLID_CUBES
        and item.get("after", {}).get("name") in G0_SOLID_CUBES
        for item in changes
    )


def allowed_after_state_keys(blocks, derived_states, state_key, template_states=()):
    sampled = {state_key(state) for _position, state, status in blocks if status is None}
    return sampled | {state_key(state) for state in derived_states} | {state_key(state) for state in template_states}


def preview_derived_shape_states(blocks, state_key):
    return derived_shape_states_from_blocks(blocks, state_key)


def export_capabilities():
    return {
        "shape_catalog": shape_catalog_info(),
        "after_state_templates": {
            "supported": True, "source": "bundled pinned Bedrock palette",
            "selection": "host reads frozen level.dat lastOpenedWithVersion",
            "region_sample_required": False, "exact_state_required": True,
            "scene_fields": ["template_states", "template_info"],
            "unsupported_version": "region samples only; no nearest-version guess",
            "final_nbt_and_topology_validation": True,
        },
        "derived_states": {
            "supported": True,
            "source": "actual status-free blocks inside the supplied frozen baseline region",
            "policy": "same supported shape name and version; mutable state keys only",
            "blocks": sorted(SUPPORTED_SHAPE_BLOCKS),
            "slab": {"keys": ["minecraft:vertical_half"], "values": ["bottom", "top"]},
            "stairs": {"keys": ["upside_down_bit", "weirdo_direction"], "values": [[0, 1], [0, 1, 2, 3]]},
            "trapdoor": {"keys": ["direction", "open_bit", "upside_down_bit"],
                         "values": [[0, 1, 2, 3], [0, 1], [0, 1]],
                         "blocks": sorted(TRAPDOOR_BLOCKS)},
            "wall": {"connection_keys": ["wall_connection_type_" + side for side in ("north", "east", "south", "west")],
                     "connection_values": ["none", "short", "tall"], "post_key": "wall_post_bit",
                     "post_values": [0, 1], "blocks": sorted(WALL_BLOCKS),
                     "topology_checked_at_export": True},
            "fence": {"states": {}, "blocks": sorted(FENCE_BLOCKS),
                      "connections": "derived from neighbors, never stored as invented direction states"},
            "pane": {"states": {}, "blocks": sorted(PANE_BLOCKS),
                     "connections": "runtime same-group neighbors or verified full support faces",
                     "groups": ["glass", "iron"],
                     "edits": "air add/delete or same-group material replacement or direct full cube conversion",
                     "unsupported_neighbors": ["other pane group", "wall", "fence", "gate", "unknown partial shape"],
                     "complete_reviewed_horizontal_neighborhood": True,
                     "known_block_below_required": True,
                     "original_relationships_checked_before_delete_or_replace": True},
            "gate": {"blocks": sorted(GATE_BLOCKS),
                     "schemas": [["minecraft:cardinal_direction", "open_bit", "in_wall_bit"],
                                 ["direction", "open_bit", "in_wall_bit"]],
                     "schema_preserved": True, "write_in_wall_bit": 0,
                     "states_per_sample_schema": 8,
                     "neighbors": "aligned side wood fences, verified full cubes or air",
                     "original_and_final_context_checked": True,
                     "unsupported": ["in_wall=1 edits", "wall interaction", "front/back wood fences (on the gate facing axis)",
                                     "nether fence", "pane", "adjacent gate", "unknown partial shape"],
                     "redstone_simulation": False},
            "region_sample_required": True,
            "name_and_version_preserved": True,
            "raw_nbt_checked_at_export": True,
            "connection_edit_limits": {
                "complete_reviewed_neighborhood": True,
                "wall_cover": "verified air or explicit full cubes only",
                "neighbor_updates": "must be explicit changes; never auto-written",
                "unsupported": ["stacked wall cover", "partial support faces", "wall/gate and non-aligned fence/gate interaction", "unknown boundary"],
                "game_validation_required": True,
            },
        },
        "validate_export_patch": {
            "supported": True,
            "policies": list(EXPORT_POLICIES),
            "writes_world": False,
        },
        "export_world_copy": {
            "supported": True,
            "policies": list(EXPORT_POLICIES),
            "allowed_blocks": sorted(ADDITION_BLOCKS),
            "substitution_blocks": sorted(G0_SOLID_CUBES),
            "air_addition_or_removal": False,  # General air edits remain unsupported.
            "air_addition": {"supported": True, "experimental": True, "requires_game_validation": True, "allowed_blocks": sorted(ADDITION_BLOCKS)},
            "air_removal": {"supported": True, "experimental": True,
                            "policy": "supported full cube to exact sampled minecraft:air only"},
            "cube_transition": {"supported": True, "experimental": True,
                                "blocks": sorted(CUBE_BLOCKS),
                                "allowed": ["air-to-cube", "cube-to-air", "cube-to-cube", "cube-to-shape", "shape-to-cube"],
                                "rejected": ["cave-air", "void-air"],
                                "after_nbt": "exact pinned template or unambiguous exact sampled NBT",
                                "original_raw_nbt_checked": True,
                                "connection_context_checked": True},
            "fixtures": {"blocks": sorted(FIXTURES), "paired_doors": sorted(DOORS),
                         "plants": sorted(PLANTS), "plant_soils": sorted(SOILS),
                         "floor_torches": sorted(TORCHES), "torch_facing_direction": "top",
                         "support_checked": True, "requires_reviewed_context": True},
            "shape_edit": {
                "supported": True,
                "experimental": True,
                "allowed_blocks": sorted(SUPPORTED_SHAPE_BLOCKS),
                "removal": "supported shapes to sampled air only",
            },
            "missing_subchunk_creation": {
                "supported": True, "experimental": True,
                "upper_omitted_only": False, "verified_interior_gaps": True,
                "verified_entity_chunks": True, "position_protection": True,
            },
            "requires_gui_confirmation": True,
        },
        "write_patch_to_original": {
            "supported": True,
            "experimental": True,
            "policies": list(EXPORT_POLICIES),
            "requires_safe_session": True,
            "requires_gui_confirmation": True,
            "requires_unchanged_baseline_copies": True,
            "persistent_backup": True,
        },
    }
