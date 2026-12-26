# Block Workbench / 方块工坊

<p align="center">
  <img src="./docs/images/readme/app_icon.png" width="360" alt="Block Workbench icon">
</p>

**方块工坊**  
**Block Workbench**  
Craft Your Bedrock World - 重塑你的基岩世界

Block Workbench（方块工坊）是一个面向 Minecraft Bedrock Edition 的存档编辑与世界工具箱。它目前处于 0.2.0 开发预览阶段，重点提供区块操作、地图画、生物群系编辑、玩家数据、level.dat、计分板、常加载区域和诊断工具。

## 近期更新

- **本机 MCP（可选）**：在「设置 → 外部控制」连接 Codex 等客户端，支持配对、预授权和断线重连。可读取选区内告示牌、展示框及其地图 ID，批量获取地图画。编辑安全副本时可连续暂存、对比修改、逐步撤销与重做，恢复草稿后经人工审核合并写入。另支持实体命名和本地区块库管理。详见 [MCP Agent Guide](docs/MCP_AGENT_GUIDE.md)。
- **新建世界**：支持无限世界和自定义超平坦，可设置种子、出生点和游戏规则。超平坦支持编辑地层、选择生物群系和保存个人预设。
- **最近打开**：按名称或路径搜索存档，双击即可打开。存档移动后可以重新关联，移除历史记录不会删除存档。
- **地图工作区**：支持坐标定位、侧栏折叠和专注模式。新世界尚未生成区块时，可直接在空白网格上定位并粘贴区块包。
- **存档保护**：切换世界前提示未保存的修改，打开失败时保留原会话。新建和另存为都会在所选目录下创建独立子文件夹，重名时自动编号。

详见 [使用帮助](docs/HELP.md)、[更新日志](CHANGELOG.md) 和 [第三方声明](THIRD_PARTY_NOTICES.md)。

> 重要提示：编辑存档有风险。请先使用测试世界验证功能，处理重要存档前务必自行备份，并在 Minecraft 完全关闭后再打开世界。

> 目前内置后端尚未完全验证，如有能力请使用外置后端！

## Plugin host in 0.2.0

This repository contains the **Block Workbench host only**. No plugins are preinstalled. An empty plugin list on first launch is expected.

- Open **Plugins** to install a trusted `.bwplugin` file. Review its description, changelog, settings and diagnostics. Enable or disable each plugin independently, pin a workspace to the navigation bar or switch between compatible installed versions.
- Plugins can add toolbar and context-menu actions, display map overlays, respond to pointer and selection events, and run background jobs with progress, cancellation and error reporting.
- The host checks declared version and dependency requirements and supports versioned plugin data. See the [host API and SDK](docs/PLUGIN_HOST_API.md) for development and packaging.

Plugins run Python code in the application process. Compatibility checks are not a sandbox. Start with `--disable-plugins` to troubleshoot a plugin that prevents normal use.

## Optional textures

Use **Settings > Resource Packs** to download the [Bedrock Samples full archive](https://github.com/Mojang/bedrock-samples/releases/tag/v1.26.40.20-preview) with SHA-256 verification or import a complete local ZIP, `.mcpack` or extracted folder. Restart after installation. Without textures, the editor uses fallback colors and some icons or material previews may be unavailable.

## Screenshots / 截图

![Main Window](docs/images/readme/main-window.png)
![Chunk Map](docs/images/readme/chunk-map.png)
![Biome Editor](docs/images/readme/biome-editor.png)
![Map Art Tool](docs/images/readme/map-art.png)
![World Tools](docs/images/readme/world-tools.png)

## Features / 功能

### Safe Save Workflow / 安全存档流程

- 默认使用安全操作模式：先复制世界到程序临时工作区，再编辑临时副本。
- 用户确认后才保存回原存档。
- 支持“另存为”到新目录。
- 支持直接操作模式，但仅建议在你已经手动备份并关闭游戏时使用。
- 保存前会检查临时数据库大小，遇到异常膨胀会提示用户确认。

### Chunk Map / 区块地图

- 直接扫描 Bedrock LevelDB 记录。
- 建立 session snapshot，用于当前会话快速读取 chunk records。
- 使用 terrain tile cache 加速重复加载。
- 支持区块地图缩放、拖动、选择和导出图片。

### Chunk Operations / 区块操作

- 支持连续和不连续区块选择。
- 支持复制到区块库、从区块库粘贴、删除选区。
- 区块包使用 raw v2 格式：`metadata.json` + `records/*.bin`。
- 方块实体坐标会尽量迁移；无法确认的附属记录会跳过并写入日志。
- 实体/actor 复制仍为实验功能，默认不可选。

### Biome Editor / 生物群系编辑

- 独立的生物群系编辑画布，不与区块剪辑画布共用鼠标逻辑。
- 支持全精度 step=1 编辑。
- 支持地形背景参考层、生物群系叠加层、透明度、视图过滤。
- 支持点按、方形框选、圆形笔刷、油漆桶、吸管、撤销和重做。
- 修改先写入草稿，点击“应用更改”并确认后才写入当前工作存档。

### Map Art / 地图画

- 扫描、查看、导出、替换和创建地图画。
- 支持将地图画物品插入玩家背包。
- 支持严格校验站序图生成器的地图画包，在指定坐标生成若干互不相连的单箱。
- 地图记录、箱子方块、箱子实体和已命名地图物品使用同一 LevelDB 批次提交；地图默认锁定。
- 写入前检查目标子区块、空气方块、箱子模板、方块实体冲突和 128×128 RGBA 像素哈希。
- 支持右键删除和批量操作。

### Player Tools / 玩家工具

- 扫描 local player 和其他玩家记录。
- 查看玩家详情和背包。
- 支持删除物品、添加地图画物品、保存玩家数据。
- 对无法解析的玩家记录会进入只读或不可编辑状态，并输出诊断日志。

### World Tools / 世界工具

- 存档体检和数据浏览器。
- 常加载区域管理。
- 计分板主体和规则管理。
- 村庄数据查看。
- 传送门缓存扫描与清理。

### Logs and Diagnostics / 日志与诊断

- 核心操作使用 `operation_id` 记录结构化日志。
- 日志默认保存到 `app_workspace/logs/`。
- 诊断包默认不包含完整世界数据库、完整玩家 NBT、地图画颜色数组或完整隐私路径。
- 报错反馈时建议附带应用版本、operation id、`latest.log` 和诊断包。

## Architecture / 架构

主要目录：

- `main.py`：程序入口。
- `core/`：Bedrock 数据读取、NBT、渲染、缓存、会话、地图画、玩家和世界工具逻辑。
- `ui/`：PySide6 界面、页面面板、对话框和 worker。
- `resources/`：图标、样式和运行时资源。
- `docs/`：帮助文档和 README 截图资源。
- `native_backends/leveldb_native_backend/`：低耦合的内置 LevelDB 后端项目。

关键模块：

- `core/leveldb_backend.py`：LevelDB 后端抽象。
- `core/bedrock_db.py`：Bedrock LevelDB key 扫描、snapshot 和 raw records 写回。
- `core/bedrock_nbt.py`：Bedrock 小端 NBT 读写。
- `core/raw_bedrock_renderer.py`：区块地图渲染与 tile cache。
- `core/biome_editor.py`：生物群系读取、编辑草稿和写入。
- `core/chunk_package.py`：区块包复制、粘贴和删除。
- `core/map_art.py`：地图画读取、导出、替换和创建。
- `core/player_data.py`：玩家读取、背包编辑和地图画物品插入。
- `core/world_tools.py`、`core/scoreboard_tools.py`、`core/portal_tools.py`：世界工具。
- `core/diagnostics.py`：结构化日志和诊断包。

## Development / 开发维护

See [development and packaging](docs/DEVELOPMENT.md) and the [plugin API](docs/PLUGIN_HOST_API.md).

## Installation / 安装运行

For a portable Windows build, extract the entire ZIP to a new writable directory and launch `BlockWorkbench.exe`. Keep `_internal` beside it. Do not extract over an existing workspace. For a source checkout, use Python 3.12 x64 and provide the [native backend files](native_backends/leveldb_native_backend/BUILDING_LEVELDB_WIN64.md) before opening worlds:

```powershell
git clone https://github.com/RacherMaykii/Block-Workbench.git
cd Block-Workbench
python -m venv .venv-blockworkbench
.\.venv-blockworkbench\Scripts\activate
pip install -r requirements.txt
python .\main.py
```

依赖：

- PySide6
- NumPy
- Pillow
- Markdown

### LevelDB backend / LevelDB 后端

LevelDB 支持是平台相关的。`requirements.txt` 不再固定某个 Windows 上可能无法构建的 Python LevelDB 包。程序通过 `core/leveldb_backend.py` 使用统一后端接口。

默认内置后端来自 `native_backends/leveldb_native_backend/`。如果发布包包含 DLL，需要同时包含对应许可证文件。高级用户也可以在设置页中配置外部后端进行调试。

## Runtime Data / 运行数据

运行时数据位于：

- `app_workspace/`
- `chunk_library/`
- `%LOCALAPPDATA%/BlockWorkbench/` (plugin code, preferences, plugin data and installed textures in `resource_packs/`)

这些目录不应提交到仓库。删除 `app_workspace` 会清空临时会话、个人地形预设、设置、缓存、日志和诊断输出。请先保存待处理的修改，并备份需要保留的预设（`app_workspace/world_presets/`）。区块库 `chunk_library` 不受影响。

## Testing / 测试建议

发布前建议至少检查：

- 打开小型测试世界。
- 打开大型世界并确认区块地图缓存命中。
- 区块复制、粘贴、删除。
- 生物群系单点修改、跨 chunk 修改、撤销、重做、应用写入。
- 地图画扫描、导出、替换、创建并插入玩家背包。
- 玩家背包读取和保存。
- level.dat 常用字段修改并读回验证。
- 计分板和常加载区域读取、添加、删除、保存。
- 存档体检和诊断包导出。
- 保存回原存档和另存为。

## Roadmap / 路线图

- 更完整的 actor/entity 清理和迁移策略。
- 更强的区块包损坏恢复。
- 更多 3D 生物群系格式兼容。
- 更快的区块地图和生物群系预览。
- 更完整的发行版打包流程。
- 多语言界面。

## Disclaimer / 免责声明

本项目不是 Mojang、Microsoft 或 Minecraft 官方项目。Minecraft 及相关商标归其所有者所有。编辑存档存在风险，使用前请备份世界，并尽量在关闭 Minecraft 后操作。

## License / 许可证

License: Not selected yet.

第三方资源和二进制文件请参考对应目录下的许可证说明。
