from __future__ import annotations


class LevelDBNativeError(RuntimeError):
    """Base error for the native LevelDB backend."""


class LevelDBLibraryNotFound(LevelDBNativeError):
    """Raised when the bundled native LevelDB library cannot be found."""


class LevelDBOpenError(LevelDBNativeError):
    """Raised when LevelDB cannot open a database."""


class LevelDBKeyError(KeyError):
    """Raised when a key is missing."""


class LevelDBUnsupportedDatabaseError(LevelDBNativeError):
    """Raised when the loaded LevelDB library cannot read this database format."""


_UNSUPPORTED_DATABASE_MARKERS = (
    "bad block type",
    "unsupported compression",
    "unknown compression",
)


def normalize_error_message(message: str) -> str:
    lowered = message.lower()
    if any(marker in lowered for marker in _UNSUPPORTED_DATABASE_MARKERS):
        return (
            f"{message}\n\n"
            "当前内置 LevelDB DLL 无法读取此 Bedrock 数据库块格式。"
            "这通常不是地图画或玩家数据解析问题，也不一定表示存档损坏；"
            "更常见原因是当前 DLL 不支持该存档使用的 LevelDB block 类型或压缩方式。\n\n"
            "处理方式：在 设置 > 高级功能 > LevelDB 读取后端 中切换到已验证的外部 LevelDB 后端，"
            "或更换支持该存档格式的内置 leveldb.dll。"
        )
    return message


def error_type_for_message(message: str, default_type=LevelDBNativeError):
    lowered = message.lower()
    if default_type is LevelDBNativeError and any(marker in lowered for marker in _UNSUPPORTED_DATABASE_MARKERS):
        return LevelDBUnsupportedDatabaseError
    return default_type
