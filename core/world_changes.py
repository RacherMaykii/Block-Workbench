"""Track in-process world edits without opening the database during GUI polling."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from threading import RLock, get_ident
from uuid import uuid4

_guard = RLock()
_open = Counter()
_versions = {}
_exclusive = {}


def revision(world):
    with _guard:
        return _versions.get(Path(world).resolve(), "")


def changed(world):
    with _guard:
        _versions[Path(world).resolve()] = uuid4().hex


@contextmanager
def exclusive_world(world):
    """Do not replace a working directory while a host DB handle is still live."""
    world = Path(world).resolve()
    with _guard:
        if _open[world] or _exclusive.get(world, get_ident()) != get_ident():
            raise RuntimeError("工作副本仍被其他工具使用，请等待操作完成后重试。")
        outer = world not in _exclusive
        _exclusive[world] = get_ident()
    try:
        yield
    finally:
        if outer:
            with _guard:
                del _exclusive[world]


def tracked_open(opener, path, create):
    world = Path(path).resolve().parent
    with _guard:
        if world in _exclusive:
            raise RuntimeError("正在保存该世界，请稍后再试。")
        _open[world] += 1
    try:
        db = opener(path, create)
    except BaseException:
        _release(world)
        raise
    return _TrackedDB(db, world)


def _release(world):
    with _guard:
        _open[world] -= 1
        if not _open[world]:
            del _open[world]


class _TrackedDB:
    def __init__(self, db, world):
        self._db = db
        self._world = world
        self._closed = False

    def __getattr__(self, name):
        return getattr(self._db, name)

    def put(self, key, value):
        self._db.put(key, value)
        changed(self._world)

    def put_batch(self, batch):
        self._db.put_batch(batch)
        if batch:
            changed(self._world)

    def delete(self, key):
        self._db.delete(key)
        changed(self._world)

    def close(self):
        if self._closed:
            return
        self._db.close()
        self._closed = True
        _release(self._world)
