# 方块工坊插件接口 v1 / v2（试验版）

宿主负责世界复制、LevelDB/NBT、区域读取及写入校验；插件负责制作需求、生成算法、草稿、预览和 Agent 交换。插件不得另写数据库驱动或直接导入宿主私有编辑器。

## 安装契约

插件 → 安装插件。无需先打开世界。只接受可信 Python 插件；这是本机可执行代码，接口不是沙箱。包为 `.bwplugin` ZIP，根目录含：

```json
{"schema_version":1,"id":"my_tools","name":"My Tools","version":"1.0.0","host_api":1,"entry":"extension.entry:create_page"}
```

包内包含 `extension/__init__.py` 和 `entry.py`。入口为 `create_page(api, parent=None)`，返回 `QWidget`。内部使用相对导入；宿主使用独立命名空间加载，禁止依赖固定的顶层包名。包不能附带原生库或安装依赖。默认数据目录为 `%LOCALAPPDATA%/BlockWorkbench`，测试可用 `BW_PLUGIN_DATA_ROOT` 指向独立目录。

代码安装于 `plugins/<id>/<version>`；接口的 `data_root` 是 `plugin_data/<id>`。同一 ID 仅允许安装更高版本，按版本分目录保存。卸载移除该 ID 的所有已安装代码版本，保留插件数据。安装先检查路径、清单、文件类型/数量/大小和 Python 语法，不执行插件；首次打开才加载入口。启动失败会显示诊断并在当前应用会话保持禁用。

## Host UI extensions (v2)

Keep v1 packages unchanged. For v2, set both `schema_version` and `host_api` to 2.
Use one root manifest, `plugin.json` or `manifest.json`.
Optional package-relative `readme`, `changelog`, and `settings.schema` resources are read before executing the plugin.
The viewer accepts bounded local PNG/JPEG images inside the package, never remote images.
Only explicit HTTPS links can open in a browser. Start with `--disable-plugins` to skip plugin launches.

Declare `requires` as a boolean map (world, map, selection). Selection requires a rectangular safe-session selection.
Action locations: `archive.sidebar`, `chunk.sidebar`, `chunk.context_menu`, `chunk.toolbar`, `chunk.more`,
`map_art.sidebar`, `map_art.context_menu`, `player.sidebar`, `world_tools.sidebar` and `status_bar`.
Example manifest fragment:

```json
{"contributes":{"actions":[{"id":"preview","title":"Preview","location":"chunk.toolbar","command":"preview"}]}}
```

Use `contributes.actions` entries with id, title, location,
optional icon, requires (list), default_visible and command. The default command opens the workspace.
Custom commands dispatch to `page.run_command(command)`. Users can hide individual entries or pin a plugin
unless `contributes.navigation.pinnable` is false. A workspace is a QWidget and may own its own side panels.

The desktop host supplies `api.settings` (get, set, save, reset, on_changed) and `api.ui` (create_button,
show_message, show_confirmation, show_notification, open_directory_dialog, show_progress). Use these on the GUI
thread. Save explicitly after changing settings. Preferences live in plugin_registry.json; per-plugin values live
under plugin_data/ID/.workbench/settings.json. Uninstall does not remove project data or preferences.

Optional page hooks: on_activate, on_show, on_hide, on_world_opened, on_world_closed, on_world_saved,
on_selection_changed(count), on_settings_changed(values), is_busy, can_close, on_deactivate, on_dispose.
Plugins must stop their own workers, disconnect external signals and report busy until safe to close.
A busy page can be scheduled for deactivation on next startup. The host does not terminate its threads.
Changing installed versions switches code only, not data formats or project files.
Users may assign one unused Ctrl or Alt shortcut per plugin; plugins cannot assign shortcuts themselves.

Setting fields may specify `previous_key` to copy a renamed value if the new key is missing.
The last saved settings are backed up before replacement. A malformed settings file is set aside on the next save.
Use `api.storage.cache` (Path) for disposable files only, and `api.log(message)` for the rotating plugin log.
Store projects outside `.workbench`. Cache cleanup is available from Diagnostics when the page is unloaded.
Do not log secrets. Plugin code runs with the user's privileges; validation is not a sandbox.

## Desktop SDK and public services

Run these commands from the application source root in the app's Python environment:

```powershell
python -m tools.plugin_sdk new my_tools ../my_tools
python -m tools.plugin_sdk check ../my_tools
python -m tools.plugin_sdk pack ../my_tools ../my_tools.bwplugin
python -m tools.plugin_sdk check ../my_tools.bwplugin
python main.py --plugin-smoke ../my_tools.bwplugin --output ../my_tools_smoke
```

Use a new output directory for each smoke run. Check/pack validate package structure,
syntax, settings and bundled library requirements without running the entry point.
Installation additionally verifies other installed plugins. Smoke runs execute trusted code.
The SDK generates an empty QWidget entry point. Keep only distributable
files in a plugin source directory. The packer refuses existing outputs and hidden files.

The old flat API is still available. Probe optional extensions via
`api.capabilities().get("services", [])` or `hasattr`. The API version is not the app version.
Grouped functions accept the same arguments as their flat equivalents:

| Namespace | Methods |
| --- | --- |
| world | info, baseline, check_baseline, validate_patch, export_copy, write_patch |
| chunks | read, preview, map_preview |
| blocks | context, samples, slice, material |
| selection | get, request, set |
| players, map_art, scoreboard | snapshot |
| biomes | at(block_x, block_z) |

Snapshots are detached copies of currently loaded editor data, not database scans.
Players and map art may return empty lists before a scan. Scoreboard and biome samples
return None when unavailable. Biomes report the displayed draft resolution, not a 3D stack.
Use the GUI thread for UI, settings, snapshots, selection, layers and event subscriptions.
Custom settings dialogs do not own page tasks, events or map overlays.

### Managed tasks and events

`api.tasks.run(title, work, on_done=fn, on_error=fn, on_cancel=fn, show_progress=True)`
returns a cancellation function. The worker receives one context, with `progress(0..100, text)`,
`cancelled` and `checkpoint()`. Pass detached inputs to the worker. Never access widgets
from that thread. Completion receives the result, error receives a string, and cancellation
receives no arguments. Callbacks run on the GUI thread. One task per plugin is allowed.
Use `api.tasks.busy` and `api.tasks.cancel()`. Cancellation is cooperative; check frequently.
The host blocks session changes, saves and exit until the worker finishes.

`unsubscribe = api.events.on(name, callback)` supports world_opened, world_closed,
world_saved, show, hide, map_reset (no arguments), selection_changed (count),
settings_changed (values), map_move and map_click (a dict with x, z, cx, cz).
Clicks observe left clicks after native selection; these callbacks cannot consume events.
Move handlers must be fast. A failing move handler is disconnected.

### Viewport overlays

```python
api.map.set_layer("route", [
    {"type": "point", "at": [-8, 8], "label": "A", "color": "#ff8800"},
    {"type": "line", "at": [-8, 8], "to": [32, 8]},
    {"type": "rect", "at": [0, 0], "to": [16, 16]}
])
api.selection.set([[-1, 0], [0, 0]], mode="add")
api.map.clear("route")
```

Layers use integer block X/Z coordinates. Limit: 16 layers per plugin, 2048 shapes per layer.
Replacing a layer is atomic. Layers survive page navigation but not map reset or disposal.
They do not change exported terrain. Selection uses chunk X/Z coordinates, at most 4096
per request, with replace (default), add or remove. Empty replace clears the selection.

### Compatibility and migrations

Optional manifest fragment:

```json
{
  "host_version": {"min": "0.1", "max_exclusive": "1.0"},
  "dependencies": {"libraries": {"PySide6": "6.6"}, "plugins": {"base_tools": "1.0.0"}},
  "data_version": 2,
  "migrations": {"1": {"rename": {"old_key": "new_key"}, "defaults": {"scale": 1}}}
}
```

Dependencies are minimum versions. Libraries are limited to PySide6, numpy and Pillow;
nothing is downloaded. Plugin dependencies check enabled status and versions recursively,
not page startup or cross-plugin imports. Install dependencies first.

`api.data.load()` returns the plugin's JSON object. `api.data.save(values)` replaces it atomically.
The store is `plugin_data/ID/.workbench/data.json`, not project files or settings.
Use one migration step per version from 1, including empty steps. Existing keys are never
overwritten by a rename. Defaults only fill missing keys. Install and version selection
preflight the migration without writing. First launch backs up the old document before
replacement. Switching to code requiring an older data version is blocked; there is no
automatic reverse migration. Use settings schema previous_key for renamed preferences.

## 世界方法

可选的只读批量取样能力见 `capabilities()["block_samples"]`。在独立安全工作副本中先用 `get_sample_context()` 取得不透明会话标识、维度及工作副本版本，再调用 `read_block_samples(positions, expected)`，其中 expected 为刚才的上下文。每批支持 1 至 4096 个整数 XYZ 位置，按请求顺序返回 `{context, blocks: [{pos, state} ...]}`。无法核实的格子用 `unknown` 代替 state，不生成空气占位。取样会复制一次 db 目录到临时目录，仅在临时数据库执行按键读取。会话、维度或版本不一致时拒绝请求。此接口不生成持久基线，不提供写入资格。

局部只读切片由 `capabilities()["block_slice"]["supported"]` 声明。调用 `read_block_slice(origin, size, expected)` 时，传入最小整数坐标 `[x,y,z]`、正整数尺寸 `[width,height,depth]`（逐轴上限 `max_size = [64,16,64]`）和 `get_sample_context()` 返回的上下文。整批共用一次临时复制和上述会话校验。返回 `{context, origin, size, palette, indices}`，palette 按带命名空间的方块名去重，不含方块状态。相对坐标的下标为 `(dy * depth + dz) * width + dx`。indices 中的 -1 表示缺失或无法核实，不能用于访问 palette。已核实的空气有有效索引，名称为 `minecraft:air`。切片优先显示主层非空气方块。主层为空气时依次检查附加层，显示首个非空气方块（如水）。遇到无效附加层索引时，仅依赖该索引的格子标为未知。切片仅供预览，不能作为写入依据。传送检查使用的批量取样仍严格拒绝非空或不可信的附加层。

可选只读底图能力见 `capabilities()["map_preview"]["supported"]`。在 GUI 线程调用 `get_map_preview()` 获取当前已渲染地图的独立快照。选区存在时取其包围矩形（包括空隙），否则取整图。返回 `dimension`、`origin: [min_x,min_z]`（方块边界）、`size: [width,height]`（像素）、`blocks_per_pixel` 和 `png_base64`。右、下对应 +X、+Z。每轴最多 4096 像素，未渲染位置透明，快照不含框选和预览叠层。接口不读取世界或提供真实高度。无图、加载中、维度不符或范围过大时拒绝。

宿主报告 `capabilities()["map_preview"].get("tiled")` 时可调用 `get_map_preview(tiled=True)`。最长边超过 1024 像素时，返回同样的维度、原点、尺寸和比例，图像改用 `tiles: [{offset: [u,v], png_base64: ...}]`。瓦片边长 512 像素，边界按实际大小裁剪，偏移是相对左上角的非负像素数，全透明块省略。最大边长 32768 像素，所有瓦片的 Base64 字符总量上限 120 MiB。小图仍返回单图。

所有输入/输出均为 JSON 可表达的普通对象；错误使用 `PluginHostAPIError.code`。调用前读取 `capabilities()`，不能因为方法存在就假定支持世界导出。

| 方法 | 约定 |
|---|---|
| `get_session_info()` | `open`、`safe_operation_mode`、`dimension`、不透明 `session_id`，不暴露源路径 |
| `get_selection()` | 当前 `dimension` 与精确 `chunks` 坐标对列表；不自动填补不连续选区 |
| `create_baseline(project_id)` | 从宿主安全会话副本冻结，返回对象；使用其中 `baseline_id`，不能把整个对象传给读取方法 |
| `read_region(baseline_id, region)` | `region={"min":[x,y,z],"max":[x,y,z]}`，左闭右开；返回逐方块完整状态 |
| `read_region_preview(baseline_id, region)` | 保持完整体素数；区分已解码格、已核验可创建的 `creatable_air` 和仅供预览的 `excluded_regions` |
| `validate_patch(baseline_id, region, changes, protection=None)` | `changes` 每项为 `pos/before/after`；保护参数为区域或带 `regions` 的对象，逐格例外见下文；返回 `valid/errors` |
| `validate_export_patch(baseline_id, region, changes, protection=None)` | 按实际变更、模板和存储结构核验导出资格，返回策略、错误和受影响子区块 |
| `export_world_copy(...)` | 仅把符合当前策略的补丁写入新的隔离世界副本并独立读回；失败不发布目标 |
| `check_baseline_status(baseline_id)` | 判断当前会话、维度与工作副本是否仍匹配冻结场地 |
| `write_patch_to_original(baseline_id, region, changes, protection=None)` | 经 GUI 确认后由安全会话备份并写回，包含冻结前的工作副本修改 |

### 逐格授权（0.30.2）

读取 `capabilities()["validate_patch"].get("override_positions")`。缺少能力时保持默认保护。启用时由 GUI 仅传入本次实际变更且已授权的坐标，例如 `protection={"regions": [], "override_positions": [[7, 1, 7]]}`。验证、资格检查、导出或写回使用相同授权。未用到授权时省略该字段。外部 Agent 的 PATCH 不能附加授权。

本体按冻结数据核验已识别的实体本格和六个邻位。禁改区、锁定区块及其保护边界、仅预览空层仍禁止修改。删除实体只允许清空或替换为受支持的普通完整方块，双箱和床需成对处理。写入会删除被替换实体的附加数据，并对其他实体记录做读回核对。接口不提供任意 NBT 编辑。

冻结上限 256 MiB，0.22.1 起读取每轴最多 256 方块、总体积最多 524288 格。严格读取仍拒绝缺失子区块；预览读取的空气占位永远不进入写入采样状态，补丁目标命中 `excluded_regions` 时返回 `TARGET_SUBCHUNK_OMITTED`。预览允许经实际索引核验全为空气的附加存储层，并在诊断中记录；非空附加层仍拒绝。严格读取及G0导出继续拒绝多存储层。状态必须保留 `name/states/version`，生成器的演示材质不等于真实存档状态。`validate_patch` 的写入候选最多 8192 项；它是结构和基线校验，不代表已完成游戏兼容验证。

会话切换后重新读取会话标识，失效旧基线/需求绑定。隐藏页面应停止轮询，恢复时重新检查会话。插件不能从 CLI 伪造 GUI 确认。

## Optional MCP tools

See the [plugin MCP authoring guide](PLUGIN_MCP_SPEC.md) for SDK examples, typed queries, image snapshots, per-plugin grants and cancellable analysis jobs.

To run from source, install `python -m pip install -r requirements-mcp.txt` in the GUI environment. For a Windows distribution, build the GUI first, then run `python -m PyInstaller --distpath dist/BlockWorkbench/tools BlockWorkbenchMCP.spec` from the application source directory. Place the resulting `tools/BlockWorkbenchMCP.exe` next to the GUI under its installation directory. The MCP client launches the stdio process with the endpoint from Settings. Only the GUI accesses the current safe copy.

A loaded workspace can publish read-only JSON snapshots on the GUI thread:

```python
if hasattr(api, "mcp"):
    api.mcp.register("stations", "List station names")  # Once per workspace
    api.mcp.publish("stations", [{"name": "Central"}])  # Refresh for the current safe world
```

With plugin access granted, clients can discover `plugin.<plugin_id>.stations` via `list_plugin_tools` and use `offset` and `limit` (default 64, maximum 128). Each plugin may register 16 tools, each snapshot up to 10,000 rows and 512 KiB of JSON. Publish only data intended for external use, never credentials or local paths. Republish after a world, dimension or revision change. Call `api.mcp.unregister("stations")` to withdraw a tool.

### Temporary edits over MCP

The GUI grants read-only, reviewed or automatic access per connection. After granting write access, refresh the tool list. Clients cannot grant permissions, expand the selection, approve changes, bypass protected blocks or save the original world.

- `set_block(pos, block)`, `fill_region(origin, size, block)`, `replace_blocks(origin, size, source, block)` and `submit_patch(changes)` use absolute XYZ coordinates and unambiguous Minecraft identifiers. A batch contains up to 256 distinct `{pos, block}` entries. A box spans at most 64 per axis and 4096 cells in total. Only the selected Overworld chunks in a safe session are writable (Y -64 through 319). The 256 MiB plugin baseline limit applies to the isolated verification neighbourhood, not the entire MCP world. Allow disk space for staging and up to five prior databases.
- `set_block_state(pos, state)` and `submit_states(changes)` accept complete verified Bedrock states: `{name, states, version}`. Use `get_block` to inspect a known variant. Unsupported variants are rejected.
- `edit_area(origin, size, block)` and `replace_area(origin, size, source, block)` process up to 65536 cells in batches. `submit_transaction(steps)` runs 1-16 ordered `{operation, args}` block, biome or chunk edits on one staged copy. Only a successful transaction can be installed. Limits: 128 batches, 65536 equivalent cells per transaction, 262144 per grant.
- `set_biome(chunk, biome_id)` replaces one chunk. `paint_biome(origin, size, biome_id)` takes absolute block XZ and covers all heights (16 units per column). Align the origin and size to 4 for 3D data.
- With chunk permission, `copy_chunks(chunk, size, title)` returns a task; poll for status `copied` and its `package_id`. Use `list_packages`, `rename_package`, `remove_package`, `paste_chunks` or `delete_chunks` (chunk XZ coordinates). The eight-package clipboard expires with the grant. Separate library grants and GUI approval allow persistence across worlds. See the [MCP agent guide](MCP_AGENT_GUIDE.md). Paste and delete require human review; entity and pending tick data are unsupported.
- `list_map_art` and `get_map_art(map_id)` require world-wide art read access. With separate write permission, submit `import_map_art(rgba_base64)` or `replace_map_art(map_id, rgba_base64)` as a standalone reviewed task. IDs are decimal strings. Supply exactly 128x128 raw RGBA pixels, not a PNG. A map or chunk costs 4096 units.
- Poll `get_patch_status(patch_id)` for progress: preparing, pending_review, applying, applied, copied, cancelled, rejected or failed. `cancel_patch` works only before applying. Use `preview_patch(patch_id, offset, limit)` and `compare_patch(patch_id)` for the latest details and PNG. Approval is GUI-only. `list_history` reports the last 32 tasks and the available undo/redo IDs. Use the first ID of the appropriate stack with `undo_patch` or `redo_patch`; each inverse gets a fresh ID. External changes invalidate restoration. Do not automatically retry an uncertain write.
- Plugin writes require an extra GUI permission. Register a static relative template; the client supplies only the absolute `origin`. The host validates and applies the translated batch through the same workflow. Unregister using the same method as a snapshot.

```python
if hasattr(getattr(api, "mcp", None), "register_patch"):
    api.mcp.register_patch("marker", "Place a cobblestone marker", [
        {"pos": [0, 0, 0], "block": "minecraft:cobblestone"},
    ])
```

## World edits

Use the host's validation and backup workflow for every change. A successful preview is not permission to write to the original world. Check the host's capabilities at runtime; the available operations depend on the world format and host version.
