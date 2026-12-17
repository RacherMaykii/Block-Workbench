"""Advisory static checks for a frozen scene. Never grants permission to write."""
from collections import Counter

from core.plugin_cube_states import CUBE_BLOCKS, cube_raw_state_error, cube_state_error
from core.plugin_fixture_states import FIXTURES, fixture_raw_error
from core.plugin_gate_states import GATE_BLOCKS, gate_raw_state_error
from core.plugin_limits import MAX_PATCH_CHANGES
from core.plugin_shape_transforms import SUPPORTED_SHAPE_BLOCKS, shape_state_error


def source_restriction(state, root):
    """Classify physical source tags, not just the normalized displayed state."""
    name = state["name"]
    if name in CUBE_BLOCKS:
        return cube_raw_state_error(root)
    if name not in SUPPORTED_SHAPE_BLOCKS:
        return "UNSUPPORTED_SOURCE", "原方块未开放普通替换。已授权实体另按逐格规则处理。"
    error = shape_state_error(state)
    if error:
        return error
    if name in FIXTURES:
        return fixture_raw_error(root, state)
    if name in GATE_BLOCKS:
        return gate_raw_state_error(root) or _embedded_gate(state)
    return None


def _embedded_gate(state):
    if state["states"].get("in_wall_bit"):
        return "GATE_IN_WALL_UNSUPPORTED", "暂不支持嵌墙栅栏门。"
    return None


def _candidate(state):
    name = state["name"]
    if name in CUBE_BLOCKS:
        return not cube_state_error(state)
    if name in SUPPORTED_SHAPE_BLOCKS:
        return not shape_state_error(state) and not (name in GATE_BLOCKS and _embedded_gate(state))
    return False


def build_report(scene, details):
    """Use compact reason codes on affected cells. Keep template arrays single-copy."""
    reasons = {}
    counts = Counter()
    sampled = set()
    checked = set()
    for item in scene["blocks"]:
        state = item["state"]
        error = details["source_errors"].get(tuple(item["pos"]))
        if error:
            code, message = error
            item["write_restriction"] = code
            counts[code] += 1
            reasons[code] = message
        name = state["name"]
        if not item.get("read_status") and name in CUBE_BLOCKS and not error and name not in checked:
            if _candidate(state):
                sampled.add(name)
                checked.add(name)
    templates = {s["name"] for s in scene["template_states"] if _candidate(s)}
    derived = {s["name"] for s in scene["derived_states"] if _candidate(s)}
    return {
        "schema": "write-preflight/v1", "advisory_only": True,
        "dimension_supported": scene["dimension"] == "minecraft:overworld",
        "max_changes": MAX_PATCH_CHANGES,
        "restricted_chunks": details["restricted_chunks"],
        "preserved_extra_layers": details["preserved_extra_layers"],
        "source_reasons": reasons, "source_counts": dict(counts),
        "materials": {
            "template_names": sorted(templates),
            "sampled_cube_names": sorted(sampled),
            "derived_shape_names": sorted(derived),
            "candidate_names_count": len(templates | sampled | derived),
        },
        "checks_pending": ["exact_after_nbt", "world_sample_ambiguity", "transition",
                           "support_and_neighbors", "baseline_freshness", "gui_confirmation"],
    }
