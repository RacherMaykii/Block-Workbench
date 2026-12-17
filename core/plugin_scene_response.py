"""Scene response assembly with host-selected versioned block templates."""
from core.plugin_block_templates import load_template_catalog
from core.plugin_preflight import build_report
from core.plugin_export_capabilities import preview_derived_shape_states


def scene_response(baseline, region, blocks, state_key, diagnostics=None, excluded=None, protection=None, preflight=None):
    blocks = list(blocks)
    templates = load_template_catalog(baseline.world_path)
    items = []
    for pos, state, status in blocks:
        item = {"pos": list(pos), "state": state}
        if status is not None:
            item["read_status"] = status
        items.append(item)
    result = {
        "baseline_id": baseline.baseline_id,
        "dimension": baseline.dimension,
        "region": region,
        "blocks": items,
        "entity_protection": protection or {"positions": [], "locked_chunks": []},
        "derived_states": preview_derived_shape_states(blocks, state_key),
        "template_states": templates.states,
        "template_info": templates.info,
    }
    if diagnostics is not None:
        result["read_diagnostics"] = diagnostics
        result["excluded_regions"] = excluded or []
    if preflight:
        result["write_preflight"] = build_report(result, preflight)
    return result
