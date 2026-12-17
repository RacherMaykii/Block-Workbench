"""Host-owned files only. Project folders never take part in cleanup."""
import os
from pathlib import Path
import shutil
import threading
import time
import uuid


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def checked(root, *parts):
    root = Path(root).resolve()
    path = root
    for part in parts:
        if not part or part in (".", "..") or any(ch in part for ch in "/\\:"):
            raise ValueError("无效的插件目录名称。")
        path = path / part
        if linked(path) or path.resolve().parent != path.parent or not path.is_relative_to(root):
            raise ValueError("插件目录包含链接或无效路径。")
    return path


class PluginStorage:
    def __init__(self, root, pid):
        self.root = root
        self.pid = pid
        self.lock = threading.RLock()

    def path(self, *parts):
        return checked(self.root, "plugin_data", self.pid, ".workbench", *parts)

    @property
    def cache(self):
        path = self.path("cache")
        path.mkdir(parents=True, exist_ok=True)
        return path

    def log(self, message):
        with self.lock:
            try:
                path = self.path("plugin.log")
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists() and path.stat().st_size > 512 * 1024:
                    path.replace(self.path("previous.log"))
                with path.open("a", encoding="utf8") as stream:
                    stream.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + str(message)[:2048] + "\n")
            except (OSError, ValueError):
                pass

    def cache_size(self):
        path = self.path("cache")
        if not path.exists():
            return 0
        def fail(exc):
            raise exc
        total = 0
        for directory, names, files in os.walk(path, onerror=fail, followlinks=False):
            for name in names + files:
                if linked(Path(directory) / name):
                    raise ValueError("插件缓存包含链接，已拒绝操作。")
            total += sum((Path(directory) / name).stat().st_size for name in files)
        return total

    def clear_cache(self):
        self.cache_size()
        path = self.path("cache")
        if path.is_dir():
            staged = self.path("purge-" + uuid.uuid4().hex)
            path.rename(staged)
            shutil.rmtree(staged)
