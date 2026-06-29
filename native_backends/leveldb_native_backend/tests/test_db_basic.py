from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _helpers import require_native_dll


class DBBasicTests(unittest.TestCase):
    def test_open_put_get_delete_missing_and_close(self) -> None:
        require_native_dll(self)

        from bw_leveldb_native import DB
        from bw_leveldb_native.errors import LevelDBKeyError, LevelDBNativeError

        with tempfile.TemporaryDirectory() as temp_dir:
            db = DB(Path(temp_dir) / "db", create_if_missing=True)
            try:
                db.put(b"key", b"value")
                db.put(b"binary\x00key", b"binary\x00value")
                self.assertEqual(db.get(b"key"), b"value")
                self.assertEqual(db.get(b"binary\x00key"), b"binary\x00value")

                db.delete(b"key")
                with self.assertRaises(LevelDBKeyError):
                    db.get(b"key")

                db.close()
                db.close()
                with self.assertRaises(LevelDBNativeError):
                    db.get(b"binary\x00key")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
