from __future__ import annotations

from pathlib import Path

from .ctypes_bindings import DEFAULT_DLL_PATH, LEGACY_DLL_PATH, LevelDBCLibrary


BACKEND_VERSION = "leveldb-native/0.1"
CAPABILITIES = "open,iterate,get,put,delete,put_batch"
COMMIT_FILE = Path(__file__).resolve().parents[1] / "vendor" / "win64" / "LEVELDB_COMMIT.txt"


def leveldb_commit() -> str:
    if COMMIT_FILE.exists():
        text = COMMIT_FILE.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return text
    return "unknown"


def leveldb_runtime_version() -> str:
    dll_path = DEFAULT_DLL_PATH if DEFAULT_DLL_PATH.exists() else LEGACY_DLL_PATH
    if not dll_path.exists():
        return f"leveldb/{leveldb_commit()}"
    library = LevelDBCLibrary(dll_path)
    try:
        lib = library.lib
        if hasattr(lib, "leveldb_major_version") and hasattr(lib, "leveldb_minor_version"):
            return f"leveldb/{lib.leveldb_major_version()}.{lib.leveldb_minor_version()} ({leveldb_commit()})"
        return f"leveldb/{leveldb_commit()}"
    finally:
        library.close_loader()


def backend_version() -> str:
    return f"{BACKEND_VERSION} + {leveldb_runtime_version()}"
