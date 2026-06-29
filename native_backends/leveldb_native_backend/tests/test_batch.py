from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _helpers import require_native_dll


class BatchTests(unittest.TestCase):
    def test_batch_put_delete_and_empty_batch(self) -> None:
        require_native_dll(self)

        from bw_leveldb_native import DB
        from bw_leveldb_native.errors import LevelDBKeyError

        with tempfile.TemporaryDirectory() as temp_dir:
            db = DB(Path(temp_dir) / "db", create_if_missing=True)
            try:
                db.put_batch({})
                db.put_batch({b"a": b"1", b"b": b"2", b"nul\x00key": b"nul\x00value"})
                self.assertEqual(db.get(b"a"), b"1")
                self.assertEqual(db.get(b"b"), b"2")
                self.assertEqual(db.get(b"nul\x00key"), b"nul\x00value")

                db.put_batch({b"a": None, b"b": b"updated"})
                with self.assertRaises(LevelDBKeyError):
                    db.get(b"a")
                self.assertEqual(db.get(b"b"), b"updated")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
