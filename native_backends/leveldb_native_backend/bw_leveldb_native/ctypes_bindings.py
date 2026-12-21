from __future__ import annotations

import ctypes
import os
from pathlib import Path

from .errors import LevelDBLibraryNotFound, LevelDBNativeError, error_type_for_message, normalize_error_message


ROOT_DIR = Path(__file__).resolve().parents[1]
DEFAULT_DLL_PATH = ROOT_DIR / "vendor" / "win64" / "leveldb_bedrock_nocompact.dll"
LEGACY_DLL_PATH = ROOT_DIR / "vendor" / "win64" / "leveldb.dll"


class LevelDBCLibrary:
    def __init__(self, dll_path: Path | None = None) -> None:
        if dll_path is None and not DEFAULT_DLL_PATH.exists() and LEGACY_DLL_PATH.exists():
            dll_path = LEGACY_DLL_PATH
        self.dll_path = Path(dll_path or DEFAULT_DLL_PATH)
        if not self.dll_path.exists():
            raise LevelDBLibraryNotFound(f"Native LevelDB DLL not found: {self.dll_path}")
        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            self._dll_directory = os.add_dll_directory(str(self.dll_path.parent))
        else:
            self._dll_directory = None
        self.lib = ctypes.CDLL(str(self.dll_path))
        self._declare()

    def close_loader(self) -> None:
        if self._dll_directory is not None:
            self._dll_directory.close()
            self._dll_directory = None

    def _declare(self) -> None:
        c_void_p = ctypes.c_void_p
        c_char_p = ctypes.c_char_p
        c_size_t = ctypes.c_size_t
        c_ubyte = ctypes.c_ubyte
        err_ptr = ctypes.POINTER(c_void_p)

        self.lib.leveldb_options_create.argtypes = []
        self.lib.leveldb_options_create.restype = c_void_p
        self.lib.leveldb_options_destroy.argtypes = [c_void_p]
        self.lib.leveldb_options_destroy.restype = None
        self.lib.leveldb_options_set_create_if_missing.argtypes = [c_void_p, c_ubyte]
        self.lib.leveldb_options_set_create_if_missing.restype = None
        self.lib.leveldb_options_set_compression.argtypes = [c_void_p, ctypes.c_int]
        self.lib.leveldb_options_set_compression.restype = None
        if hasattr(self.lib, "leveldb_options_set_disable_auto_compactions"):
            self.lib.leveldb_options_set_disable_auto_compactions.argtypes = [c_void_p, c_ubyte]
            self.lib.leveldb_options_set_disable_auto_compactions.restype = None

        self.lib.leveldb_open.argtypes = [c_void_p, c_char_p, err_ptr]
        self.lib.leveldb_open.restype = c_void_p
        self.lib.leveldb_close.argtypes = [c_void_p]
        self.lib.leveldb_close.restype = None

        self.lib.leveldb_readoptions_create.argtypes = []
        self.lib.leveldb_readoptions_create.restype = c_void_p
        self.lib.leveldb_readoptions_destroy.argtypes = [c_void_p]
        self.lib.leveldb_readoptions_destroy.restype = None

        self.lib.leveldb_writeoptions_create.argtypes = []
        self.lib.leveldb_writeoptions_create.restype = c_void_p
        self.lib.leveldb_writeoptions_destroy.argtypes = [c_void_p]
        self.lib.leveldb_writeoptions_destroy.restype = None

        self.lib.leveldb_get.argtypes = [c_void_p, c_void_p, c_char_p, c_size_t, ctypes.POINTER(c_size_t), err_ptr]
        self.lib.leveldb_get.restype = c_void_p
        self.lib.leveldb_put.argtypes = [c_void_p, c_void_p, c_char_p, c_size_t, c_char_p, c_size_t, err_ptr]
        self.lib.leveldb_put.restype = None
        self.lib.leveldb_delete.argtypes = [c_void_p, c_void_p, c_char_p, c_size_t, err_ptr]
        self.lib.leveldb_delete.restype = None

        self.lib.leveldb_create_iterator.argtypes = [c_void_p, c_void_p]
        self.lib.leveldb_create_iterator.restype = c_void_p
        self.lib.leveldb_iter_destroy.argtypes = [c_void_p]
        self.lib.leveldb_iter_destroy.restype = None
        self.lib.leveldb_iter_seek_to_first.argtypes = [c_void_p]
        self.lib.leveldb_iter_seek_to_first.restype = None
        if hasattr(self.lib, "leveldb_iter_seek"):
            self.lib.leveldb_iter_seek.argtypes = [c_void_p, c_char_p, c_size_t]
            self.lib.leveldb_iter_seek.restype = None
        self.lib.leveldb_iter_valid.argtypes = [c_void_p]
        self.lib.leveldb_iter_valid.restype = c_ubyte
        self.lib.leveldb_iter_next.argtypes = [c_void_p]
        self.lib.leveldb_iter_next.restype = None
        self.lib.leveldb_iter_key.argtypes = [c_void_p, ctypes.POINTER(c_size_t)]
        self.lib.leveldb_iter_key.restype = c_void_p
        self.lib.leveldb_iter_value.argtypes = [c_void_p, ctypes.POINTER(c_size_t)]
        self.lib.leveldb_iter_value.restype = c_void_p
        self.lib.leveldb_iter_get_error.argtypes = [c_void_p, err_ptr]
        self.lib.leveldb_iter_get_error.restype = None

        self.lib.leveldb_writebatch_create.argtypes = []
        self.lib.leveldb_writebatch_create.restype = c_void_p
        self.lib.leveldb_writebatch_destroy.argtypes = [c_void_p]
        self.lib.leveldb_writebatch_destroy.restype = None
        self.lib.leveldb_writebatch_put.argtypes = [c_void_p, c_char_p, c_size_t, c_char_p, c_size_t]
        self.lib.leveldb_writebatch_put.restype = None
        self.lib.leveldb_writebatch_delete.argtypes = [c_void_p, c_char_p, c_size_t]
        self.lib.leveldb_writebatch_delete.restype = None
        self.lib.leveldb_write.argtypes = [c_void_p, c_void_p, c_void_p, err_ptr]
        self.lib.leveldb_write.restype = None

        if hasattr(self.lib, "leveldb_compact_range"):
            self.lib.leveldb_compact_range.argtypes = [c_void_p, c_char_p, c_size_t, c_char_p, c_size_t]
            self.lib.leveldb_compact_range.restype = None

        self.lib.leveldb_free.argtypes = [c_void_p]
        self.lib.leveldb_free.restype = None

        if hasattr(self.lib, "leveldb_property_value"):
            self.lib.leveldb_property_value.argtypes = [c_void_p, c_char_p]
            self.lib.leveldb_property_value.restype = c_void_p
        if hasattr(self.lib, "leveldb_major_version"):
            self.lib.leveldb_major_version.argtypes = []
            self.lib.leveldb_major_version.restype = ctypes.c_int
        if hasattr(self.lib, "leveldb_minor_version"):
            self.lib.leveldb_minor_version.argtypes = []
            self.lib.leveldb_minor_version.restype = ctypes.c_int


def make_error_pointer() -> ctypes.c_void_p:
    return ctypes.c_void_p()


def raise_if_error(lib: LevelDBCLibrary, error_pointer: ctypes.c_void_p, *, error_type=LevelDBNativeError) -> None:
    if not error_pointer.value:
        return
    try:
        message = ctypes.string_at(error_pointer.value).decode("utf-8", "replace")
    finally:
        lib.lib.leveldb_free(ctypes.c_void_p(error_pointer.value))
    resolved_error_type = error_type_for_message(message, error_type)
    raise resolved_error_type(normalize_error_message(message))


def c_bytes(data: bytes) -> bytes:
    if not isinstance(data, bytes):
        raise TypeError("LevelDB keys and values must be bytes.")
    return data


def copy_c_buffer_and_free(lib: LevelDBCLibrary, pointer: int | None, length: int) -> bytes | None:
    if not pointer:
        return None
    try:
        return ctypes.string_at(pointer, length)
    finally:
        lib.lib.leveldb_free(ctypes.c_void_p(pointer))


def copy_c_buffer(pointer: int | None, length: int) -> bytes:
    if not pointer:
        return b""
    return ctypes.string_at(pointer, length)
