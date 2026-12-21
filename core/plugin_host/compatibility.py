"""Declarative version ranges, bundled libraries and plugin dependencies."""
from functools import lru_cache
import re

from core.constants import APP_VERSION


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,12}){0,2}", value):
        raise ValueError("版本号必须使用数字和点，如 0.1.0。")
    parts = tuple(map(int, value.split(".")))
    return parts + (0,) * (3 - len(parts))


@lru_cache
def library(name):
    # Never import a module specified by an archive.
    if name == "PySide6":
        import PySide6 as module
    elif name == "numpy":
        import numpy as module
    elif name == "Pillow":
        import PIL as module
    else:
        raise ValueError("不支持的运行库：" + name)
    return module.__version__


def validate_manifest(p):
    if "mcp" in p:
        from core.mcp_schema import compatibility
        compatibility(p["mcp"])
    host = p.get("host_version", {})
    if not isinstance(host, dict) or set(host) - {"min", "max_exclusive"}:
        raise ValueError("宿主版本范围无效。")
    for value in host.values():
        version(value)
    if len(host) == 2 and version(host["min"]) >= version(host["max_exclusive"]):
        raise ValueError("宿主版本范围为空。")
    deps = p.get("dependencies", {})
    if not isinstance(deps, dict) or set(deps) - {"libraries", "plugins"}:
        raise ValueError("依赖必须声明为 libraries 或 plugins。")
    for group, items in deps.items():
        if not isinstance(items, dict) or len(items) > 32:
            raise ValueError("依赖列表格式错误。")
        for name, minimum in items.items():
            version(minimum)
            if group == "libraries":
                if name not in ("PySide6", "numpy", "Pillow"):
                    raise ValueError("不支持的运行库：" + name)
            elif name == p["id"] or not re.fullmatch("[a-z][a-z0-9_]{0,63}", name):
                raise ValueError("插件依赖 ID 无效或引用了自身。")


def check(p, installed, enabled, *, local_only=False):
    seen = set()
    stack = set()

    def visit(item):
        pid = item["id"]
        if pid in stack or len(stack) > 64:
            raise ValueError("插件依赖存在循环或层级过深：" + pid)
        if pid in seen:
            return
        stack.add(pid)
        host = item.get("host_version", {})
        if "min" in host and version(APP_VERSION) < version(host["min"]):
            raise ValueError(f"{pid} 需要方块工坊 ≥ {host['min']}，当前为 {APP_VERSION}。")
        if "max_exclusive" in host and version(APP_VERSION) >= version(host["max_exclusive"]):
            raise ValueError(f"{pid} 需要方块工坊 < {host['max_exclusive']}。")
        deps = item.get("dependencies", {})
        for name, minimum in deps.get("libraries", {}).items():
            try:
                actual = library(name)
            except ImportError as exc:
                raise ValueError("运行库不可用：" + name) from exc
            if version(actual) < version(minimum):
                raise ValueError(f"{pid} 需要 {name} ≥ {minimum}，当前为 {actual}。")
        if not local_only:
            for name, minimum in deps.get("plugins", {}).items():
                target = installed.get(name)
                if not target or version(target["version"]) < version(minimum):
                    raise ValueError(f"{pid} 需要插件 {name} ≥ {minimum}。")
                if not enabled(name):
                    raise ValueError("请先启用依赖插件：" + name)
                visit(target)
        stack.remove(pid)
        seen.add(pid)

    visit(p)
