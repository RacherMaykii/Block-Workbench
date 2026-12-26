"""Fixed MCP entry points; no plugin import in the host or stdio process."""
from core.mcp_contract import PAGE, TOKEN, XYZ, tool


def _tool(name, description, fields, *required):
    definition = tool(name, description, fields)
    definition["inputSchema"]["required"] = list(required)
    return definition


BOX = {"min": XYZ, "max": XYZ}
SNAPSHOT = {"snapshot_id": TOKEN}
BUILD = {item["name"]: item for item in (
    _tool("prepare_build_request", "Prepare and share an AI Building draft for the current authorized rectangular selection. "
          "Poll get_build_status. Optional inclusive y_min/y_max; otherwise use automatic height. Never writes worlds.",
          {"description": {"type":"string", "maxLength":8192, "pattern":r"[^\x00-\x08\x0b\x0c\x0e-\x1f]{1,8192}"},
           "stage":{"type":"string","enum":["整案","主体","立面","屋顶","内饰","细节"]},
           **{k:{"type":"integer","minimum":-64,"maximum":319} for k in ("y_min","y_max")}}, "description"),
    _tool("get_build_status", "Check preparation, sharing, candidate and accepted batch receipts. No world write.",
          {"ticket":TOKEN}),
    _tool("resume_build_request", "After reauthorization, resume the same interrupted build. Refresh snapshot IDs afterwards.",
          {"request_id":{"type":"string","maxLength":38,"pattern":"patch-[a-f0-9]{32}"}}, "request_id"),
    _tool("scene_slice", "Frozen XYZ [min,max) or positions, up to 4096 cells. Page with offset/limit. Null is unknown.",
          {**SNAPSHOT, **BOX, **PAGE, "positions":{"type":"array","items":XYZ,"minItems":1,"maxItems":4096}}, "snapshot_id"),
    _tool("scene_protections", "Page all frozen protection coordinates. Optional half-open XYZ min/max.",
          {**SNAPSHOT, **BOX, **PAGE}, "snapshot_id"),
    _tool("scene_preflight", "Page frozen column, chunk and excluded layer restrictions. Use scene_slice for exact cells.",
          {**SNAPSHOT, **PAGE}, "snapshot_id"),
    _tool("scene_materials", "Page frozen materials without the summary size cap. variants_json rows start with state_id.",
          {**SNAPSHOT, **PAGE, "name":{"type":"string","pattern":"minecraft:[a-z0-9_]{1,96}","maxLength":106}},
          "snapshot_id"),
    _tool("set_preview_mode", "Switch the current candidate review view only.",
          {**SNAPSHOT, "mode":{"type":"string","enum":["original","patched","diff"]}}, "snapshot_id","mode"),
)}
BUILD_ACTIONS = {"prepare_build_request","resume_build_request","set_preview_mode"}
