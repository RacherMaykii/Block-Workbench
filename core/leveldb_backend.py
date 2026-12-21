from __future__ import annotations

import contextlib
import importlib
import sys
from pathlib import Path
from typing import Iterator, Mapping, Protocol

from core.world_changes import tracked_open


BatchValue = bytes | None


class LevelDBBackend(Protocol):
    name: str

    def iterate(self) -> Iterator[tuple[bytes, bytes]]:
        ...

    def get(self, key: bytes) -> bytes:
        ...

    def put(self, key: bytes, value: bytes) -> None:
        ...

    def delete(self, key: bytes) -> None:
        ...

    def put_batch(self, batch: Mapping[bytes, BatchValue]) -> None:
        ...

    def compact(self) -> bool:
        ...

    def close(self) -> None:
        ...


class LevelDBModuleBackend:
    name = "leveldb"

    def __init__(self, db) -> None:
        self._db = db
        self._iterate = db.iterate
        self._get = db.get
        self._put = db.put
        self._put_batch = db.putBatch
        self._close = getattr(db, "close", None)
        self._compact = getattr(db, "compact", None) or getattr(db, "compactRange", None)
        delete = getattr(db, "delete", None)
        self._delete = delete if callable(delete) else self._delete_with_batch

    def iterate(self) -> Iterator[tuple[bytes, bytes]]:
        return self._iterate()

    def get(self, key: bytes) -> bytes:
        return self._get(key)

    def put(self, key: bytes, value: bytes) -> None:
        self._put(key, value)

    def delete(self, key: bytes) -> None:
        self._delete(key)

    def put_batch(self, batch: Mapping[bytes, BatchValue]) -> None:
        self._put_batch(batch if isinstance(batch, dict) else dict(batch))

    def compact(self) -> bool:
        if not callable(self._compact):
            return False
        try:
            self._compact()
        except TypeError:
            self._compact(None, None)
        return True

    def close(self) -> None:
        if callable(self._close):
            self._close()

    def _delete_with_batch(self, key: bytes) -> None:
        self._put_batch({key: None})


class PlyvelBackend:
    name = "plyvel"

    def __init__(self, db) -> None:
        self._db = db
        self._get = db.get
        self._put = db.put
        self._delete = db.delete
        self._close = db.close

    def iterate(self) -> Iterator[tuple[bytes, bytes]]:
        return self._db.iterator()

    def get(self, key: bytes) -> bytes:
        value = self._get(key)
        if value is None:
            raise KeyError(key)
        return value

    def put(self, key: bytes, value: bytes) -> None:
        self._put(key, value)

    def delete(self, key: bytes) -> None:
        self._delete(key)

    def put_batch(self, batch: Mapping[bytes, BatchValue]) -> None:
        with self._db.write_batch() as writer:
            for key, value in batch.items():
                if value is None:
                    writer.delete(key)
                else:
                    writer.put(key, value)

    def compact(self) -> bool:
        self._db.compact_range()
        return True

    def close(self) -> None:
        self._close()


class BWNativeBackend:
    name = "bw_leveldb_native"

    def iterate_prefix(self, prefix: bytes) -> Iterator[tuple[bytes, bytes]]:
        return self._iterate(prefix=prefix)

    def level_zero_files(self) -> int | None:
        read_property = getattr(self._db, "property_value", None)
        raw = read_property(b"leveldb.num-files-at-level0") if read_property else None
        return int(raw) if raw is not None else None

    def __init__(self, db) -> None:
        self._db = db
        self._iterate = db.iterate
        self._get = db.get
        self._put = db.put
        self._delete = db.delete
        self._put_batch = db.put_batch
        self._close = db.close

    def iterate(self) -> Iterator[tuple[bytes, bytes]]:
        return self._iterate()

    def get(self, key: bytes) -> bytes:
        return self._get(key)

    def put(self, key: bytes, value: bytes) -> None:
        self._put(key, value)

    def delete(self, key: bytes) -> None:
        self._delete(key)

    def put_batch(self, batch: Mapping[bytes, BatchValue]) -> None:
        self._put_batch(batch)

    def compact(self) -> bool:
        compact = getattr(self._db, "compact", None)
        if not callable(compact):
            return False
        return bool(compact())

    def close(self) -> None:
        self._close()


def open_leveldb(path: Path | str, *, create_if_missing: bool = False) -> LevelDBBackend:
    db_path = str(path)
    config = _load_backend_config()
    errors: list[BaseException] = []
    for opener in _ordered_openers(config):
        try:
            return tracked_open(opener, db_path, create_if_missing)
        except ImportError as exc:
            errors.append(exc)
    message = "No supported LevelDB backend is installed. Use the built-in backend, or configure a tested external leveldb/plyvel backend in Settings > Advanced."
    raise RuntimeError(message) from (errors[0] if errors else None)


def compact_leveldb(path: Path | str) -> bool:
    # Automatic LevelDB compaction is intentionally disabled in the editor.
    # Real Bedrock worlds can experience severe write amplification when
    # compacted through the generic C API, so callers must not rely on this
    # helper to shrink a save directory.
    return False


def backend_info() -> dict[str, str]:
    return detect_backend()


def backend_name() -> str:
    return backend_info()["backend_name"]


def detect_backend(config: dict[str, str] | None = None) -> dict[str, str]:
    cfg = config or _load_backend_config()
    errors: list[str] = []
    for name, detector in _ordered_detectors(cfg):
        try:
            version = detector()
            return {
                "backend_mode": _display_backend_mode(cfg["mode"]),
                "backend_name": name,
                "backend_version": version,
                "backend_available": "true",
                "backend_capabilities": "open,iterate,get,put,delete,put_batch",
                "backend_config_source": "settings",
                "backend_error": "",
            }
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return {
        "backend_mode": _display_backend_mode(cfg["mode"]),
        "backend_name": "not_available",
        "backend_version": "",
        "backend_available": "false",
        "backend_capabilities": "",
        "backend_config_source": "settings",
        "backend_error": " | ".join(errors),
    }


def _load_backend_config() -> dict[str, str]:
    try:
        from .settings import load_settings

        settings = load_settings()
        return {
            "mode": settings.leveldb_backend_mode,
            "external_type": settings.external_leveldb_backend_type,
            "external_path": settings.external_leveldb_backend_path,
            "external_python_path": settings.external_leveldb_python_path,
        }
    except Exception:
        return {"mode": "builtin", "external_type": "auto", "external_path": "", "external_python_path": ""}


def _display_backend_mode(mode: str) -> str:
    return "internal" if mode == "builtin" else mode


def _ordered_openers(config: dict[str, str]):
    mode = config.get("mode", "builtin")
    if mode == "external":
        yield from _external_openers(config)
        return
    yield _open_bw_native


def _ordered_detectors(config: dict[str, str]):
    mode = config.get("mode", "builtin")
    if mode == "external":
        yield from _external_detectors(config)
        return
    yield "bw_leveldb_native", _detect_bw_native


def _external_openers(config: dict[str, str]):
    backend_type = config.get("external_type", "auto")
    with _external_module_path(config):
        _drop_external_module_cache(backend_type)
        if backend_type in {"auto", "leveldb"}:
            yield _open_leveldb_module
        if backend_type in {"auto", "plyvel"}:
            yield _open_plyvel


def _external_detectors(config: dict[str, str]):
    backend_type = config.get("external_type", "auto")
    with _external_module_path(config):
        _drop_external_module_cache(backend_type)
        if backend_type in {"auto", "leveldb"}:
            yield "external_leveldb", _detect_leveldb_module
        if backend_type in {"auto", "plyvel"}:
            yield "external_plyvel", _detect_plyvel


def _drop_external_module_cache(backend_type: str) -> None:
    modules: list[str] = []
    if backend_type in {"auto", "leveldb"}:
        modules.append("leveldb")
    if backend_type in {"auto", "plyvel"}:
        modules.append("plyvel")
    for module_name in modules:
        sys.modules.pop(module_name, None)


@contextlib.contextmanager
def _external_module_path(config: dict[str, str]):
    candidates = _external_sys_paths(config)
    inserted: list[str] = []
    try:
        for candidate in candidates:
            if candidate and candidate not in sys.path:
                sys.path.insert(0, candidate)
                inserted.append(candidate)
        yield
    finally:
        for candidate in inserted:
            with contextlib.suppress(ValueError):
                sys.path.remove(candidate)


def _external_sys_paths(config: dict[str, str]) -> list[str]:
    raw_path = str(config.get("external_path", "") or "").strip()
    if not raw_path:
        return []
    root = Path(raw_path)
    paths = [root]
    paths.extend(root.glob("Lib/site-packages"))
    paths.extend(root.glob("lib/python*/site-packages"))
    return [str(path) for path in paths if path.exists()]


def _builtin_native_root() -> Path:
    app_dir = Path(__file__).resolve().parents[1]
    candidates = [
        app_dir / "native_backends" / "leveldb_native_backend",
        Path(getattr(sys, "_MEIPASS", app_dir)) / "native_backends" / "leveldb_native_backend",
        Path(sys.executable).resolve().parent / "_internal" / "native_backends" / "leveldb_native_backend",
        Path(sys.executable).resolve().parent / "native_backends" / "leveldb_native_backend",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def _open_bw_native(db_path: str, create_if_missing: bool) -> LevelDBBackend:
    native_root = _builtin_native_root()
    if native_root.exists() and str(native_root) not in sys.path:
        sys.path.insert(0, str(native_root))
    module = importlib.import_module("bw_leveldb_native")
    dll_path = _native_dll_path(module, native_root)
    if not dll_path.exists():
        raise ImportError(f"Native LevelDB DLL not found: {dll_path}")
    if not bool(getattr(module, "__native_ready__", False)):
        raise ImportError("Native LevelDB binding is not implemented yet.")
    return BWNativeBackend(module.DB(db_path, create_if_missing=create_if_missing))


def _open_leveldb_module(db_path: str, create_if_missing: bool) -> LevelDBBackend:
    import leveldb

    return LevelDBModuleBackend(leveldb.LevelDB(db_path, create_if_missing=create_if_missing))


def _open_plyvel(db_path: str, create_if_missing: bool) -> LevelDBBackend:
    import plyvel

    return PlyvelBackend(plyvel.DB(db_path, create_if_missing=create_if_missing))


def _detect_bw_native() -> str:
    native_root = _builtin_native_root()
    if native_root.exists() and str(native_root) not in sys.path:
        sys.path.insert(0, str(native_root))
    module = importlib.import_module("bw_leveldb_native")
    dll_path = _native_dll_path(module, native_root)
    if not dll_path.exists():
        raise RuntimeError(f"Native LevelDB DLL not found: {dll_path}")
    if not bool(getattr(module, "__native_ready__", False)):
        raise RuntimeError("Native LevelDB binding is not implemented yet.")
    return str(getattr(module, "__version__", "available"))


def _native_dll_path(module, native_root: Path) -> Path:
    bindings = importlib.import_module("bw_leveldb_native.ctypes_bindings")
    default_path = Path(getattr(bindings, "DEFAULT_DLL_PATH", native_root / "vendor" / "win64" / "leveldb_bedrock.dll"))
    legacy_path = Path(getattr(bindings, "LEGACY_DLL_PATH", native_root / "vendor" / "win64" / "leveldb.dll"))
    if default_path.exists():
        return default_path
    return legacy_path


def _detect_leveldb_module() -> str:
    import leveldb

    return str(getattr(leveldb, "__version__", "available"))


def _detect_plyvel() -> str:
    import plyvel

    return str(getattr(plyvel, "__version__", "available"))
