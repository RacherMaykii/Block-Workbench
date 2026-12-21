"""Host-side read tools. Only the GUI owns the grant and the current world."""
from collections import Counter
from math import prod

from core.constants import APP_VERSION
from core.level_dat import get_int, get_string
from core.mcp_contract import (ART, CHUNKS, LIBRARY, EXTRA_READ, STAGED, STEPS, REQUEST_LIMIT, RESPONSE_LIMIT,
                               TOKEN, tool, WORLD_WRITES, WRITE_SCOPES, DISK_ACTIONS,
                               MAX_PAGE, Denied, TOOLS, WRITE_TOOLS, page, validate)
from core.mcp_edits import BUDGET, LIMIT
from core.plugin_api import PluginHostAPI
from core.world_changes import revision
from ui.plugin_map_preview import capture_preview
from ui.mcp_jobs import AnalysisJobs, CONTROLS
from core.mcp_schema import matches, VERSION, FEATURES
from core.mcp_requests import PENDING_LIMIT, RECEIPT_LIMIT, RESULT_LIMIT


REQUESTS = {
    "get_plugin_request": tool("get_plugin_request", "Poll a plugin draft request. Completed only means processed.", {"ticket":TOKEN}),
    "cancel_plugin_request": tool("cancel_plugin_request", "Cancel a pending plugin draft request.", {"ticket":TOKEN}),
}


class ReadTools:
    def __init__(self, host):
        self.host = host
        self.scopes = frozenset()
        self.grant = None
        self.epoch = 0
        self.api = None
        self.mode = "read"
        self.allowed = frozenset()
        self.spent = 0
        self.edits = None
        self.plugin_grants = {}
        self.jobs = AnalysisJobs(self)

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

    def permitted(self, plugin, kind):
        return kind in self.plugin_grants.get(plugin, ())

    def drop_plugin(self, plugin):
        if plugin in self.plugin_grants:
            self.revoke()
        plugin.clear_data()

    def writer(self, name):
        if "plugin_edits" in self.scopes and self.can_write():
            for plugin in self.plugins():
                if self.permitted(plugin,"template") and name in plugin.writers:
                    return plugin.writers[name]
        raise Denied("插件写入工具不可用。")

    def can_write(self):
        view = self.host.map_view
        return bool(self.grant and self.mode != "read" and self.grant == self.session()
                    and view.map_bounds and self.allowed and self.allowed == view.selected)

    def authorize(self, scopes, mode="read", *, permissions=None):
        if not self.session():
            raise Denied("请先用安全模式打开存档。")
        scopes = set(scopes) - {"write"}
        if mode not in ("read", "review", "auto"):
            raise Denied("无效授权模式。")
        allowed = frozenset()
        if mode != "read":
            view = self.host.map_view
            if self.host.dimension != "minecraft:overworld" or not view.map_bounds or not view.selected:
                raise Denied("请先在主世界区块地图上框选写入区域。")
            if not {"selection", "blocks"} <= scopes:
                raise Denied("写入需要同时授权选区和方块数据。")
            allowed = frozenset(view.selected)
            scopes.add("write")
        else:
            scopes.difference_update(WRITE_SCOPES)
        active = set(self.plugins())
        if permissions is None:
            # Compatibility for in-process callers of the original grant API.
            permissions = {p:{"read","template"} for p in active}
        if not permissions.keys() <= active:
            raise Denied("插件已变更，请重新授权。")
        self.revoke()
        for plugin, kinds in permissions.items():
            granted = set()
            if "plugins" in scopes and "read" in kinds:
                granted = {"read","image","task","request"} & set(kinds)
            if "plugin_edits" in scopes and "template" in kinds:
                granted.add("template")
            if granted:
                self.plugin_grants[plugin] = frozenset(granted)
                if "request" in granted:
                    plugin._authorized = lambda p=plugin: (
                        self.permitted(p,"request") and self.grant == self.session() and p in self.plugins())
        self.grant = self.session()
        self.mode, self.allowed, self.spent = mode, allowed, 0
        self.scopes = frozenset(scopes)

    def revoke(self):
        self.epoch += 1
        self.jobs.clear()
        for plugin in self.plugin_grants:
            plugin._authorized = None
            plugin.clear_requests()
            for key in tuple(plugin.images):
                plugin.invalidate(key.removeprefix(plugin.prefix))
        self.plugin_grants.clear()
        self.allowed = frozenset()
        self.mode = "read"
        if self.edits:
            self.edits.cancel()
        self.scopes = frozenset()
        self.grant = None

    def selection_changed(self, *_):
        self.check_session()
        for plugin in self.plugins():
            plugin.clear_requests()
            for key, spec in plugin.extensions.items():
                if spec["requires"] & {"selection","blocks"}:
                    plugin.invalidate(key.removeprefix(plugin.prefix))
        self.jobs.cancel_stale()

    def check_session(self):
        if self.grant and (self.grant != self.session() or (self.mode != "read" and not self.can_write())
                           or not self.plugin_grants.keys() <= set(self.plugins())):
            self.revoke()
            return False
        self.jobs.cancel_stale()
        return True

    def catalog(self):
        self.check_session()
        catalog = dict(TOOLS)
        catalog.update({name:item for name,item in EXTRA_READ.items() if item[0] in self.scopes})
        if self.can_write():
            catalog.update(WRITE_TOOLS)
            for key in DISK_ACTIONS:
                if not {"library_read","library_write"} <= self.scopes or (
                        key in {"store_library_package","load_library_package"} and "chunk_write" not in self.scopes):
                    catalog.pop(key)
            for key,(required,_,_) in WORLD_WRITES.items():
                if not required <= self.scopes:
                    catalog.pop(key)
            if "chunk_write" not in self.scopes:
                for key in CHUNKS | LIBRARY | {"list_packages"}:
                    catalog.pop(key)
            if not {"art_read","art_write"} <= self.scopes:
                for key in ART:
                    catalog.pop(key)
        marker = self.context()
        for plugin in self.plugins():
            if self.can_write() and self.permitted(plugin,"template"):
                for key, (definition, _) in plugin.writers.items():
                    catalog[key] = ("write", definition)
            if not self.permitted(plugin,"read"):
                continue
            for key, (definition, context, _) in plugin.entries.items():
                spec = plugin.extensions.get(key, {})
                if (marker and context == marker and self.permitted(plugin,spec.get("kind","read"))
                        and spec.get("requires",set()) <= self.scopes):
                    catalog[key] = ("plugins", definition)
            if self.permitted(plugin,"task"):
                catalog.update({k:("plugins",v) for k,v in CONTROLS.items()})
            if self.permitted(plugin,"request"):
                catalog.update({k:("plugins",v) for k,v in REQUESTS.items()})
        return catalog

    def definitions(self):
        for key, (_, definition) in self.catalog().items():
            if key.startswith("plugin."):
                plugin = next(p for p in self.plugins() if key in p.entries)
                kind = "template" if key in plugin.writers else plugin.extensions.get(key,{}).get("kind","read")
                yield dict(definition, plugin_kind=kind)
            else:
                yield definition

    def request(self, name, args):
        catalog = self.catalog()
        if name not in catalog:
            raise Denied("工具不可用。")
        scope, definition = catalog[name]
        if scope == "plugins" and name.startswith("plugin."):
            if not matches(args,definition["inputSchema"]):
                raise Denied("插件参数不符合声明。")
        else:
            validate(args, definition["inputSchema"])
        if name == "get_app_info":
            return {"app": "Block Workbench", "version": APP_VERSION, "read_only": not self.can_write(), "mode": self.mode,
                    "authorized": bool(self.grant)}
        if name == "get_capabilities":
            limits = {"request_bytes": REQUEST_LIMIT, "response_bytes": RESPONSE_LIMIT, "page_size": MAX_PAGE,
                      "plugin_pending": PENDING_LIMIT, "plugin_receipts": RECEIPT_LIMIT, "plugin_result_bytes": RESULT_LIMIT,
                      "read_region_cells":4096, "read_height":16, "map_preview_pixels":350000}
            if self.can_write():
                limits.update(write_dimension="minecraft:overworld", safe_copy_only=True, y_inclusive=[-64,319],
                              grant_units=BUDGET, remaining_units=BUDGET-self.spent, transaction_units=65536,
                              steps=16, batches=128, small_box_cells=LIMIT, patch_entries=256,
                              chunk_units=4096, biome_column_units=16, history_depth=5, preview_seconds=300,
                              staged_tools=sorted(STAGED & catalog.keys()), transaction_tools=sorted(STEPS.keys() & catalog.keys()),
                              always_review=sorted((ART | CHUNKS | WORLD_WRITES.keys() | DISK_ACTIONS.keys()) & catalog.keys()),
                              library_actions=sorted(DISK_ACTIONS.keys() & catalog.keys()),
                              library_history="separate from world undo; archive instead of deletion",
                              biome_query="surface or exact Y; null means unknown",
                              inventory_edit="main slots 0-35, reduce or clear; maps into empty slots only",
                              request_id_scope="safe session, same selection and write permissions",
                              block_states="verified Bedrock states only", biome_height="all")
            return {"permissions": sorted(self.scopes), "mode": self.mode,
                    "limits":limits,
                    "plugin_api":VERSION, "plugin_features":sorted(FEATURES),
                    "plugin_permissions":{p.plugin_id:sorted(v) for p,v in self.plugin_grants.items()
                                          if p in self.plugins()}, "tools": [
                key for key, (required, _) in catalog.items() if not required or required in self.scopes]}
        if scope not in self.scopes or not self.grant:
            raise Denied("未授权。请在方块工坊的设置 → 外部控制中授权当前连接。")
        if name == "get_request_status":
            return self.edits.request_status(args["request_id"])
        if name == "commit_patch":
            return self.edits.commit_preview(args["patch_id"])
        if name in STAGED and "request_id" in args:
            prior = self.edits.request_status(args["request_id"], name, args)
            if prior:
                return prior
        if name in ("get_patch_status", "preview_patch","cancel_patch","compare_patch","list_history"):
            return self.edits.status(name, args)
        if name in CONTROLS:
            return self.jobs.control(name,args)
        if name in REQUESTS:
            for plugin in self.plugins():
                if self.permitted(plugin,"request"):
                    reply = plugin._control_request(args["ticket"],name == "cancel_plugin_request")
                    if reply is not None:
                        return reply
            raise Denied("插件请求不存在或已失效。")
        host = self.host
        if self.edits.active or host.content_busy() or host.rendering or host.more_functions_page.tasks_running():
            raise Denied("工坊正在执行其他任务，请稍后重试。")
        if scope == "write":
            if name in ("list_packages","rename_package","remove_package"):
                result = self.edits.manage(name,args)
                if name != "list_packages":
                    self.edits.bridge.changed.emit()
                return result
            return self.edits.start(name, args)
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
                    kind = plugin.extensions.get(name,{}).get("kind")
                    if kind == "request":
                        return plugin._enqueue(name,args)
                    if kind == "task":
                        return self.jobs.start(plugin,name,args)
                    result = plugin.read(name,args)
                    if kind == "image":
                        plugin._seen.setdefault(name,set()).add(args["view_id"])
                    return result
            raise Denied("插件未加载。")
        if name == "list_library_packages":
            from core.mcp_library import list_library
            return (lambda:list_library(args), lambda:True)
        if name == "list_biomes":
            from core.biome_editor import biome_options
            return page([{"biome_id":i,"label":label} for i,label in biome_options()],args)
        if self.api is None:
            panel = host.more_functions_page
            self.api = PluginHostAPI(panel.manager.data_root / "mcp", session_provider=lambda: host.session,
                                     selection_provider=panel._selection_snapshot,
                                     map_preview_provider=lambda: capture_preview(host))
        if name in EXTRA_READ and scope != "art_read":
            from core import mcp_records
            from core.mcp_operations import rectangle
            from core.plugin_block_samples import _isolated_read
            ctx = self.api.get_sample_context()
            if name=="get_level_settings":
                world = host.session_info().world_path
                return (lambda:mcp_records.level_settings(world),lambda:ctx==self.api.get_sample_context())
            coords = set()
            if scope=="entities":
                coords = {tuple(args["chunk"])}
                if not host.map_view.map_bounds or not coords <= host.map_view.selected:
                    raise Denied("仅允许查询当前地图选区内的实体。")
            if name in ("get_biome","read_biome_region"):
                coords = rectangle(args.get("pos",args.get("origin")),args.get("size",[1,1]),16)
                if not host.map_view.map_bounds or not coords <= host.map_view.selected:
                    raise Denied("仅允许查询当前地图选区内的生物群系。")
            return (lambda:_isolated_read(self.api,ctx,lambda db,dim:mcp_records.read(db,dim,ctx,name,args)),
                    lambda:ctx==self.api.get_sample_context() and coords <= host.map_view.selected)
        if scope == "art_read":
            from core.plugin_block_samples import _isolated_read
            from core.mcp_operations import read_maps
            ctx = self.api.get_sample_context()
            return (lambda: _isolated_read(self.api,ctx,lambda db,dim: read_maps(db,name,args)),
                    lambda: ctx==self.api.get_sample_context())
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
