"""Small, closed JSON Schema subset shared by the plugin loader and MCP host."""
import json
import math
import re

VERSION = 2
FEATURES = frozenset({"snapshots", "templates", "queries", "images", "tasks", "requests"})
DATA_SCOPES = frozenset({"selection", "world", "blocks", "map", "art_read"})
NAME = re.compile("[a-z][a-z0-9_]{0,47}")


def compatibility(spec):
    if not isinstance(spec, dict) or spec.keys() - {"min_api", "requires"}:
        raise ValueError("MCP 声明无效。")
    required = spec.get("requires", [])
    version = spec.get("min_api", 1)
    if (type(version) is not int or not 1 <= version <= VERSION or not isinstance(required, list)
            or any(not isinstance(f, str) or f not in FEATURES for f in required)):
        raise ValueError("插件所需 MCP 接口或版本不可用。")


def detached(value, limit=512*1024):
    raw = json.dumps(value, allow_nan=False, ensure_ascii=False).encode()
    if len(raw) > limit:
        raise ValueError("MCP 数据超过大小限制。")
    return json.loads(raw)


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def schema(value, depth=0):
    """Validate declarations once. No remote refs, executable defaults or regexes."""
    if not depth:
        value = detached(value, 8192)
    if depth > 5 or not isinstance(value, dict):
        raise ValueError("MCP 结构层级无效。")
    kind = value.get("type")
    allowed = {"type"}
    if kind == "object":
        allowed.update(("properties", "required", "additionalProperties"))
        fields = value.get("properties")
        required = value.setdefault("required", [])
        if (not isinstance(fields, dict) or len(fields)>32 or not isinstance(required, list)
                or any(not NAME.fullmatch(k) for k in fields)
                or any(not isinstance(k,str) or k not in fields for k in required)
                or len(set(required)) != len(required)
                or value.setdefault("additionalProperties", False) is not False):
            raise ValueError("MCP 对象必须声明封闭的字段集合。")
        for sub in fields.values():
            schema(sub, depth+1)
    elif kind in ("array", "string"):
        low, high, cap = ("minItems","maxItems",4096) if kind=="array" else ("minLength","maxLength",8192)
        allowed.update((low,high))
        lo,hi = value.setdefault(low,0), value.setdefault(high,cap)
        if type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi <= cap:
            raise ValueError("MCP 长度限制无效。")
        if kind == "array":
            allowed.add("items")
            schema(value.get("items"),depth+1)
    elif kind in ("integer", "number"):
        allowed.update(("minimum","maximum"))
        lo,hi = value.setdefault("minimum",-(2**53-1)), value.setdefault("maximum",2**53-1)
        if not (_number(lo) and _number(hi) and lo <= hi):
            raise ValueError("MCP 数值范围无效。")
    elif kind != "boolean":
        raise ValueError("不支持的 MCP 数据类型。")
    if kind not in ("array","object"):
        allowed.add("enum")
        if "enum" in value:
            choices = value["enum"]
            if not isinstance(choices,list) or not 1 <= len(choices) <= 64 or not all(
                    matches(item,value) for item in choices):
                raise ValueError("MCP 枚举无效。")
    if "default" in value and kind not in ("array","object"):
        allowed.add("default")
        if not matches(value["default"],value):
            raise ValueError("MCP 默认值与字段类型不匹配。")
    if value.keys()-allowed:
        raise ValueError("MCP 结构包含不支持的选项。")
    return value


def matches(value, spec):
    kind = spec["type"]
    if kind == "object":
        fields = spec["properties"]
        return (isinstance(value,dict) and value.keys() <= fields.keys()
                and set(spec["required"]) <= value.keys()
                and all(matches(v, fields[k]) for k,v in value.items()))
    if kind == "array":
        return (isinstance(value,list) and spec["minItems"] <= len(value) <= spec["maxItems"]
                and all(matches(v,spec["items"]) for v in value))
    if "enum" in spec and value not in spec["enum"]:
        return False
    if kind == "boolean":
        return type(value) is bool
    if kind == "string":
        return isinstance(value,str) and spec["minLength"] <= len(value) <= spec["maxLength"]
    return (_number(value) and (kind=="number" or type(value) is int)
            and spec["minimum"] <= value <= spec["maximum"])
