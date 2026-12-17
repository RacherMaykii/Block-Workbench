"""Block Workbench plugin SDK. Run from the app root: python -m tools.plugin_sdk --help."""
import argparse
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from core.plugin_host.registry import PluginManager, _ID, MAX_FILES, MAX_TOTAL_BYTES
from core.plugin_host.storage import linked

def new(directory, plugin_id):
    if not _ID.fullmatch(plugin_id):
        raise ValueError("插件 ID 必须由小写字母开头，只能使用小写字母、数字和下划线。")
    if directory.exists() or linked(directory):
        raise FileExistsError(directory)
    directory.mkdir(parents=True)
    module = directory / "extension"
    module.mkdir()
    (module / "__init__.py").touch()
    (module / "entry.py").write_text(
        "from PySide6.QtWidgets import QWidget\n\n\n"
        "def create_page(api, parent=None):\n    return QWidget(parent)\n", encoding="utf8")
    path = directory / "plugin.json"
    manifest = dict(schema_version=2, host_api=2, id=plugin_id, version="1.0.0",
                    name=plugin_id.replace("_", " ").title(), entry="extension.entry:create_page")
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8")


def _archive(source, target):
    if linked(source) or not source.is_dir():
        raise ValueError("请选择插件源码目录。")
    total = 0
    with zipfile.ZipFile(target, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            relative = path.relative_to(source)
            if linked(path):
                raise ValueError(f"不允许链接：{relative}")
            if "__pycache__" in relative.parts or path.suffix == ".pyc":
                continue
            if any(part.startswith(".") for part in relative.parts):
                raise ValueError(f"源码目录包含隐藏文件：{relative}")
            if not path.is_file():
                continue
            total += path.stat().st_size
            if total > MAX_TOTAL_BYTES or len(archive.filelist) >= MAX_FILES:
                raise ValueError("插件包过大。")
            archive.write(path, relative.as_posix())


def check(source, output=None):
    if output is not None:
        if not source.is_dir() or output.suffix.lower() != ".bwplugin":
            raise ValueError("打包需要源码目录和 .bwplugin 输出路径。")
        if output.resolve().is_relative_to(source.resolve()) or linked(output) or output.exists():
            raise ValueError("输出文件必须位于源码目录之外且不能已存在。")
        output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent if output else None) as tmp:
        root = Path(tmp)
        archive = source
        if source.is_dir():
            archive = root / "check.bwplugin"
            _archive(source, archive)
        # Check syntax and resources using the host without executing the entry point.
        meta = PluginManager(root).install(archive, check_only=True)
        if output:
            with archive.open("rb") as src, output.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        return meta


def main():
    parser = argparse.ArgumentParser(description="方块工坊插件开发工具")
    commands = parser.add_subparsers(dest="cmd", required=True)
    init = commands.add_parser("new", help="创建独立的示例插件目录")
    init.add_argument("id")
    init.add_argument("directory", type=Path)
    commands.add_parser("check", help="检查源码目录或插件包").add_argument("source", type=Path)
    pack = commands.add_parser("pack", help="校验并打包")
    pack.add_argument("source", type=Path)
    pack.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.cmd == "new":
            new(args.directory, args.id)
            print(args.directory)
        else:
            meta = check(args.source, getattr(args, "output", None))
            print(f"OK: {meta['id']} {meta['version']} (API v{meta['host_api']})")
    except (OSError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
