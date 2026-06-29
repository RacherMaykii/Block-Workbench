from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _helpers import require_native_dll


class IteratorTests(unittest.TestCase):
    def test_iterator_is_lazy_and_returns_bytes(self) -> None:
        require_native_dll(self)

        from bw_leveldb_native import DB

        with tempfile.TemporaryDirectory() as temp_dir:
            db = DB(Path(temp_dir) / "db", create_if_missing=True)
            try:
                db.put_batch({b"b": b"2", b"a": b"1", b"nul\x00key": b"nul\x00value"})
                iterator = db.iterate()
                self.assertFalse(isinstance(iterator, list))
                records = list(iterator)
                self.assertEqual(records, [(b"a", b"1"), (b"b", b"2"), (b"nul\x00key", b"nul\x00value")])
                self.assertTrue(all(isinstance(key, bytes) and isinstance(value, bytes) for key, value in records))
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
