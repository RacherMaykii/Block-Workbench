"""Register configurable permissions without importing an enabled plugin."""
from core.mcp_contract import PluginSnapshots


def sync_registry(page, installed):
    bridge = getattr(page.host, "mcp_bridge", None)
    if not bridge:
        return
    enabled = {}
    for item in installed:
        pid = item["id"]
        if pid in page.incompatible or pid in page._failed or not page.prefs.enabled(pid):
            continue
        kinds = set(item.get("contributes", {}).get("mcp", ()))
        if not kinds:
            continue
        if kinds - {"template"}:
            kinds.add("read")
        requires_selection = bool(item.get("requires_selection") or item.get("requires", {}).get("selection"))
        identity = (item["version"], str(item.get("path", "")), frozenset(kinds), requires_selection)
        slot = page.mcp_slots.get(pid)
        if not slot or slot.identity != identity:
            slot = PluginSnapshots(pid, bridge.tools.context)
            slot.identity = identity
            slot.requires_selection = requires_selection
            slot.display_name = item["name"]
            slot.declared = frozenset(kinds)
            # Saved choices only prefill a form. They never authorize a client.
            prefs = page.prefs.get(pid)
            saved = prefs.get("mcp_selection")
            slot.defaults = set()
            if prefs.get("mcp_version") == item["version"] and isinstance(saved, list):
                slot.defaults = {k for k in kinds if k in saved and k != "template"}
        enabled[pid] = slot
    old, page.mcp_slots = page.mcp_slots, enabled
    for pid, slot in old.items():
        if enabled.get(pid) is not slot:
            bridge.tools.drop_plugin(slot)
    if old != enabled:
        bridge.changed.emit()
