from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bw_leveldb_native.ctypes_bindings import DEFAULT_DLL_PATH  # noqa: E402


def require_native_dll(testcase: unittest.TestCase) -> None:
    if not DEFAULT_DLL_PATH.exists():
        testcase.skipTest(f"Native LevelDB DLL not found: {DEFAULT_DLL_PATH}")
