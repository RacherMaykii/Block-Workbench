"""Guard the boundary between a single world and a collection of saves."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
from itertools import count
from pathlib import Path


def validate_name(name: str) -> None:
    if (not name or len(name) > 64 or name != name.strip() or name.endswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.fullmatch(r"con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]|conin\$|conout\$",
                            name.split(".")[0].rstrip(), re.I)
            or name.casefold() == "minecraftworlds"):
        raise ValueError("名称须为 1 至 64 个字符，不能使用路径、保留名、首尾空格或结尾句点。")


def require_world_directory(path: Path) -> None:
    if (path.name.casefold() == "minecraftworlds" or path == path.parent
            or path.resolve() != path.absolute()
            or not (path / "level.dat").is_file() or not (path / "db").is_dir()):
        raise ValueError("目标不是独立存档，已阻止覆盖。请选择另存为。")
    if any((child / "level.dat").is_file() for child in path.iterdir() if child.is_dir()):
        raise ValueError("目录中还有其他存档，已阻止覆盖。请选择另存为。")


def world_targets(original: Path, parent: Path):
    name = original.name
    if not name or name in (".", "..") or name.casefold() == "minecraftworlds":
        name = "World"
    for index in count(1):
        target = parent / (name if index == 1 else f"{name}_{index}")
        if not os.path.lexists(target):
            yield target


def copy_new_world(source: Path, original: Path, parent: Path, session: Path, ignore) -> Path:
    """The selected directory is only a parent. Never replace any existing entry."""
    source = source.resolve(strict=True)
    require_world_directory(source)
    parent = parent.resolve(strict=True)
    if not parent.is_dir():
        raise NotADirectoryError(parent)
    if parent.is_relative_to(session.resolve()) or parent.is_relative_to(source):
        raise ValueError("不能在临时工作区或当前工作存档内另存。请选择其他父目录。")
    if (parent / "level.dat").exists() or any(
        (ancestor / "level.dat").is_file() and (ancestor / "db").is_dir()
        for ancestor in parent.parents
    ):
        raise ValueError("不能将新存档放入已有存档内。请选择存档的上级文件夹。")

    with tempfile.TemporaryDirectory(dir=parent, prefix=".bw-export-") as staging:
        staged = Path(staging) / "world"
        shutil.copytree(source, staged, ignore=ignore)
        require_world_directory(staged)
        return publish_new_world(staged, original, parent)


def publish_new_world(staged: Path, original: Path, parent: Path) -> Path:
    for target in world_targets(original, parent):
        try:
            if os.name == "nt":
                # Windows rename rejects even an empty existing destination.
                staged.rename(target)
            else:
                # POSIX rename may replace an empty directory. Reserve it first.
                target.mkdir()
        except FileExistsError:
            continue
        if os.name != "nt":
            for item in staged.iterdir():
                item.rename(target / item.name)
        return target
