from __future__ import annotations

from .backend_info import CAPABILITIES, backend_version
from .db import DB
from .errors import (
    LevelDBKeyError,
    LevelDBLibraryNotFound,
    LevelDBNativeError,
    LevelDBOpenError,
    LevelDBUnsupportedDatabaseError,
)

__all__ = [
    "CAPABILITIES",
    "DB",
    "LevelDBKeyError",
    "LevelDBLibraryNotFound",
    "LevelDBNativeError",
    "LevelDBOpenError",
    "LevelDBUnsupportedDatabaseError",
    "backend_version",
]

__version__ = backend_version()
__native_ready__ = True
