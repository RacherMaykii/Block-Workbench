"""Small read-only tool contract shared by the host and the stdio bridge (no Qt)."""
import json
import re

REQUEST_LIMIT = 32768
RESPONSE_LIMIT = 2 * 1024 * 1024
MAX_PAGE = 128
PAGE = {
    "offset": {"type": "integer", "minimum": 0, "maximum": 10000000, "default": 0},
    "limit": {"type": "integer", "minimum": 1, "maximum": MAX_PAGE, "default": 64},
}
XYZ = {"type": "array", "items": {"type": "integer", "minimum": -30000000, "maximum": 30000000},
       "minItems": 3, "maxItems": 3}
REGION = {"origin": XYZ, "size": dict(XYZ, items={"type": "integer", "minimum": 1, "maximum": 64})}
SCOPES = {
    "world": "存档概要（不含文件路径）",
    "selection": "当前选区与地图范围",
    "map": "地图预览（无选区时为全图）",
    "blocks": "选中区块内的方块数据",
    "plugins": "已加载插件发布的只读数据",
}


def tool(name, description, fields=None, optional=False):
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": fields or {},
                            "required": [] if optional else list(fields or {}), "additionalProperties": False}}


TOOLS = {
    "get_app_info": ("", tool("get_app_info", "Check the Block Workbench connection and authorization.")),
    "get_capabilities": ("", tool("get_capabilities", "List current read permissions and available tools.")),
    "get_world_info": ("world", tool("get_world_info", "Current safe world name, generator, mode and dimension.")),
    "get_selection": ("selection", tool("get_selection", "Page through selected chunk X,Z coordinates.", PAGE, True)),
    "get_map_preview": ("map", tool("get_map_preview", "PNG of the rendered selection bounds or loaded map.")),
    "get_block": ("blocks", tool("get_block", "Read one selected block at absolute [x,y,z].", {"pos": XYZ})),
    "read_region": ("blocks", tool("read_region", "Read selected XYZ box, max 64x16x64 and 4096 cells. "
                                  "Palette indices in Y,Z,X order; -1 means unknown.", REGION)),
    "get_block_statistics": ("blocks", tool("get_block_statistics", "Count visible block names in a selected "
                                            "XYZ box up to 64x16x64. Unknown cells count separately.", REGION)),
    "list_plugin_tools": ("plugins", tool("list_plugin_tools", "List authorized plugin snapshot tools.")),
}


class Denied(Exception):
    """Only these messages may cross the IPC boundary."""


def validate(args, schema):
    fields = schema["properties"]
    if not isinstance(args, dict) or args.keys() - fields.keys() or set(schema["required"]) - args.keys():
        raise Denied("参数不符合工具定义。")

    def check(value, spec):
        if spec["type"] == "array":
            return isinstance(value, list) and len(value) == 3 and all(check(n, spec["items"]) for n in value)
        return type(value) is int and spec["minimum"] <= value <= spec["maximum"]

    if not all(check(value, fields[key]) for key, value in args.items()):
        raise Denied("坐标或分页参数无效。")


def page(rows, args):
    start, count = args.get("offset", 0), args.get("limit", 64)
    end = start + count
    return {"total": len(rows), "offset": start, "next_offset": end if end < len(rows) else None,
            "items": rows[start:end]}


class PluginSnapshots:
    """Plugins push inert JSON snapshots. No external call invokes a plugin callback."""
    def __init__(self, plugin_id, context):
        self.prefix = "plugin." + plugin_id + "."
        self.context = context
        self.entries = {}

    def register(self, name, description):
        full = self.prefix + name
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", name) or len(full) > 120:
            raise ValueError("无效的 MCP 工具名。")
        if not description.strip() or len(description) > 200 or full in self.entries or len(self.entries) >= 16:
            raise ValueError("工具重复、超出数量限制或缺少简短说明。")
        self.entries[full] = (tool(full, description, PAGE, True), None, [])
        return full

    def publish(self, name, rows):
        key = self.prefix + name
        definition = self.entries[key][0]
        marker = self.context()
        if not marker or not isinstance(rows, list) or len(rows) > 10000:
            raise ValueError("需要安全存档和不超过 10000 条的列表。")
        payload = json.dumps(rows, ensure_ascii=False, allow_nan=False).encode()
        if len(payload) > 512 * 1024:
            raise ValueError("插件快照不能超过 512 KiB。")
        self.entries[key] = (definition, marker, json.loads(payload))

    def unregister(self, name):
        self.entries.pop(self.prefix + name, None)

    def clear_data(self):
        for key, (definition, _, _) in self.entries.items():
            self.entries[key] = definition, None, []
