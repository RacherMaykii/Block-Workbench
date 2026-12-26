"""Host-side read tools. Only the GUI owns the grant and the current world."""
from collections import Counter
from math import prod
from weakref import ref

from core.constants import APP_VERSION
from core.level_dat import get_int, get_string
from core.mcp_contract import (ART, CHUNKS, LIBRARY, EXTRA_READ, STAGED, STEPS, REQUEST_LIMIT, RESPONSE_LIMIT,
                               WORLD_WRITES, WRITE_SCOPES, DISK_ACTIONS, SELECTION_SCOPES, GLOBAL_WRITES,
                               MAX_PAGE, Denied, TOOLS, WRITE_TOOLS, page, validate)
from core.mcp_edits import BUDGET, LIMIT
from core.mcp_contract import SESSION_EDITS, MAP_BATCH_LIMIT
from core.plugin_api import PluginHostAPI
from core.world_changes import revision
from ui.plugin_map_preview import capture_preview
from ui.mcp_jobs import AnalysisJobs, CONTROLS
from core.mcp_schema import matches, VERSION, FEATURES
from core.mcp_requests import PENDING_LIMIT, RECEIPT_LIMIT, RESULT_LIMIT
from core.mcp_access import ACCESS, REQUESTS, resolve
from core.mcp_build import BUILD


class ReadTools:
    def __init__(self, host):
        self.host = host
        self.scopes = frozenset()
        self.grant = None
        self.epoch = 0
        self.api = None
        self.mode = "read"
        self.continuous = False
        self.allowed = frozenset()
        self.spent = 0
        self.edits = None
        self.plugin_grants = {}
        self._grant_context = None
        self._share_reason = {}
        self._signage = {}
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
        slots = getattr(panel, "mcp_slots", {})
        for pid, slot in slots.items():
            if pid not in panel._apis and panel.prefs.enabled(pid):
                yield slot
        for pid, api in getattr(panel, "_apis", {}).items():
            if pid in panel.pages and panel.prefs.enabled(pid) and hasattr(api, "mcp"):
                if hasattr(api.mcp, "declared") and slots.get(pid) is not api.mcp:
                    continue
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

    def has_selection(self):
        view = self.host.map_view
        return bool(view.map_bounds and view.selected and not getattr(self.host, "_preview_partial", False))

    def selection_permits(self, scopes, permissions):
        if self.has_selection():
            return True
        return not (scopes & SELECTION_SCOPES or any(
            getattr(plugin, "requires_selection", False) or "prepare" in kinds
            for plugin, kinds in permissions.items()))

    def can_write(self):
        if not self.grant or self.mode == "read" or self.grant != self.session():
            return False
        if self.allowed:
            return self.has_selection() and self.allowed == self.host.map_view.selected
        # A global-only grant must never acquire a region when the user selects chunks later.
        return bool(self.scopes & GLOBAL_WRITES.keys())

    def authorize(self, scopes, mode="read", *, permissions=None, continuous=False):
        if not self.session():
            raise Denied("请先用安全模式打开存档。")
        scopes = set(scopes) - {"write"}
        if mode not in ("read", "review", "auto"):
            raise Denied("无效授权模式。")
        allowed = frozenset()
        if mode == "read":
            scopes.difference_update(WRITE_SCOPES)
        active = set(self.plugins())
        if permissions is None:
            # Compatibility for in-process callers of the original grant API.
            permissions = {p:{"read","template"} for p in active if p.entries and (
                "plugins" in scopes or "plugin_edits" in scopes)}
        if not permissions.keys() <= active:
            raise Denied("插件已变更，请重新授权。")
        if not self.selection_permits(scopes, permissions):
            raise Denied("请先在区块地图上框选区域，或只授权不依赖选区的功能。")
        if mode != "read":
            if self.host.dimension != "minecraft:overworld":
                raise Denied("仅支持主世界安全副本。")
            if {"selection", "blocks"} <= scopes:
                allowed = frozenset(self.host.map_view.selected)
            elif scopes & WRITE_SCOPES & SELECTION_SCOPES:
                raise Denied("选区写入需要同时授权选区和方块数据。")
            elif not any(write in scopes and read in scopes for write,read in GLOBAL_WRITES.items()):
                raise Denied("请勾选写入功能及对应读取权限，或切换为只读。")
            scopes.add("write")
        effective = {}
        for plugin, kinds in permissions.items():
            granted = set()
            if "plugins" in scopes and "read" in kinds:
                granted = {"read","image","task","request"} & set(kinds)
                if plugin.plugin_id == "build_workspace" and "request" in granted and "prepare" in kinds:
                    granted.add("prepare")
            if "plugin_edits" in scopes and "template" in kinds:
                granted.add("template")
            if granted:
                effective[plugin] = frozenset(granted)
        continuous = bool(continuous and mode!="read")
        # Reconfirming a grant must not invalidate live requests or reset the write budget.
        # Connection changes pass through revoke(), even on paired reconnect.
        binding = (self.context(), frozenset(self.host.map_view.selected))
        if (self.grant and binding == self._grant_context and self.mode == mode
                and self.continuous == continuous and self.scopes == scopes
                and self.plugin_grants == effective):
            return
        if self.grant:
            self.revoke()
        self._grant_context = binding
        self.plugin_grants.update(effective)
        for plugin, kinds in effective.items():
            if "request" in kinds:
                plugin._authorized = lambda p=plugin: (
                    self.permitted(p,"request") and self.grant == self.session() and p in self.plugins())
        self.grant = binding[0][0]
        self.mode, self.allowed, self.spent = mode, allowed, 0
        self.continuous = continuous
        self.scopes = frozenset(scopes)

    def revoke(self, *, unexpected=False, keep_suspended=False):
        for plugin in set(self.plugins()) | self.plugin_grants.keys():
            controller = getattr(plugin, "build_controller", None)
            if controller:
                if keep_suspended and controller.suspended and not controller.sharing.bundle:
                    continue
                try:
                    controller.disconnect(unexpected and self.permitted(plugin, "request"))
                except Exception:
                    # A broken extension must never prevent revocation.
                    plugin.clear_data()
        self.epoch += 1
        self._grant_context = None
        self._share_reason.clear()
        self._signage.clear()
        self.jobs.clear()
        for plugin in self.plugin_grants:
            plugin._authorized = None
            plugin.clear_requests()
            for key in tuple(plugin.images):
                plugin.invalidate(key.removeprefix(plugin.prefix))
        self.plugin_grants.clear()
        self.allowed = frozenset()
        self.mode = "read"
        self.continuous = False
        if self.edits:
            self.edits.cancel()
        self.scopes = frozenset()
        self.grant = None

    def selection_changed(self, *_):
        self._signage.clear()
        self.check_session()
        for plugin in self.plugins():
            if plugin in self.plugin_grants and any(
                    plugin.entries[key][1] and spec["requires"] & {"selection","blocks"}
                    for key,spec in plugin.extensions.items()):
                self._share_reason[plugin] = "selection_changed"
            controller = getattr(plugin, "build_controller", None)
            if controller:
                controller.disconnect(False)
            plugin.clear_requests()
            for key, spec in plugin.extensions.items():
                if spec["requires"] & {"selection","blocks"}:
                    plugin.invalidate(key.removeprefix(plugin.prefix))
        self.jobs.cancel_stale()

    def check_session(self):
        if self.grant and (self.grant != self.session() or (self.mode != "read" and not self.can_write())
                           or not self.selection_permits(self.scopes, self.plugin_grants)
                           or not self.plugin_grants.keys() <= set(self.plugins())):
            self.revoke()
            return False
        self.jobs.cancel_stale()
        return True

    def catalog(self):
        self.check_session()
        catalog = dict(TOOLS)
        catalog.update({key: ("plugins", definition) for key, definition in BUILD.items()})
        catalog.update({key: ("plugins", definition) for key, definition in ACCESS.items()})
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
            if not self.allowed:
                for key in STEPS.keys() | {"submit_transaction"}:
                    catalog.pop(key, None)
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

    def plugin_status(self, catalog):
        """Describe published entries only for plugins authorized on this connection."""
        marker = self.context()
        pages = self.host.more_functions_page.pages
        result = {}
        for plugin, kinds in self.plugin_grants.items():
            keys = plugin.entries.keys() - plugin.writers.keys()
            bound = {k for k in keys if plugin.entries[k][1] is not None}
            current = {k for k in bound if plugin.entries[k][1] == marker}
            count = len(current & catalog.keys())
            missing = set()
            for key in current:
                spec = plugin.extensions.get(key,{})
                if spec.get("kind","read") in kinds:
                    missing.update(spec.get("requires",set()) - self.scopes)
            if plugin.plugin_id not in pages:
                state = "workspace_closed"
            elif "read" not in kinds:
                state = "no_read_access"
            elif count:
                state = "shared"
                self._share_reason.pop(plugin,None)
            elif current:
                state = "missing_permissions"
            elif bound:
                state = "revision_changed"
                self._share_reason[plugin] = state
            else:
                state = self._share_reason.get(plugin,"not_shared")
            result[plugin.plugin_id] = dict(state=state, published_tools=count, missing_scopes=sorted(missing))
        return result

    def definitions(self):
        for key, (_, definition) in self.catalog().items():
            if key.startswith("plugin."):
                plugin = next(p for p in self.plugins() if key in p.entries)
                kind = "template" if key in plugin.writers else plugin.extensions.get(key,{}).get("kind","read")
                yield dict(definition, plugin_kind=kind)
            else:
                yield definition

    def build_request(self, name, args):
        validate(args, BUILD[name]["inputSchema"])
        if not self.grant or "plugins" not in self.scopes:
            return {"status":"authorization_required"}
        plugin = next((p for p in self.plugins() if p.plugin_id == "build_workspace"), None)
        if plugin is None or plugin not in self.plugin_grants:
            return {"status":"plugin_unavailable"}
        required = {"read"}
        if name in ("prepare_build_request","resume_build_request","set_preview_mode"):
            required.add("request")
        if name == "prepare_build_request":
            required.add("prepare")
        missing = required - self.plugin_grants.get(plugin, set())
        scopes = {"selection","blocks"} - self.scopes
        if missing or scopes:
            return {"status":"missing_permissions","plugin_permissions":sorted(missing),"scopes":sorted(scopes)}
        host = self.host
        if not host.map_view.selected or not host.map_view.map_bounds or host.dimension != "minecraft:overworld":
            return {"status":"selection_required"}
        if self._grant_context != (self.context(), frozenset(host.map_view.selected)):
            return {"status":"reauthorization_required"}
        if name == "prepare_build_request" and not getattr(plugin,"build_controller",None):
            if self.edits.active or host.content_busy() or host.rendering or host.more_functions_page.tasks_running():
                return {"status":"busy"}
            if not host.more_functions_page.prepare_build_workspace():
                return {"status":"workspace_unavailable"}
            if not self.check_session() or not required <= self.plugin_grants.get(plugin, set()):
                return {"status":"reauthorization_required"}
        controller = getattr(plugin, "build_controller", None)
        if not controller:
            return {"status":"plugin_update_required" if plugin.plugin_id in host.more_functions_page.pages
                    else "workspace_closed"}
        if name in ("prepare_build_request","resume_build_request") and (
                self.edits.active or host.content_busy() or host.rendering or host.more_functions_page.tasks_running()):
            return {"status":"busy"}
        try:
            return controller.call(name, args, self.permitted(plugin,"request"))
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            raise Denied("建筑请求参数无效或场地已变化。") from None

    def request(self, name, args):
        catalog = self.catalog()
        if name not in catalog:
            raise Denied("工具不可用。")
        if name in BUILD:
            return self.build_request(name, args)
        if name in ACCESS:
            if "plugins" not in self.scopes or not self.grant:
                raise Denied("请先在方块工坊授权当前连接的插件访问。")
            target, payload = resolve(name, args, catalog, self.plugins())
            if name == "describe_plugin_tool":
                return payload
            name, args = target, payload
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
                      "read_region_cells":4096, "read_height":16, "map_preview_pixels":350000,
                      "sample_interval_ms":1000, "sample_concurrency":1, "scene_slice_cells":4096,
                      "map_art_batch":MAP_BATCH_LIMIT}
            if self.can_write():
                draft = self.edits.draft if self.edits else None
                limits.update(continuous_edits=self.continuous,edit_session_active=bool(draft),
                              session_tools=sorted(SESSION_EDITS & catalog.keys()),draft_steps=512,
                              draft_units=draft.cost if draft else 0,session_commit_review=True)
                limits.update(write_dimension="minecraft:overworld", safe_copy_only=True, y_inclusive=[-64,319],
                              grant_units=BUDGET, remaining_units=BUDGET-self.spent-limits["draft_units"], transaction_units=65536,
                              steps=16, batches=128, small_box_cells=LIMIT, patch_entries=256,
                              chunk_units=4096, biome_column_units=16, history_depth=5, preview_seconds=300,
                              staged_tools=sorted(STAGED & catalog.keys()), transaction_tools=sorted(STEPS.keys() & catalog.keys()),
                              always_review=sorted((ART | CHUNKS | WORLD_WRITES.keys() | DISK_ACTIONS.keys() | {"commit_edit_session"}) & catalog.keys()),
                              library_actions=sorted(DISK_ACTIONS.keys() & catalog.keys()),
                              library_history="separate from world undo; archive instead of deletion",
                              biome_query="surface or exact Y; null means unknown",
                              inventory_edit="main slots 0-35, reduce or clear; maps into empty slots only",
                              request_id_scope="safe session, same selection and write permissions",
                              block_states="verified Bedrock states only", biome_height="all")
            return {"permissions": sorted(self.scopes), "mode": self.mode,
                    "limits":limits,
                    "plugin_status":self.plugin_status(catalog) if self.plugin_grants else {},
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
        if (name in STAGED or name=="commit_edit_session") and "request_id" in args:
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
            if name in {"get_edit_session","preview_edit_session"}:
                return self.edits.draft_info(name,args)
            if name=="discard_edit_session":
                return self.edits.discard()
            if name in ("list_packages","rename_package","remove_package"):
                result = self.edits.manage(name,args)
                if name != "list_packages":
                    self.edits.bridge.changed.emit()
                return result
            return self.edits.start(name, args)
        draft = self.edits.draft if self.edits else None
        if draft and (not (marker:=self.context()) or draft.marker["revision"]!=marker[1]):
            raise Denied("存档已变化，草稿读视图已失效。")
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
        if scope == "signage":
            return self.prepare_signage(name, args, draft)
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
            def read_record():
                def read(db,dim):
                    return mcp_records.read(db,dim,ctx,name,args)
                return draft.read(read) if draft else _isolated_read(self.api,ctx,read)
            return (read_record,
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
            if draft and draft.picture is not None:
                from core.mcp_operations import image_png
                return dict(draft=True,view="affected_chunks_before_after",png_base64=image_png(draft.picture))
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

    def prepare_signage(self, name, args, draft):
        from core import mcp_signage
        from core.plugin_block_samples import _isolated_read

        ctx = self.api.get_sample_context()
        chunks = frozenset(self.host.map_view.selected)
        if not self.has_selection() or ctx["dimension"] != self.host.dimension:
            raise Denied("请在当前维度的区块地图上框选区域。")
        epoch = self.epoch
        # Only retain parsed fields, never DB handles or raw NBT. Draft edits replace
        # the overlay object, even for undo and redo with an unchanged world revision.
        marker = (ctx, chunks, ref(draft) if draft else None)
        cached = self._signage.get(name)
        if cached and cached[0] == marker:
            return mcp_signage.results(cached[1], args)
        result = None

        def read():
            nonlocal result
            def collect(db, dim):
                return mcp_signage.scan(db, dim, chunks, name)
            result = draft.read(collect) if draft else _isolated_read(self.api, ctx, collect)
            return mcp_signage.results(result, args)

        def current():
            if (self.epoch != epoch or not self.has_selection() or chunks != self.host.map_view.selected
                    or self.edits.draft is not draft or ctx != self.api.get_sample_context()):
                return False
            if result is not None:
                self._signage[name] = marker, result
            return True

        return read, current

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
        draft = self.edits.draft if self.edits else None

        def read():
            if draft:
                from core.plugin_block_samples import _read, block_slice, _in_bounds
                if name=="get_block":
                    if not _in_bounds(*origin):
                        raise Denied("坐标超出范围。")
                    return draft.read(lambda db,dim:_read(db,dim,[tuple(origin)])[0])
                result = block_slice(self.api,origin,size,context,reader=draft.read)
            elif name == "get_block":
                return self.api.read_block_samples([origin], context)["blocks"][0]
            else:
                result = self.api.read_block_slice(origin, size, context)
            result.pop("context", None)
            if name == "read_region":
                return result
            counts = Counter(result["indices"])
            return {"unknown": counts[-1], "counts": {key: counts[i] for i, key in enumerate(result["palette"])}}

        def current():
            return chunks <= view.selected and context == self.api.get_sample_context()

        return read, current
