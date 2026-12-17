"""User-owned preferences are separate from installed packages and project data."""
import json
import os
from pathlib import Path
import re
import tempfile

from .storage import PluginStorage


def read_json(path):
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("配置文件必须为 JSON 对象")
    return value


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(text, encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class Preferences:
    def __init__(self, root):
        self.path = root / "plugin_registry.json"
        self.safe_mode = os.environ.get("BW_DISABLE_PLUGINS") == "1"
        self.error = ""
        try:
            self.values = read_json(self.path)
            if not all(isinstance(item, dict) for item in self.values.values()):
                raise ValueError("插件状态格式错误")
            changed = False
            for item in self.values.values():
                if not isinstance(item.get("shortcut", ""), str) or not isinstance(item.get("order", []), list) or type(item.get("list", False)) is not bool:
                    raise ValueError("插件导航配置错误")
                if item.pop("disable_next_start", False):
                    item["enabled"] = False
                    changed = True
            if changed:
                write_json(self.path, self.values)
        except (ValueError, OSError, RecursionError) as exc:
            self.values = {}
            self.error = str(exc)
            self.safe_mode = True

    def get(self, pid):
        return self.values.get(pid, {})

    def enabled(self, pid):
        return not self.safe_mode and self.get(pid).get("enabled", True) is True

    def update(self, pid, **changes):
        if self.error:
            raise ValueError(self.error)
        values = {**self.values, pid: {**self.get(pid), **changes}}
        write_json(self.path, values)
        self.values = values


TEXT = {"string", "directory", "file", "multiline", "shortcut", "color"}


def validate(field, value):
    kind = field["type"]
    if kind == "boolean":
        ok = type(value) is bool
    elif kind in TEXT:
        ok = isinstance(value, str) and len(value) <= 32767
        if kind == "color":
            ok = ok and re.fullmatch(r"#[0-9a-fA-F]{6}", value)
    elif kind == "enum":
        ok = value in field["options"]
    else:
        ok = (type(value) is int or (kind == "float" and type(value) is float)) and (
            field["min"] <= value <= field["max"])
    if not ok:
        raise ValueError(f"设置值不合法：{field['key']}")


def fields(plugin):
    schema = plugin.get("settings", {}).get("schema")
    if not schema:
        return {}
    obj = read_json(Path(plugin["path"]) / schema)
    if obj.get("schema_version") != 1 or not isinstance(obj.get("groups"), list):
        raise ValueError("设置清单格式错误")
    result = {}
    for group in obj["groups"]:
        if not isinstance(group, dict) or not isinstance(group.get("fields"), list):
            raise ValueError("设置分组格式错误")
        for raw in group["fields"]:
            if not isinstance(raw, dict) or len(result) >= 128:
                raise ValueError("设置项无效或过多")
            field = dict(raw, group=str(group.get("title", "")))
            key = field.get("key")
            kind = field.get("type")
            if not isinstance(key, str) or not key or key in result or not isinstance(field.get("label"), str):
                raise ValueError("设置项缺少名称或键重复")
            if kind in ("integer", "slider", "float"):
                low, high = field.setdefault("min", 0), field.setdefault("max", 100)
                if not all(type(n) is int or (kind == "float" and type(n) is float) for n in (low, high)) or not -2**31 <= low <= high < 2**31:
                    raise ValueError("设置范围错误")
            elif kind == "enum":
                opts = field.get("options")
                if not isinstance(opts, list) or not opts or not all(isinstance(x, str) for x in opts):
                    raise ValueError("枚举选项错误")
            elif kind != "boolean" and kind not in TEXT:
                raise ValueError("不支持的设置类型")
            if "previous_key" in field and not isinstance(field["previous_key"], str):
                raise ValueError("旧设置键必须为字符串。")
            validate(field, field.get("default"))
            result[key] = field
    return result


class PluginSettings:
    def __init__(self, root, plugin):
        self.storage = PluginStorage(root, plugin["id"])
        self.path = self.storage.path("settings.json")
        self.fields = fields(plugin)
        self.recovered = False
        try:
            self.values = read_json(self.path)
        except (ValueError, RecursionError):
            self.values = read_json(self.storage.path("settings.previous.json"))
            self.recovered = True
        self.listeners = []
        for key, field in self.fields.items():
            try:
                old = field.get("previous_key")
                if key not in self.values and old in self.values:
                    self.values[key] = self.values[old]
                validate(field, self.values.get(key))
            except ValueError:
                self.values[key] = field["default"]

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        if key in self.fields:
            validate(self.fields[key], value)
        self.values[key] = value

    def reset(self):
        self.values = {key: field["default"] for key, field in self.fields.items()}

    def save(self):
        self.storage.path("settings.json")
        if self.path.exists() and not self.recovered:
            write_json(self.storage.path("settings.previous.json"), read_json(self.path))
        if self.recovered and self.path.exists():
            import uuid
            self.path.replace(self.storage.path("settings.invalid-" + uuid.uuid4().hex + ".json"))
        write_json(self.path, self.values)
        self.recovered = False
        for callback in tuple(self.listeners):
            try:
                callback(dict(self.values))
            except Exception as exc:
                self.storage.log(f"settings callback: {exc}")

    def on_changed(self, callback):
        self.listeners.append(callback)
