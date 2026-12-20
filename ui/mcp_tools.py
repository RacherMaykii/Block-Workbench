"""Host-side read tools. Only the GUI owns the grant and the current world."""
from collections import Counter
from math import prod

from core.constants import APP_VERSION
from core.level_dat import get_int, get_string
from core.mcp_contract import Denied, TOOLS, page, validate
from core.plugin_api import PluginHostAPI
from core.world_changes import revision
from ui.plugin_map_preview import capture_preview


class ReadTools:
    def __init__(self, host):
        self.host = host
        self.scopes = frozenset()
        self.grant = None
        self.epoch = 0
        self.api = None

    def session(self):
        info = self.host.session_info()
        if not info or not info.safe_operation_mode or info.world_path.resolve() == info.original_path.resolve():
            return None
        return PluginHostAPI._session_id(info), self.host.dimension

    def context(self):
        key = self.session()
        if key:
            return key, revision(self.host.session_info().world_path)

    def plugins(self):
        panel = getattr(self.host, "more_functions_page", None)
        for pid, api in getattr(panel, "_apis", {}).items():
            if pid in panel.pages and panel.prefs.enabled(pid) and hasattr(api, "mcp"):
                yield api.mcp

    def authorize(self, scopes):
        if not self.session():
            raise Denied("请先用安全模式打开存档。")
        self.epoch += 1
        self.grant = self.session()
        self.scopes = frozenset(scopes)

    def revoke(self):
        self.epoch += 1
        self.scopes = frozenset()
        self.grant = None

    def check_session(self):
        if self.grant and self.grant != self.session():
            self.revoke()
            return False
        return True

    def catalog(self):
        self.check_session()
        catalog = dict(TOOLS)
        if "plugins" in self.scopes:
            marker = self.context()
            for plugin in self.plugins():
                for key, (definition, context, _) in plugin.entries.items():
                    if marker and marker == context:
                        catalog[key] = ("plugins", definition)
        return catalog

    def request(self, name, args):
        catalog = self.catalog()
        if name not in catalog:
            raise Denied("工具不可用。")
        scope, definition = catalog[name]
        validate(args, definition["inputSchema"])
        if name == "get_app_info":
            return {"app": "Block Workbench", "version": APP_VERSION, "read_only": True,
                    "authorized": bool(self.grant)}
        if name == "get_capabilities":
            return {"permissions": sorted(self.scopes), "tools": [
                key for key, (required, _) in catalog.items() if not required or required in self.scopes]}
        if scope not in self.scopes or not self.grant:
            raise Denied("未授权。请在方块工坊的设置 → 外部控制中授权当前连接。")
        host = self.host
        if host.content_busy() or host.rendering or host.more_functions_page.tasks_running():
            raise Denied("工坊正在执行其他任务，请稍后重试。")
        if name == "get_world_info":
            result = {"dimension": host.dimension, "safe_operation_mode": True}
            if host.level_info:
                result.update(name=get_string(host.level_info, "LevelName"),
                              generator=get_int(host.level_info, "Generator"),
                              game_mode=get_int(host.level_info, "GameType"),
                              difficulty=get_int(host.level_info, "Difficulty"))
            return result
        if name == "list_plugin_tools":
            return {"tools": [key for key in catalog if key.startswith("plugin.")]}
        if scope == "plugins":
            for plugin in self.plugins():
                if name in plugin.entries:
                    return page(plugin.entries[name][2], args)
            raise Denied("插件未加载。")
        if self.api is None:
            panel = host.more_functions_page
            self.api = PluginHostAPI(panel.manager.data_root / "mcp", session_provider=lambda: host.session,
                                     selection_provider=panel._selection_snapshot,
                                     map_preview_provider=lambda: capture_preview(host))
        if name == "get_selection":
            selection = self.api.get_selection()
            selection.pop("invalid_chunks", None)
            return dict(page(selection.pop("chunks"), args), **selection)
        if name == "get_map_preview":
            view = host.map_view
            if not view.map_bounds or host._preview_partial:
                raise Denied("请先完整加载区块地图。")
            left, top, right, bottom = view.map_bounds
            if view.selected:
                xs, zs = zip(*view.selected)
                left, top, right, bottom = min(xs), min(zs), max(xs), max(zs)
            if (right-left+1) * (bottom-top+1) * view.chunk_pixels**2 > 350000:
                raise Denied("预览范围太大，请缩小选区或降低地图精度。")
            return self.api.get_map_preview()
        return self.prepare_blocks(name, args)

    def prepare_blocks(self, name, args):
        origin = args.get("pos", args.get("origin"))
        size = args.get("size", [1, 1, 1])
        x, y, z = origin
        width, height, depth = size
        if height > 16 or (name == "read_region" and prod(size) > 4096):
            raise Denied("切片高度上限为 16，单次读取最多 4096 格，请分块查询。")
        view = self.host.map_view
        chunks = {(cx, cz) for cx in range(x // 16, (x + width - 1) // 16 + 1)
                  for cz in range(z // 16, (z + depth - 1) // 16 + 1)}
        if not view.map_bounds or not chunks <= view.selected:
            raise Denied("只允许读取当前地图选中的区块。")
        context = self.api.get_sample_context()

        def read():
            if name == "get_block":
                return self.api.read_block_samples([origin], context)["blocks"][0]
            result = self.api.read_block_slice(origin, size, context)
            result.pop("context", None)
            if name == "read_region":
                return result
            counts = Counter(result["indices"])
            return {"unknown": counts[-1], "counts": {key: counts[i] for i, key in enumerate(result["palette"])}}

        def current():
            return chunks <= view.selected and context == self.api.get_sample_context()

        return read, current
