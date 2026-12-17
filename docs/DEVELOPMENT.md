# 开发与验证

Run commands from the root of the application repository. The reference environment is Windows x64, PowerShell and Python 3.12.

## 验证范围

按实际影响选取下表中的检查。多项适用时合并执行，已覆盖的测试无需重复跑。相关代码、依赖和测试环境未变时，可沿用本次任务中已通过的结果。

| 改动 | 验证方式 |
|---|---|
| 仅文档或开发约定 | 核对改动内容、链接及涉及的命令 |
| 界面文案、配色、布局 | 检查改动文件的语法，按需查看受影响页面或截图 |
| 普通修复、局部重构 | 复现问题并运行相关模块测试，涉及调用方时覆盖受影响的调用路径 |
| 新功能或接口变化 | 覆盖新行为与关键失败路径，运行关联模块或接口测试 |
| 存档读写、持久化格式、备份、回滚、会话同步或写入保护 | 完整回归，并用合成世界或隔离副本验证改动路径，保留原有安全校验 |
| 正式版本交付 | 完整回归，打包交付目标并验证启动或插件加载，涉及存档时同时做隔离验证 |

影响范围不明或局部测试暴露其他模块的问题时，扩大验证范围。日常使用源码运行。需要交付安装包或验证打包兼容性时才构建相应产物。

## 选择解释器

本地共享虚拟环境位于项目上一级。独立检出时也可按 [README](../README.md) 安装依赖后使用仓库内的虚拟环境。

```powershell
$python = '..\.venv-blockworkbench\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { $python = '.\.venv-blockworkbench\Scripts\python.exe' }
```

## Host checks

Use an isolated workspace and synthetic worlds. For tests that compare texture mappings, install the pinned full Bedrock Samples pack from Settings first. The native backend tests require the platform DLLs described below. No external plugin is required.

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
& $python -B -X utf8 tools/check_file_sizes.py
& $python -B -X utf8 -m unittest discover -s tests
```

Use a new terminal for normal GUI sessions. Check the exit code and final test summary.

## Windows portable build

Use a clean checkout. The native DLLs are build inputs, not Git files. Follow
[the backend notes](../native_backends/leveldb_native_backend/BUILDING_LEVELDB_WIN64.md).
Do not substitute stock LevelDB.

```powershell
python -m venv .venv-blockworkbench
$python = '.\.venv-blockworkbench\Scripts\python.exe'
& $python -m pip install -r requirements.txt PyInstaller==6.21.0
& $python -m PyInstaller BlockWorkbench.spec
& $python -m tools.plugin_sdk new demo ../demo
& $python -m tools.plugin_sdk pack ../demo ../demo.bwplugin
& .\dist\BlockWorkbench\BlockWorkbench.exe --plugin-smoke ../demo.bwplugin --output artifacts/smoke
```

Use a fresh output directory for every smoke run. Check report.json and the screenshot.
Archive the whole dist/BlockWorkbench directory. Keep optional packages separate.
Check third-party notices and distribution rights before uploading any assets.

## 维护记录

文件大小按[检查脚本](../tools/check_file_sizes.py)计算。历史例外各有拆分计划，优先随对应功能改动补足行为测试。诊断入口为 `core/diagnostics.py`，字段脱敏集中在 `core/diagnostic_privacy.py`，计数器定义集中在 `core/diagnostic_counters.py`。
