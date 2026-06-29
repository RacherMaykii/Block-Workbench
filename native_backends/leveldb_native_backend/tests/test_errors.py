from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _helpers import ROOT, require_native_dll


class ErrorTests(unittest.TestCase):
    def test_missing_dll_raises_clear_error(self) -> None:
        from bw_leveldb_native.ctypes_bindings import LevelDBCLibrary
        from bw_leveldb_native.errors import LevelDBLibraryNotFound

        missing = ROOT / "vendor" / "win64" / "missing-leveldb.dll"
        with self.assertRaises(LevelDBLibraryNotFound):
            LevelDBCLibrary(missing)

    def test_create_if_missing_false_does_not_create_database(self) -> None:
        require_native_dll(self)

        from bw_leveldb_native import DB
        from bw_leveldb_native.errors import LevelDBOpenError

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = Path(temp_dir) / "missing_db"
            with self.assertRaises(LevelDBOpenError):
                DB(db_path, create_if_missing=False)
            self.assertFalse(db_path.exists())

    def test_repeated_close_is_safe(self) -> None:
        require_native_dll(self)

        from bw_leveldb_native import DB

        with tempfile.TemporaryDirectory() as temp_dir:
            db = DB(Path(temp_dir) / "db", create_if_missing=True)
            db.close()
            db.close()

    def test_bad_block_type_message_is_classified(self) -> None:
        from bw_leveldb_native.errors import LevelDBNativeError, LevelDBUnsupportedDatabaseError
        from bw_leveldb_native.errors import error_type_for_message, normalize_error_message

        message = "Corruption: bad block type"
        self.assertIs(error_type_for_message(message, LevelDBNativeError), LevelDBUnsupportedDatabaseError)
        normalized = normalize_error_message(message)
        self.assertIn("内置 LevelDB DLL 无法读取", normalized)
        self.assertIn(message, normalized)


if __name__ == "__main__":
    unittest.main()
