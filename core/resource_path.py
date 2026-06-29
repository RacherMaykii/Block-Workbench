from __future__ import annotations

import sys
from pathlib import Path

from core.constants import APP_DIR, RESOURCES


def get_resource_path(relative_path: str | Path) -> Path:
    """Resolve a bundled or source-tree resource path."""
    relative = Path(relative_path)
    if relative.is_absolute():
        return relative

    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / relative)

    candidates.extend(
        [
            APP_DIR / relative,
            RESOURCES / relative,
            APP_DIR.parent / relative,
            Path.cwd() / relative,
        ]
    )

    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0] if candidates else Path(relative)


def read_text_resource(relative_path: str | Path, encoding: str = "utf-8") -> str | None:
    path = get_resource_path(relative_path)
    try:
        return path.read_text(encoding=encoding)
    except OSError:
        return None
