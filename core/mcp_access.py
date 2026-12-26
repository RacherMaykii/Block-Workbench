"""Stable discovery for clients that cache the first MCP tools/list response.

These descriptors never list installed plugins. The GUI checks every delegated
call against the current published definition and the current connection.
"""
import re

from core.mcp_contract import Denied, TOKEN, tool

KEY = {"type": "string", "pattern": r"^plugin\.[a-z0-9_-]+\.[a-z][a-z0-9_]*$", "maxLength": 120}
ARGS = {"type": "object", "description": "Exact input object declared by describe_plugin_tool."}
VIEW = {"type": "string", "maxLength": 96, "pattern": "^[a-zA-Z0-9_.-]{1,96}$"}

REQUESTS = {
    "get_plugin_request": tool("get_plugin_request", "Poll a plugin draft ticket. Completed means processed only.",
                               {"ticket": TOKEN}),
    "cancel_plugin_request": tool("cancel_plugin_request", "Cancel a pending plugin draft ticket.", {"ticket": TOKEN}),
}

ACCESS = {
    "describe_plugin_tool": tool("describe_plugin_tool",
        "Look up the current input schema for a full name from list_plugin_tools. No execution.",
        {"tool": KEY}),
    "read_plugin_data": tool("read_plugin_data",
        "Read a published plugin query. For AI Building start with tool=plugin.build_workspace.request, arguments={}. "
        "Use list_plugin_tools after sharing and after each submission.", {"tool": KEY, "arguments": ARGS}),
    "get_plugin_image": tool("get_plugin_image",
        "Fetch one authorized PNG, e.g. plugin.build_workspace.preview with IDs from the current views query.",
        {"tool": KEY, "snapshot_id": VIEW, "view_id": VIEW}),
    "submit_plugin_request": tool("submit_plugin_request",
        "Send a typed draft, progress or delivery request. For AI Building describe plugin.build_workspace.submit "
        "first. Poll get_plugin_request with the returned ticket. Cannot confirm or write worlds.",
        {"tool": KEY, "arguments": ARGS}),
}
KINDS = {"read_plugin_data": "read", "get_plugin_image": "image", "submit_plugin_request": "request"}


def resolve(name, args, catalog, plugins):
    """Return only a currently granted plugin entry. Never route host calls or templates."""
    required = ACCESS[name]["inputSchema"]["required"]
    if not isinstance(args, dict) or set(args) != set(required):
        raise Denied("插件入口参数不完整或包含未知字段。")
    key = args["tool"]
    if (not isinstance(key, str) or len(key) > KEY["maxLength"] or not re.fullmatch(KEY["pattern"], key)
            or key not in catalog or catalog[key][0] != "plugins"):
        raise Denied("插件工具不可用。请检查当前连接授权、已共享任务和最新工具列表。")
    plugin = next((p for p in plugins if key in p.entries), None)
    if not plugin or key in plugin.writers:
        raise Denied("插件工具未开放。")
    kind = plugin.extensions.get(key, {}).get("kind", "read")
    if kind not in KINDS.values() or (name in KINDS and kind != KINDS[name]):
        raise Denied("该入口不能调用此类插件工具。")
    if name == "describe_plugin_tool":
        return key, dict(catalog[key][1], plugin_kind=kind)
    if name == "get_plugin_image":
        return key, {k: args[k] for k in ("snapshot_id", "view_id")}
    if not isinstance(args["arguments"], dict):
        raise Denied("插件参数必须是对象。")
    return key, args["arguments"]
