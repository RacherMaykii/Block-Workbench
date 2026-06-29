from __future__ import annotations

import os
import shutil
from array import array
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter

from core import chunk_package
from core import biome_editor
from core import diagnostics
from core.map_art import build_map_art_cleanup_plan, scan_map_art
from core.portal_tools import scan_portals
from core.cache_manager import (
    cache_debug_snapshot,
    cache_index_entry_count,
    cache_size_bytes,
    cached_region_tile_count,
    db_fingerprint,
    last_db_fingerprint,
    legacy_world_namespaces,
    save_db_fingerprint,
    stable_world_namespace,
)
from core.bedrock_db import build_snapshot, can_reuse_snapshot, delete_chunk_records, snapshot_metadata
from core.constants import BIOME_CACHE, CHUNK_LIBRARY, ITEM_ICONS_CACHE, LOG_DIR, directory_size_bytes
from core.leveldb_backend import backend_name
from core.raw_bedrock_renderer import RawBedrockRenderer
from core.session import WorldSession
