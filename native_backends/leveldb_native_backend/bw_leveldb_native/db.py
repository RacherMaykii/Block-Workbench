from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Iterator, Mapping

from .ctypes_bindings import (
    LevelDBCLibrary,
    c_bytes,
    copy_c_buffer,
    copy_c_buffer_and_free,
    make_error_pointer,
    raise_if_error,
)
from .errors import LevelDBKeyError, LevelDBNativeError, LevelDBOpenError


LEVELDB_NO_COMPRESSION = 0


class DB:
    def __init__(self, path: str | Path, *, create_if_missing: bool = False) -> None:
        self.path = Path(path)
        self.create_if_missing = bool(create_if_missing)
        self._lib = LevelDBCLibrary()
        self._db = None
        self._read_options = None
        self._write_options = None
        self._closed = False
        self._open()

    def _open(self) -> None:
        if not self.create_if_missing and not self.path.exists():
            raise LevelDBOpenError(f"No database exists to open at {self.path}")
        lib = self._lib.lib
        options = lib.leveldb_options_create()
        if not options:
            raise LevelDBNativeError("leveldb_options_create returned null.")
        try:
            lib.leveldb_options_set_create_if_missing(options, 1 if self.create_if_missing else 0)
            # Minecraft Bedrock can read Mojang raw-deflate table blocks and
            # plain LevelDB blocks, but Snappy-compressed table blocks written
            # by stock LevelDB builds can make the game report "bad block type".
            # Keep writes uncompressed for maximum Bedrock compatibility.
            lib.leveldb_options_set_compression(options, LEVELDB_NO_COMPRESSION)
            disable_auto_compactions = getattr(lib, "leveldb_options_set_disable_auto_compactions", None)
            if callable(disable_auto_compactions):
                disable_auto_compactions(options, 1)
            error = make_error_pointer()
            # This build uses CreateFileA / FindFirstFileA, not UTF-8 Win32 paths.
            if os.name == "nt":
                path_bytes = str(self.path).encode("mbcs", errors="replace")
                if path_bytes.decode("mbcs", errors="replace") != str(self.path):
                    raise LevelDBOpenError("内置数据库无法表示该路径，请使用系统代码页支持的目录。")
            else:
                path_bytes = os.fsencode(self.path)
            db = lib.leveldb_open(options, path_bytes, ctypes.byref(error))
            raise_if_error(self._lib, error, error_type=LevelDBOpenError)
            if not db:
                raise LevelDBOpenError("leveldb_open returned null without an error message.")
            self._db = db
        finally:
            lib.leveldb_options_destroy(options)

        self._read_options = lib.leveldb_readoptions_create()
        self._write_options = lib.leveldb_writeoptions_create()
        if not self._read_options or not self._write_options:
            self.close()
            raise LevelDBNativeError("Failed to create LevelDB read/write options.")

    def iterate(self, *, prefix: bytes = b"") -> Iterator[tuple[bytes, bytes]]:
        self._ensure_open()
        if not isinstance(prefix, bytes):
            raise TypeError("prefix must be bytes")
        lib = self._lib.lib
        iterator = lib.leveldb_create_iterator(self._db, self._read_options)
        if not iterator:
            raise LevelDBNativeError("leveldb_create_iterator returned null.")
        error_to_raise: BaseException | None = None
        try:
            seek = getattr(lib, "leveldb_iter_seek", None)
            if prefix and seek:
                seek(iterator, prefix, len(prefix))
            else:
                lib.leveldb_iter_seek_to_first(iterator)
            while bool(lib.leveldb_iter_valid(iterator)):
                key_length = ctypes.c_size_t()
                value_length = ctypes.c_size_t()
                key_ptr = lib.leveldb_iter_key(iterator, ctypes.byref(key_length))
                key = copy_c_buffer(key_ptr, key_length.value)
                if prefix and not key.startswith(prefix):
                    if key > prefix:
                        break
                    lib.leveldb_iter_next(iterator)
                    continue
                value_ptr = lib.leveldb_iter_value(iterator, ctypes.byref(value_length))
                value = copy_c_buffer(value_ptr, value_length.value)
                yield key, value
                lib.leveldb_iter_next(iterator)
        except BaseException as exc:
            error_to_raise = exc
            raise
        finally:
            try:
                error = make_error_pointer()
                lib.leveldb_iter_get_error(iterator, ctypes.byref(error))
                if error.value:
                    if error_to_raise is None:
                        raise_if_error(self._lib, error)
                    else:
                        try:
                            raise_if_error(self._lib, error)
                        except BaseException:
                            pass
            finally:
                lib.leveldb_iter_destroy(iterator)

    def get(self, key: bytes) -> bytes:
        self._ensure_open()
        key = c_bytes(key)
        value_length = ctypes.c_size_t()
        error = make_error_pointer()
        value_ptr = self._lib.lib.leveldb_get(
            self._db,
            self._read_options,
            key,
            len(key),
            ctypes.byref(value_length),
            ctypes.byref(error),
        )
        raise_if_error(self._lib, error)
        value = copy_c_buffer_and_free(self._lib, value_ptr, value_length.value)
        if value is None:
            raise LevelDBKeyError(key)
        return value

    def put(self, key: bytes, value: bytes) -> None:
        self._ensure_open()
        key = c_bytes(key)
        value = c_bytes(value)
        error = make_error_pointer()
        self._lib.lib.leveldb_put(self._db, self._write_options, key, len(key), value, len(value), ctypes.byref(error))
        raise_if_error(self._lib, error)

    def delete(self, key: bytes) -> None:
        self._ensure_open()
        key = c_bytes(key)
        error = make_error_pointer()
        self._lib.lib.leveldb_delete(self._db, self._write_options, key, len(key), ctypes.byref(error))
        raise_if_error(self._lib, error)

    def put_batch(self, batch: Mapping[bytes, bytes | None]) -> None:
        self._ensure_open()
        if not batch:
            return
        lib = self._lib.lib
        write_batch = lib.leveldb_writebatch_create()
        if not write_batch:
            raise LevelDBNativeError("leveldb_writebatch_create returned null.")
        try:
            for key, value in batch.items():
                key = c_bytes(key)
                if value is None:
                    lib.leveldb_writebatch_delete(write_batch, key, len(key))
                else:
                    value = c_bytes(value)
                    lib.leveldb_writebatch_put(write_batch, key, len(key), value, len(value))
            error = make_error_pointer()
            lib.leveldb_write(self._db, self._write_options, write_batch, ctypes.byref(error))
            raise_if_error(self._lib, error)
        finally:
            lib.leveldb_writebatch_destroy(write_batch)

    def compact(self) -> bool:
        self._ensure_open()
        compact_range = getattr(self._lib.lib, "leveldb_compact_range", None)
        if not callable(compact_range):
            return False
        compact_range(self._db, None, 0, None, 0)
        return True

    def property_value(self, name: bytes) -> bytes | None:
        self._ensure_open()
        if not hasattr(self._lib.lib, "leveldb_property_value"):
            return None
        name = c_bytes(name)
        pointer = self._lib.lib.leveldb_property_value(self._db, name)
        if not pointer:
            return None
        try:
            return ctypes.string_at(pointer)
        finally:
            self._lib.lib.leveldb_free(ctypes.c_void_p(pointer))

    def close(self) -> None:
        if self._closed:
            return
        lib = self._lib.lib
        if self._read_options:
            lib.leveldb_readoptions_destroy(self._read_options)
            self._read_options = None
        if self._write_options:
            lib.leveldb_writeoptions_destroy(self._write_options)
            self._write_options = None
        if self._db:
            lib.leveldb_close(self._db)
            self._db = None
        self._lib.close_loader()
        self._closed = True

    def _ensure_open(self) -> None:
        if self._closed or not self._db:
            raise LevelDBNativeError("LevelDB database is closed.")

    def __enter__(self) -> DB:
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass
