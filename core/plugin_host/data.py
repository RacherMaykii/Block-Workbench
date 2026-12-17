"""Versioned JSON data owned by the host, separate from projects and user settings."""
from copy import deepcopy
import json
import uuid

from .preferences import read_json, write_json
from .storage import PluginStorage


def validate_schema(plugin):
    target = plugin.get("data_version", 1)
    if type(target) is not int or not 1 <= target <= 100:
        raise ValueError("插件数据版本须为 1 到 100。")
    steps = plugin.get("migrations", {})
    if not isinstance(steps, dict) or set(steps) != {str(i) for i in range(1, target)}:
        raise ValueError("数据迁移必须逐版声明，不能跳过中间版本。")
    for step in steps.values():
        if not isinstance(step, dict) or set(step) - {"rename", "defaults"}:
            raise ValueError("迁移仅支持重命名和补充默认值。")
        rename, defaults = step.get("rename", {}), step.get("defaults", {})
        if not isinstance(rename, dict) or not isinstance(defaults, dict):
            raise ValueError("迁移规则必须使用 JSON 对象。")
        if any(not isinstance(v, str) or not v for v in rename.values()) or set(rename) & set(rename.values()):
            raise ValueError("迁移目标有冲突。")
        if len(set(rename.values())) != len(rename):
            raise ValueError("多个字段不能迁移到同一目标。")
    json.dumps(steps, allow_nan=False)


class PluginData:
    def __init__(self, root, plugin):
        self.storage = PluginStorage(root, plugin["id"])
        self.version = plugin.get("data_version", 1)
        self.steps = plugin.get("migrations", {})

    def load(self, *, preview=False):
        path = self.storage.path("data.json")
        exists = path.exists()
        if exists:
            document = read_json(path)
            current, values = document.get("version"), document.get("values")
            if type(current) is not int or current < 1 or not isinstance(values, dict):
                raise ValueError("插件数据损坏，已拒绝覆盖。")
            if current > self.version:
                raise ValueError("已有插件数据版本更高，请切换到兼容版本。")
        else:
            current, values = 1, {}
        if current != self.version:
            values = deepcopy(values)
            for index in range(current, self.version):
                step = self.steps[str(index)]
                for old, new in step.get("rename", {}).items():
                    if old in values:
                        if new in values:
                            raise ValueError("迁移目标已存在：" + new)
                        values[new] = values.pop(old)
                for key, value in step.get("defaults", {}).items():
                    values.setdefault(key, deepcopy(value))
            if preview:
                return values
            if exists:
                backup = self.storage.path(f"data-v{current}-{uuid.uuid4().hex}.json")
                write_json(backup, document)
            write_json(path, {"version": self.version, "values": values})
        return values

    def save(self, values):
        if not isinstance(values, dict):
            raise ValueError("插件数据必须是 JSON 对象。")
        json.dumps(values, allow_nan=False)
        self.load()
        write_json(self.storage.path("data.json"), {"version": self.version, "values": values})
