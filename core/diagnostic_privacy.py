"""Hash and redact diagnostic fields before logging or exporting them."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .constants import directory_size_bytes


SENSITIVE_KEYS_EXACT = {
    "path",
    "world_path",
    "original_path",
    "temp_path",
    "output_path",
    "backup_path",
    "player_id",
    "uuid",
    "xuid",
    "seed",
    "raw",
    "raw_value",
    "nbt",
    "colors",
    "image",
}
SENSITIVE_KEY_SUFFIXES = ("_path", "_raw", "_raw_value", "_nbt", "_colors", "_image")


def hash_text(value: object, digest_size: int = 12) -> str:
    text = "" if value is None else str(value)
    return hashlib.blake2b(text.encode("utf-8", errors="replace"), digest_size=digest_size).hexdigest()


def hash_bytes(value: bytes, digest_size: int = 12) -> str:
    return hashlib.blake2b(value, digest_size=digest_size).hexdigest()


def safe_filename(path: Path | str | None) -> str:
    if not path:
        return ""
    return Path(path).name


def safe_path_info(path: Path | str | None) -> dict[str, Any]:
    if not path:
        return {}
    value = Path(path)
    info = {"name": value.name, "path_hash": hash_text(str(value.resolve() if value.exists() else value))}
    try:
        if value.exists():
            info["exists"] = True
            info["size"] = value.stat().st_size if value.is_file() else directory_size_bytes(value)
        else:
            info["exists"] = False
    except OSError:
        info["exists"] = None
    return info


def _redact(value: Any) -> Any:
    if isinstance(value, Path):
        return safe_path_info(value)
    if isinstance(value, bytes):
        return {"bytes_len": len(value), "hash": hash_bytes(value)}
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            lower = key_text.lower()
            if lower in SENSITIVE_KEYS_EXACT or lower.endswith(SENSITIVE_KEY_SUFFIXES):
                if "filename" in lower or lower.endswith("name"):
                    redacted[key_text] = safe_filename(str(child))
                elif isinstance(child, (str, Path)):
                    redacted[key_text] = safe_path_info(child)
                elif isinstance(child, bytes):
                    redacted[key_text] = {"bytes_len": len(child), "hash": hash_bytes(child)}
                else:
                    redacted[key_text] = {"redacted": True, "hash": hash_text(child)}
            else:
                redacted[key_text] = _redact(child)
        return redacted
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        if len(items) > 50:
            return {"count": len(items), "sample": [_redact(item) for item in items[:20]]}
        return [_redact(item) for item in items]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
