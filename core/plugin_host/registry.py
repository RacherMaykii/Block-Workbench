from __future__ import annotations

import importlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import uuid
import zipfile

from core import diagnostics


from .preferences import Preferences, fields
from . import compatibility
from .data import PluginData, validate_schema

API_VERSION = 2
LOCATIONS = {
    "archive.sidebar": "存档侧栏", "chunk.sidebar": "区块侧栏", "chunk.toolbar": "区块工具栏",
    "chunk.more": "更多功能", "chunk.context_menu": "区块右键菜单",
    "map_art.sidebar": "地图画侧栏", "map_art.context_menu": "地图画右键菜单",
    "player.sidebar": "玩家侧栏", "world_tools.sidebar": "世界工具",
    "status_bar": "状态栏",
}
MAX_FILES = 1000
MAX_TOTAL_BYTES = 32 * 1024 * 1024
MAX_FILE_BYTES = 8 * 1024 * 1024
_ID = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\Z")
_ENTRY = re.compile(r"([a-z][a-z0-9_]*)(?:\.([a-z][a-z0-9_]*))+:([a-z][a-z0-9_]*)\Z")
_ALLOWED = {".py", ".json", ".md", ".txt", ".png", ".jpg", ".jpeg", ".svg", ".qss", ".vert", ".frag"}
_ICON_SUFFIXES = {".png", ".jpg", ".jpeg", ".svg"}
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class PluginError(ValueError):
    pass


def plugin_data_root() -> Path:
    override = os.environ.get("BW_PLUGIN_DATA_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share"))) / "BlockWorkbench"


def _safe_parts(name: str) -> tuple[str, ...]:
    if not name or "\\" in name or "\x00" in name or name.startswith("/"):
        raise PluginError("插件包含非法路径。")
    parts = PurePosixPath(name).parts
    if not parts or any(p in {".", ".."} or any(c in p for c in ':<>"|?*') or any(ord(c) < 32 for c in p) or p.endswith((".", " ")) or p.split(".")[0].upper() in _RESERVED for p in parts):
        raise PluginError("插件包含不安全的路径。")
    return parts


def _manifest(value: object) -> dict:
    if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] not in (1, 2):
        raise PluginError("不支持的插件清单版本。")
    for field in ("id", "name", "version", "entry"):
        if not isinstance(value.get(field), str):
            raise PluginError(f"插件清单缺少 {field}。")
    if not _ID.fullmatch(value["id"]) or len(value["version"]) > 40 or not _VERSION.fullmatch(value["version"]):
        raise PluginError("插件 ID 或版本格式错误。")
    if not value["name"].strip() or len(value["name"]) > 100 or not _ENTRY.fullmatch(value["entry"]):
        raise PluginError("插件名称或入口格式错误。")
    if value["id"].upper() in _RESERVED:
        raise PluginError("插件 ID 为系统保留名称。")
    if type(value.get("host_api")) is not int or value["host_api"] != value["schema_version"]:
        raise PluginError(f"插件需要不兼容的本体接口，当前为 v{API_VERSION}。")
    if value.get("dependencies") == []:
        value = {**value, "dependencies": {}}
    try:
        compatibility.validate_manifest(value)
        validate_schema(value)
    except ValueError as exc:
        raise PluginError(str(exc)) from exc
    description = value.get("description", "")
    if not isinstance(description, str) or len(description) > 240:
        raise PluginError("插件简介格式错误。")
    requires_selection = value.get("requires_selection", False)
    if not isinstance(requires_selection, bool):
        raise PluginError("插件 requires_selection 必须是布尔值。")
    clip_action = value.get("clip_action")
    if clip_action is not None and (not isinstance(clip_action, str) or not clip_action.strip() or len(clip_action) > 40):
        raise PluginError("插件 clip_action 格式错误。")
    icon = value.get("icon")
    if icon is not None:
        if not isinstance(icon, str):
            raise PluginError("插件图标路径格式错误。")
        parts = _safe_parts(icon)
        if Path(parts[-1]).suffix.lower() not in _ICON_SUFFIXES:
            raise PluginError("插件图标必须是 PNG、JPG 或 SVG。")
        value = {**value, "icon": "/".join(parts)}
    value = {
        **value,
        "description": description.strip(),
        "requires_selection": requires_selection,
        "clip_action": clip_action.strip() if isinstance(clip_action, str) else None,
    }
    for key in ("author", "category", "homepage", "issues"):
        if not isinstance(value.get(key, ""), str):
            raise PluginError("插件作者或分类格式错误。")
    for key in ("requires", "contributes", "settings"):
        if not isinstance(value.get(key, {}), dict):
            raise PluginError(f"插件 {key} 格式错误。")
    requires = value.get("requires", {})
    if any(type(option) is not bool for option in requires.values()):
        raise PluginError("插件运行条件必须为布尔值。")
    value["requires_selection"] |= requires.get("selection", False)
    contrib = value.get("contributes", {})
    permissions = contrib.get("mcp", [])
    if not isinstance(permissions, list) or any(
            kind not in ("read", "image", "request", "task", "template") for kind in permissions):
        raise PluginError("contributes.mcp 必须列出支持的 MCP 权限。")
    nav = contrib.get("navigation", {})
    if not isinstance(nav, dict) or not isinstance(contrib.get("page", {}), dict):
        raise PluginError("插件页面配置错误。")
    actions = contrib.get("actions", [])
    if not isinstance(actions, list) or len(actions) > 32:
        raise PluginError("插件操作列表错误。")
    ids = set()
    for action in actions:
        if not isinstance(action, dict) or not isinstance(action.get("id"), str) or not _ID.fullmatch(action["id"]) or action["id"] in ids:
            raise PluginError("插件操作 ID 无效或重复。")
        ids.add(action["id"])
        if not isinstance(action.get("command", ""), str) or type(action.get("default_visible", True)) is not bool:
            raise PluginError("插件操作命令或显示条件无效。")
        if not isinstance(action.get("location"), str) or action["location"] not in LOCATIONS:
            raise PluginError("不支持的插件操作位置。")
        if not isinstance(action.get("title"), str) or not 1 <= len(action["title"]) <= 40:
            raise PluginError("插件操作名称无效。")
        if not isinstance(action.get("requires", []), list) or not all(x in ("world", "map", "selection") for x in action.get("requires", [])):
            raise PluginError("插件操作条件无效。")
    for name, suffixes in resources(value):
        if not isinstance(name, str) or Path(_safe_parts(name)[-1]).suffix.lower() not in suffixes:
            raise PluginError("插件资源路径无效。")
    return value


def resources(plugin):
    for key in ("readme", "changelog", "license_file"):
        if key in plugin:
            yield plugin[key], {".md", ".txt", ""}
    if "schema" in plugin.get("settings", {}):
        yield plugin["settings"]["schema"], {".json"}
    for action in plugin.get("contributes", {}).get("actions", []):
        if "icon" in action:
            yield action["icon"], _ICON_SUFFIXES


def inspect_archive(path):
    with zipfile.ZipFile(path) as archive:
        options = [key for key in ("plugin.json", "manifest.json") if key in archive.namelist()]
        if len(options) != 1 or archive.getinfo(options[0]).file_size > MAX_FILE_BYTES:
            raise PluginError("插件包需要且仅能包含一份有效根清单。")
        return _manifest(json.loads(archive.read(options[0]).decode("utf-8")))


class PluginManager:
    def __init__(self, data_root: Path):
        self.data_root = Path(data_root).resolve()
        self.install_root = self.data_root / "plugins"
        self._factories: dict[str, object] = {}
        self.preferences = Preferences(self.data_root)

    def versions(self) -> list[dict]:
        result = []
        if not self.install_root.is_dir() or _is_link(self.install_root):
            return result
        for path in sorted(self.install_root.glob("*/*/plugin.json")):
            try:
                if _is_link(path) or any(_is_link(p) for p in (path.parent, path.parent.parent)):
                    continue
                manifest = _manifest(json.loads(path.read_text(encoding="utf-8")))
                if path.parent.name != manifest["version"] or path.parent.parent.name != manifest["id"]:
                    continue
                result.append({**manifest, "path": str(path.parent)})
            except (ValueError, OSError, TypeError, RecursionError):
                continue
        return result

    def list_installed(self) -> list[dict]:
        latest = {}
        for item in self.versions():
            selected = self.preferences.get(item["id"]).get("active_version")
            if selected == item["version"]:
                latest[item["id"]] = item
                continue
            if selected and latest.get(item["id"], {}).get("version") == selected:
                continue
            previous = latest.get(item["id"])
            if previous is None or tuple(map(int, item["version"].split("."))) > tuple(map(int, previous["version"].split("."))):
                latest[item["id"]] = item
        return sorted(latest.values(), key=lambda item: item["id"])

    def check_compatibility(self, plugin, installed=None, *, local_only=False):
        if installed is None:
            installed = {p["id"]: p for p in self.list_installed()}
        try:
            compatibility.check(plugin, installed, self.preferences.enabled, local_only=local_only)
        except ValueError as exc:
            raise PluginError(str(exc)) from exc

    def _check_target(self, plugin):
        self.check_compatibility(plugin)
        try:
            PluginData(self.data_root, plugin).load(preview=True)
        except (ValueError, RecursionError) as exc:
            raise PluginError(f"插件数据迁移预检失败：{exc}") from exc

    def select_version(self, plugin_id, version):
        target = next((p for p in self.versions() if p["id"] == plugin_id and p["version"] == version), None)
        if not target:
            raise PluginError("指定版本不存在")
        self._check_target(target)
        self.preferences.update(plugin_id, active_version=version)
        self._factories.pop(plugin_id, None)

    def install(self, archive: Path, *, expected=None, check_only=False) -> dict:
        if _is_link(self.install_root):
            raise PluginError("插件根目录包含链接，拒绝安装。")
        archive = Path(archive).resolve()
        operation_id = None if check_only else diagnostics.log_operation_start("plugin_install", {}, "plugin_host")
        staging = self.install_root / (".install-" + uuid.uuid4().hex)
        try:
            with zipfile.ZipFile(archive) as package:
                infos = package.infolist()
                if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
                    raise PluginError("插件包超过首版大小限制。")
                names = set()
                for info in infos:
                    parts = _safe_parts(info.orig_filename)
                    key = "/".join(parts).casefold()
                    if key in names:
                        raise PluginError("插件包含有重复路径。")
                    names.add(key)
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))):
                        raise PluginError("插件包不允许链接或特殊文件。")
                    if info.flag_bits & 1 or info.file_size > MAX_FILE_BYTES:
                        raise PluginError("插件包含有加密或过大的文件。")
                    if not info.is_dir() and parts[-1] != "LICENSE" and Path(parts[-1]).suffix.lower() not in _ALLOWED:
                        raise PluginError("插件含有不支持的文件类型，首版不安装原生库或脚本环境。")
                roots = [key for key in ("plugin.json", "manifest.json") if key in package.namelist()]
                if len(roots) != 1:
                    raise PluginError("插件包需要且仅能包含一份根清单。")
                manifest = _manifest(json.loads(package.read(roots[0]).decode("utf-8")))
                if check_only:
                    self.check_compatibility(manifest, local_only=True)
                else:
                    self._check_target(manifest)
                if expected is not None and manifest != expected:
                    raise PluginError("安装包已更改，请重新选择。")
                if manifest.get("icon") and manifest["icon"] not in {info.filename for info in infos if not info.is_dir()}:
                    raise PluginError("插件清单指定的图标不存在。")
                previous = next((item for item in self.list_installed() if item["id"] == manifest["id"]), None)
                if previous and tuple(map(int, manifest["version"].split("."))) <= tuple(map(int, previous["version"].split("."))):
                    raise PluginError("该插件已经安装此版本或更高版本，请导入更新的插件包。")
                module, _ = manifest["entry"].split(":")
                module_parts = module.split(".")
                required = {f"{module_parts[0]}/__init__.py", "/".join(module_parts) + ".py"}
                if not required.issubset({i.filename for i in infos}):
                    raise PluginError("插件缺少入口模块或包初始化文件。")
                staging.mkdir(parents=True, exist_ok=False)
                for info in infos:
                    destination = staging.joinpath(*_safe_parts(info.filename))
                    if info.is_dir():
                        destination.mkdir(parents=True, exist_ok=True)
                    else:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        with package.open(info) as source, destination.open("xb") as target:
                            shutil.copyfileobj(source, target)
                        if destination.suffix == ".py":
                            try:
                                compile(destination.read_bytes(), info.filename, "exec")
                            except (SyntaxError, ValueError) as exc:
                                raise PluginError(f"插件代码语法错误：{info.filename}") from exc
                if roots[0] != "plugin.json":
                    (staging / roots[0]).rename(staging / "plugin.json")
                if any(not (staging / name).is_file() for name, _ in resources(manifest)):
                    raise PluginError("插件清单指定的资源不存在。")
                fields({**manifest, "path": staging})
                if check_only:
                    return manifest
                parent = self.install_root / manifest["id"]
                if _is_link(parent):
                    raise PluginError("插件安装目录包含链接。")
                had_parent = parent.exists()
                parent.mkdir(exist_ok=True)
                destination = parent / manifest["version"]
                try:
                    staging.rename(destination)
                    if self.preferences.get(manifest["id"]).get("active_version"):
                        try:
                            self.preferences.update(manifest["id"], active_version=manifest["version"])
                        except Exception:
                            destination.rename(staging)
                            raise
                except Exception:
                    if not had_parent:
                        parent.rmdir()
                    raise
                self._factories.pop(manifest["id"], None)
            diagnostics.log_operation_summary(operation_id, True, 0, {"file_count": len(infos)}, module="plugin_host")
            return {**manifest, "path": str(destination)}
        except Exception as exc:
            if not check_only:
                diagnostics.log_operation_summary(operation_id, False, 0, errors=[type(exc).__name__], module="plugin_host")
            raise
        finally:
            # This is only the freshly generated staging directory, never a user path.
            if staging.parent == self.install_root and staging.name.startswith(".install-") and staging.exists():
                shutil.rmtree(staging)

    def uninstall(self, plugin_id: str) -> dict:
        """Remove all installed code versions while preserving plugin data."""
        if not isinstance(plugin_id, str) or not _ID.fullmatch(plugin_id):
            raise PluginError("插件 ID 格式错误。")
        target = self.install_root / plugin_id
        if not target.exists():
            raise PluginError("插件未安装。")
        install_root = self.install_root.resolve()
        if _is_link(self.install_root) or _is_link(target) or target.resolve().parent != install_root:
            raise PluginError("插件安装目录不安全，已拒绝卸载。")
        for directory, names, files in os.walk(target, topdown=True, followlinks=False):
            base = Path(directory)
            for name in (*names, *files):
                if _is_link(base / name):
                    raise PluginError("插件目录包含链接，已拒绝卸载。")
        operation_id = diagnostics.log_operation_start("plugin_uninstall", {"plugin_id": plugin_id}, "plugin_host")
        try:
            versions = [path.name for path in target.iterdir() if path.is_dir()]
            shutil.rmtree(target)
            self._factories.pop(plugin_id, None)
            namespaces = {f"bw_extension_{plugin_id}_{v.replace('.', '_')}" for v in versions}
            for name in list(sys.modules):
                if name.partition(".")[0] in namespaces:
                    del sys.modules[name]
            diagnostics.log_operation_summary(operation_id, True, 0, {"version_count": len(versions)}, module="plugin_host")
            return {
                "id": plugin_id,
                "removed_versions": sorted(versions),
                "plugin_data_preserved": True,
                "plugin_data_path": str(self.data_root / "plugin_data" / plugin_id),
            }
        except Exception as exc:
            diagnostics.log_operation_summary(operation_id, False, 0, errors=[type(exc).__name__], module="plugin_host")
            raise

    def _factory(self, plugin_id):
        if not self.preferences.enabled(plugin_id):
            raise PluginError("插件已停用。")
        installed = next((item for item in self.list_installed() if item["id"] == plugin_id), None)
        if installed is None:
            raise PluginError("插件未安装或清单已损坏。")
        self.check_compatibility(installed)
        PluginData(self.data_root, installed).load()
        if plugin_id not in self._factories:
            module, factory_name = installed["entry"].split(":")
            package_name, _, submodule = module.partition(".")
            package_path = Path(installed["path"]) / package_name
            namespace = f"bw_extension_{plugin_id}_{installed['version'].replace('.', '_')}"
            try:
                spec = importlib.util.spec_from_file_location(namespace, package_path / "__init__.py", submodule_search_locations=[str(package_path)])
                if spec is None or spec.loader is None:
                    raise PluginError("无法加载插件包。")
                package = importlib.util.module_from_spec(spec)
                sys.modules[namespace] = package
                spec.loader.exec_module(package)
                entry = importlib.import_module(f"{namespace}.{submodule}")
                factory = getattr(entry, factory_name)
                if not callable(factory):
                    raise PluginError("插件入口不可调用。")
                self._factories[plugin_id] = factory
            except Exception:
                for key in list(sys.modules):
                    if key == namespace or key.startswith(namespace + "."):
                        del sys.modules[key]
                raise
        return self._factories[plugin_id]

    def create_page(self, plugin_id: str, api, parent=None):
        return self._factory(plugin_id)(api, parent=parent)

    def create_settings_page(self, plugin_id, api, parent):
        factory = self._factory(plugin_id)
        module = sys.modules[factory.__module__]
        return module.create_settings_page(api, parent=parent)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())
