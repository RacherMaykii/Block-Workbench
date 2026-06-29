from __future__ import annotations

import hashlib
import pickle
import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Any

import numpy
from core.bedrock_nbt import CompoundTag, IntTag, ReadContext, load_many
from PySide6.QtGui import QColor, QImage, QPainter

from . import diagnostics
from .cache_manager import cache_entry_metadata, flush_cache_index, register_cache_file, touch_cache_file, update_cache_entry_metadata
from .constants import MAP_CACHE, normalize_dimension
from .leveldb_backend import open_leveldb
from .map_renderer import color_for_block


DIMENSION_IDS = {
    "minecraft:overworld": None,
    "minecraft:the_nether": 1,
    "minecraft:the_end": 2,
}

TOP_SURFACE_CACHE_VERSION = 6
TILE_CACHE_VERSION = 4
POSITION_TILE_CACHE_VERSION = 4
POSITION_REGION_CACHE_VERSION = 4
POSITION_TILE_GROUP_CACHE_VERSION = 4
POSITION_REGION_CHUNKS = 32
RENDER_MODE_TOP_VIEW = "top_view"
RENDER_MODE_LAYER_SLICE = "layer_slice"
H4_NUMPY_DEBUG_COMPARE = False
H4_TOP_Y_ALGORITHM = "auto"
_H4_Y_WEIGHTS_UINT32 = (1 << numpy.arange(16, dtype=numpy.uint32)).reshape(1, 16, 1)


def is_air_name(name: str) -> bool:
    return name == "air" or str(name).endswith(":air")


def palette_indices_for_mask(
    storage_indices: numpy.ndarray,
    block_ids: numpy.ndarray,
    mask: numpy.ndarray,
):
    pairs = numpy.stack((storage_indices[mask], block_ids[mask]), axis=1)
    if pairs.size == 0:
        return
    for storage_index, palette_index in numpy.unique(pairs, axis=0):
        yield int(storage_index), int(palette_index)


@dataclass(frozen=True)
class RawBlock:
    namespaced_name: str
    properties: dict[str, Any]

    @property
    def base_name(self) -> str:
        return self.namespaced_name.split(":", 1)[-1]


@dataclass(frozen=True)
class StoragePreview:
    packed_payload: bytes
    palette: list[RawBlock]


@dataclass
class PaletteRenderTables:
    palette_key: str
    colors: numpy.ndarray
    is_air: numpy.ndarray
    is_visible: numpy.ndarray
    needs_tint: numpy.ndarray
    lazy_colors: dict[tuple[int, int], tuple[int, int, int, int]] = field(default_factory=dict)
    lazy_indices: set[int] = field(default_factory=set)
    lazy_lock: threading.RLock = field(default_factory=threading.RLock)


class RawBedrockRenderer:
    """Lightweight Bedrock map renderer.

        This reads LevelDB subchunk bytes directly and decodes only the block palette
    needed for a top-surface map preview. It only keeps the data needed for fast previews.
    """

    _highest_bit_lookup_cache: numpy.ndarray | None = None
    _highest_bit_lookup_lock = threading.RLock()

    def __init__(
        self,
        db,
        dimension: str,
        owns_db: bool = False,
        cache_write_enabled: bool = True,
        cache_namespace: str | None = None,
    ) -> None:
        self.db = db
        self.dimension = normalize_dimension(dimension)
        self.dimension_id = DIMENSION_IDS.get(dimension)
        self.owns_db = owns_db
        self.cache_write_enabled = cache_write_enabled
        self.cache_namespace = cache_namespace
        self._surface_cache: dict[tuple[int, int], tuple[numpy.ndarray, numpy.ndarray]] = {}
        self._position_region_cache: dict[tuple[int, int, int], QImage | None] = {}
        self._dirty_position_regions: set[tuple[int, int, int]] = set()
        self._position_region_locks: dict[tuple[int, int, int], threading.RLock] = {}
        self._position_region_locks_guard = threading.RLock()
        self._block_color_cache: dict[tuple[str, tuple[tuple[str, str], ...], int], tuple[int, int, int, int]] = {}
        self._block_color_cache_lock = threading.RLock()
        self._palette_render_cache: dict[str, PaletteRenderTables] = {}
        self._palette_render_cache_lock = threading.RLock()
        self._seen_block_state_keys: set[tuple[str, tuple[tuple[str, str], ...]]] = set()
        self._palette_key_samples: list[str] = []
        self._slowest_block_color_resolve: tuple[float, str] = (0.0, "")
        self._raw_value_cache: dict[bytes, bytes] = {}
        self._raw_value_cache_lock = threading.RLock()
        self._palette_cache_hits_local = 0
        self._palette_cache_misses_local = 0
        self._h4_columns_checked_local = 0
        self._h4_y_checks_local = 0
        started = perf_counter()
        self.subchunk_keys = self._index_subchunk_keys()
        diagnostics.log_stage(
            "F. 扫描 LevelDB chunk keys",
            perf_counter() - started,
            f"chunks={len(self.subchunk_keys)}",
        )
        diagnostics.set_counter("render_mode", RENDER_MODE_TOP_VIEW)
        diagnostics.set_counter("layer_y", None)
        diagnostics.set_counter("cache_key_render_mode", RENDER_MODE_TOP_VIEW)
        diagnostics.set_counter("cache_key_layer_y", None)
        diagnostics.set_counter("cache_mode_compatible", True)
        diagnostics.set_counter("palette_cache_scope", "renderer_instance")
        diagnostics.set_counter("h4_visible_mask_buffer_reuse_enabled", False)

    @classmethod
    def from_world_path(
        cls,
        world_path: Path,
        dimension: str,
        cache_write_enabled: bool = True,
        cache_namespace: str | None = None,
    ) -> "RawBedrockRenderer":
        db = open_leveldb(world_path / "db", create_if_missing=False)
        return cls(db, dimension, owns_db=True, cache_write_enabled=cache_write_enabled, cache_namespace=cache_namespace)

    def close(self) -> None:
        self._flush_position_region_cache()
        flush_cache_index()
        close = getattr(self.db, "close", None)
        if self.owns_db and callable(close):
            close()

    def chunk_coords(self) -> list[tuple[int, int]]:
        return list(self.subchunk_keys)

    def _index_subchunk_keys(self) -> dict[tuple[int, int], list[tuple[int, bytes]]]:
        indexed: dict[tuple[int, int], list[tuple[int, bytes]]] = {}
        for key, _ in self.db.iterate():
            parsed = self._parse_subchunk_key(key)
            if parsed is None:
                continue
            cx, cz, cy = parsed
            indexed.setdefault((cx, cz), []).append((cy, key))
        for values in indexed.values():
            values.sort(reverse=True)
        return indexed

    def _parse_subchunk_key(self, key: bytes) -> tuple[int, int, int] | None:
        if self.dimension_id is None:
            if len(key) == 10 and key[8:9] == b"/":
                cx, cz = struct.unpack("<ii", key[:8])
                cy = struct.unpack("b", key[9:10])[0]
                return cx, cz, cy
            return None
        if len(key) == 14 and key[12:13] == b"/":
            cx, cz, dim = struct.unpack("<iii", key[:12])
            if dim != self.dimension_id:
                return None
            cy = struct.unpack("b", key[13:14])[0]
            return cx, cz, cy
        return None

    def render_chunk(
        self,
        cx: int,
        cz: int,
        step: int,
        record_diagnostics: bool = True,
        use_position_cache: bool = True,
    ) -> QImage | None:
        subchunks = self.subchunk_keys.get((cx, cz))
        if not subchunks:
            if record_diagnostics:
                diagnostics.increment_counter("missing_chunks")
                diagnostics.add_reason("index_missing")
            return None
        started = perf_counter()
        position_tile = self._load_position_tile_cache(cx, cz, step) if use_position_cache else None
        if record_diagnostics:
            diagnostics.record_stage("G. 判断 dirty/missing tiles", perf_counter() - started)
        if position_tile is not None:
            if record_diagnostics:
                diagnostics.increment_counter("cache_hit_chunks")
            return position_tile
        if record_diagnostics:
            diagnostics.increment_counter("cache_miss_chunks")
            diagnostics.increment_counter("dirty_chunks")
            diagnostics.add_reason("cache_file_missing")
        rebuild_started = perf_counter()
        payloads = self._read_subchunk_payloads(subchunks)
        if payloads is None:
            if record_diagnostics:
                diagnostics.increment_counter("missing_chunks")
                diagnostics.add_reason("unknown")
            return None
        content_hash = self._chunk_content_hash(payloads)
        tile = self._load_tile_cache(content_hash, step)
        if tile is not None:
            self._save_position_tile_cache(cx, cz, step, tile)
            if record_diagnostics:
                diagnostics.record_stage("H. 重建 missing/dirty tiles", perf_counter() - rebuild_started)
            return tile

        cached = self._load_top_surface_cache(cx, cz, content_hash)
        if cached is not None:
            colors, heights = cached
            image = self._image_from_top_surface(colors, heights, step)
            self._save_tile_cache(content_hash, step, image)
            self._save_position_tile_cache(cx, cz, step, image)
            if record_diagnostics:
                diagnostics.record_stage("H. 重建 missing/dirty tiles", perf_counter() - rebuild_started)
            return image

        surface = self._build_top_surface(cx, cz, payloads)
        if surface is None:
            if record_diagnostics:
                diagnostics.increment_counter("missing_chunks")
                diagnostics.add_reason("unknown")
            return None
        colors, heights = surface
        self._save_top_surface_cache(cx, cz, content_hash, colors, heights)
        image = self._image_from_top_surface(colors, heights, step)
        self._save_tile_cache(content_hash, step, image)
        self._save_position_tile_cache(cx, cz, step, image)
        if record_diagnostics:
            diagnostics.record_stage("H. 重建 missing/dirty tiles", perf_counter() - rebuild_started)
        return image

    def render_chunk_top_first(self, cx: int, cz: int, step: int) -> QImage | None:
        subchunks = self.subchunk_keys.get((cx, cz))
        if not subchunks:
            diagnostics.increment_counter("subchunks_skipped_missing")
            return None

        colors = numpy.zeros((16, 16, 4), dtype=numpy.uint8)
        heights = numpy.full((16, 16), -32768, dtype=numpy.int16)
        found = numpy.zeros((16, 16), dtype=bool)
        decoded_count = 0
        requested_count = 0

        for key_cy, key in subchunks:
            if bool(found.all()):
                diagnostics.increment_counter("h4_subchunks_skipped_after_all_columns_found", max(0, len(subchunks) - requested_count))
                break
            requested_count += 1
            diagnostics.increment_counter("subchunks_requested")
            started = perf_counter()
            try:
                data = self._get_subchunk_data(key)
            except Exception:
                diagnostics.increment_counter("subchunks_skipped_missing")
                continue
            diagnostics.record_stage("H2 LevelDB raw value 读取", perf_counter() - started)
            diagnostics.increment_counter("subchunks_found")

            started = perf_counter()
            try:
                decoded_cy, storage_previews = self._parse_subchunk_palette_preview(data, key_cy)
            except Exception:
                diagnostics.increment_counter("subchunks_skipped_missing")
                continue
            diagnostics.record_stage("H3a subchunk palette 检查", perf_counter() - started)
            diagnostics.increment_counter("subchunks_palette_checked")
            if not storage_previews:
                diagnostics.increment_counter("subchunks_skipped_all_air_before_decode")
                continue
            if all(self._storage_preview_all_air(storage) for storage in storage_previews):
                diagnostics.increment_counter("subchunks_skipped_all_air_before_decode")
                diagnostics.increment_counter("h4_palette_all_air_skipped")
                continue
            if all(self._storage_preview_all_invalid_for_map(storage) for storage in storage_previews):
                diagnostics.increment_counter("subchunks_skipped_all_invalid_before_search")
                continue

            started = perf_counter()
            try:
                storages = self._decode_storage_previews(storage_previews)
            except Exception:
                diagnostics.increment_counter("subchunks_skipped_missing")
                continue
            diagnostics.record_stage("H3 subchunk block indices 解码", perf_counter() - started)
            diagnostics.increment_counter("subchunks_block_indices_decoded")
            diagnostics.increment_counter("subchunks_decoded")
            decoded_count += 1

            if self._storages_all_air(storages):
                diagnostics.increment_counter("subchunks_skipped_all_air")
                continue
            if self._storages_all_invalid_for_map(storages):
                diagnostics.increment_counter("subchunks_skipped_all_invalid_before_search")
                continue

            started = perf_counter()
            top = self._top_blocks_in_subchunk(storages)
            diagnostics.record_stage("H4 最高方块搜索", perf_counter() - started)
            diagnostics.increment_counter("subchunks_entered_top_search")
            if top is None:
                diagnostics.increment_counter("subchunks_skipped_all_air")
                diagnostics.increment_counter("h4_all_air_subchunks_skipped")
                continue

            local_y, block_ids, storage_indices = top
            pending = (~found) & (local_y >= 0)
            if not bool(pending.any()):
                continue

            merge_started = perf_counter()
            absolute_heights = (decoded_cy * 16 + local_y).astype(numpy.int16)
            resolved_before = int(found.sum())
            diagnostics.record_stage("h4_top_view_merge_time", perf_counter() - merge_started)
            color_started = perf_counter()
            palette_tables_by_storage: dict[int, PaletteRenderTables] = {}
            for storage_index, palette_index in palette_indices_for_mask(storage_indices, block_ids, pending):
                palette = storages[storage_index][1]
                tables = palette_tables_by_storage.get(storage_index)
                if tables is None:
                    tables = self._palette_render_tables(palette)
                    palette_tables_by_storage[storage_index] = tables
                block_mask = pending & (storage_indices == storage_index) & (block_ids == palette_index)
                if not bool(block_mask.any()):
                    continue
                diagnostics.increment_counter("h5_top_block_state_count")
                for height in numpy.unique(absolute_heights[block_mask]):
                    height_mask = block_mask & (absolute_heights == height)
                    colors[height_mask] = self._palette_color_for_index(
                        tables,
                        palette,
                        int(palette_index),
                        int(height),
                        "top_view",
                    )
                    heights[height_mask] = height
                    found[height_mask] = True
            diagnostics.increment_counter("columns_resolved_total", int(found.sum()) - resolved_before)
            self._record_top_y_stats(heights)
            diagnostics.record_stage("H5 方块颜色映射", perf_counter() - color_started)

        if decoded_count and decoded_count < len(subchunks):
            diagnostics.increment_counter("chunks_early_stopped")
        if requested_count < len(subchunks):
            diagnostics.increment_counter("subchunks_skipped_missing", len(subchunks) - requested_count)
        if not bool(found.any()):
            return None
        self._surface_cache[(cx, cz)] = (colors, heights)
        image = self._image_from_top_surface(colors, heights, step)
        self._save_position_tile_cache(cx, cz, step, image)
        return image

    def cached_tile_group_image(self, origin_cx: int, origin_cz: int, tile_chunks: int, step: int) -> QImage | None:
        marker = self._position_tile_group_marker_path(origin_cx, origin_cz, tile_chunks, step)
        if marker is None or not marker.exists():
            return None
        if not self._cache_mode_compatible(marker, RENDER_MODE_TOP_VIEW, None):
            return None
        key = self._position_region_key(origin_cx, origin_cz, step)
        with self._position_region_lock(key):
            atlas = self._load_position_region_cache(key)
            if atlas is None:
                return None
            rx, rz, _ = key
            chunk_pixels = 16 // step
            x = (origin_cx - rx * POSITION_REGION_CHUNKS) * chunk_pixels
            y = (origin_cz - rz * POSITION_REGION_CHUNKS) * chunk_pixels
            size = tile_chunks * chunk_pixels
            tile = atlas.copy(x, y, size, size)
            return None if tile.isNull() else tile

    def cached_tile_group_fingerprint(self, origin_cx: int, origin_cz: int, tile_chunks: int, step: int) -> str | None:
        marker = self._position_tile_group_marker_path(origin_cx, origin_cz, tile_chunks, step)
        if marker is None or not marker.exists():
            return None
        if not self._cache_mode_compatible(marker, RENDER_MODE_TOP_VIEW, None):
            return None
        metadata = cache_entry_metadata(marker)
        value = metadata.get("tile_fingerprint")
        if value:
            return str(value)
        try:
            text = marker.read_text(encoding="utf-8").strip()
            if text and text != "ok":
                return text
        except Exception:
            pass
        return None

    @staticmethod
    def _cache_mode_compatible(path: Path, render_mode: str, layer_y: int | None) -> bool:
        metadata = cache_entry_metadata(path)
        cached_mode = metadata.get("render_mode")
        cached_layer = metadata.get("layer_y")
        diagnostics.set_counter("cache_key_render_mode", render_mode)
        diagnostics.set_counter("cache_key_layer_y", layer_y)
        if cached_mode is None:
            compatible = render_mode == RENDER_MODE_TOP_VIEW
        else:
            compatible = str(cached_mode) == render_mode and (
                (cached_layer is None and layer_y is None)
                or (cached_layer is not None and layer_y is not None and int(cached_layer) == int(layer_y))
            )
        diagnostics.set_counter("cache_mode_compatible", compatible)
        if not compatible:
            diagnostics.increment_counter("cache_mode_mismatch_count")
        return compatible

    def tile_fingerprint(self, coords: list[tuple[int, int]]) -> str:
        digest = hashlib.blake2b(digest_size=16)
        records = 0
        hash_bytes = 0
        for cx, cz in sorted(coords):
            subchunks = self.subchunk_keys.get((cx, cz), [])
            digest.update(struct.pack("<iiH", cx, cz, len(subchunks)))
            hash_bytes += 10
            for cy, key in subchunks:
                records += 1
                digest.update(struct.pack("<i", cy))
                digest.update(struct.pack("<H", len(key)))
                digest.update(key)
                hash_bytes += 6 + len(key)
                try:
                    data = self._get_subchunk_data(key)
                except Exception:
                    diagnostics.increment_counter("subchunks_skipped_missing")
                    digest.update(b"missing")
                    hash_bytes += 7
                    continue
                digest.update(struct.pack("<I", len(data)))
                digest.update(data)
                hash_bytes += 4 + len(data)
        diagnostics.increment_counter("tile_fingerprint_input_chunks", len(coords))
        diagnostics.increment_counter("tile_fingerprint_input_records", records)
        diagnostics.increment_counter("tile_fingerprint_hash_bytes_estimated", hash_bytes)
        diagnostics.set_counter("tile_fingerprint_next_optimization_candidate", True)
        return digest.hexdigest()

    def mark_position_tile_group_cached(
        self,
        origin_cx: int,
        origin_cz: int,
        tile_chunks: int,
        step: int,
        tile_fingerprint: str | None = None,
    ) -> None:
        if not self.cache_write_enabled:
            return
        marker = self._position_tile_group_marker_path(origin_cx, origin_cz, tile_chunks, step)
        if marker is None:
            return
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            started = perf_counter()
            marker.write_text(tile_fingerprint or "ok", encoding="utf-8")
            diagnostics.record_stage("H7 缓存文件写入", perf_counter() - started)
            started = perf_counter()
            register_cache_file(marker)
            metadata = {
                "render_mode": RENDER_MODE_TOP_VIEW,
                "layer_y": None,
                "cache_key_render_mode": RENDER_MODE_TOP_VIEW,
                "cache_key_layer_y": None,
            }
            if tile_fingerprint:
                metadata["tile_fingerprint"] = tile_fingerprint
            update_cache_entry_metadata(marker, metadata)
            diagnostics.record_stage("H8 cache_index 写入", perf_counter() - started)
        except Exception:
            pass

    def clear_position_tile_group_area(self, origin_cx: int, origin_cz: int, tile_chunks: int, step: int) -> None:
        if not self.cache_write_enabled or not self.cache_namespace:
            return
        key = self._position_region_key(origin_cx, origin_cz, step)
        wait_started = perf_counter()
        with self._position_region_lock(key):
            diagnostics.record_stage("H9 锁等待/队列等待", perf_counter() - wait_started)
            atlas = self._load_position_region_cache(key)
            tile_size = 16 // step
            expected = POSITION_REGION_CHUNKS * tile_size
            if atlas is None:
                atlas = QImage(expected, expected, QImage.Format.Format_RGBA8888)
                atlas.fill(QColor(0, 0, 0, 0))
                self._position_region_cache[key] = atlas
            rx, rz, _ = key
            x = (origin_cx - rx * POSITION_REGION_CHUNKS) * tile_size
            y = (origin_cz - rz * POSITION_REGION_CHUNKS) * tile_size
            size = tile_chunks * tile_size
            painter = QPainter(atlas)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(x, y, size, size, QColor(0, 0, 0, 0))
            painter.end()
            self._dirty_position_regions.add(key)

    def invalidate_position_region(self, origin_cx: int, origin_cz: int, step: int) -> None:
        key = self._position_region_key(origin_cx, origin_cz, step)
        with self._position_region_lock(key):
            self._position_region_cache.pop(key, None)
            self._dirty_position_regions.discard(key)
            rx, rz, _ = key
            path = self._position_region_cache_path(rx, rz, step)
            if path is not None:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            self._delete_position_tile_group_markers_for_region(rx, rz, step)

    def _build_top_surface(
        self,
        cx: int,
        cz: int,
        payloads: list[tuple[int, bytes, bytes]],
    ) -> tuple[numpy.ndarray, numpy.ndarray] | None:
        colors = numpy.zeros((16, 16, 4), dtype=numpy.uint8)
        heights = numpy.full((16, 16), -32768, dtype=numpy.int16)
        found = numpy.zeros((16, 16), dtype=bool)

        for key_cy, _key, data in payloads:
            try:
                decoded_cy, storages = self._decode_subchunk(data, key_cy)
            except Exception:
                return None
            if not storages:
                continue

            top = self._top_blocks_in_subchunk(storages)
            if top is None:
                diagnostics.increment_counter("h4_all_air_subchunks_skipped")
                continue
            local_y, block_ids, palette_indices = top
            pending = (~found) & (local_y >= 0)
            if not bool(pending.any()):
                continue
            absolute_heights = (decoded_cy * 16 + local_y).astype(numpy.int16)
            palette_tables_by_storage: dict[int, PaletteRenderTables] = {}
            for storage_index, palette_index in palette_indices_for_mask(palette_indices, block_ids, pending):
                palette = storages[storage_index][1]
                tables = palette_tables_by_storage.get(storage_index)
                if tables is None:
                    tables = self._palette_render_tables(palette)
                    palette_tables_by_storage[storage_index] = tables
                block_mask = pending & (palette_indices == storage_index) & (block_ids == palette_index)
                if not bool(block_mask.any()):
                    continue
                diagnostics.increment_counter("h5_top_block_state_count")
                for height in numpy.unique(absolute_heights[block_mask]):
                    height_mask = block_mask & (absolute_heights == height)
                    colors[height_mask] = self._palette_color_for_index(
                        tables,
                        palette,
                        int(palette_index),
                        int(height),
                        "top_view",
                    )
                    heights[height_mask] = height
                    found[height_mask] = True
            if bool(found.all()):
                break
        if not bool(found.any()):
            return None
        self._surface_cache[(cx, cz)] = (colors, heights)
        return colors, heights

    def _rgba_for_block(self, block: RawBlock, height: int, source: str = "top_view") -> tuple[int, int, int, int]:
        diagnostics.increment_counter("h5_resolve_color_calls")
        diagnostics.increment_counter("h5_resolve_color_calls_total")
        diagnostics.increment_counter(f"h5_resolve_color_calls_from_{source}")
        try:
            state_key = self._canonical_block_state_key(block)
            tint_sensitive = self._block_color_cache_bypass(block)
            key_properties = state_key[1] + ((("__tint_mode", "default"),) if tint_sensitive else ())
            key = (state_key[0], key_properties, int(height))
            cacheable = True
            with self._block_color_cache_lock:
                if state_key not in self._seen_block_state_keys:
                    self._seen_block_state_keys.add(state_key)
                    diagnostics.set_counter("h5_unique_block_states", len(self._seen_block_state_keys))
                diagnostics.increment_counter("h5_block_color_cache_requests")
                cached = self._block_color_cache.get(key)
                if cached is not None:
                    diagnostics.increment_counter("block_color_cache_hits")
                    diagnostics.increment_counter("h5_block_color_cache_hits")
                    diagnostics.increment_counter("h5_color_from_block_cache")
                    if tint_sensitive:
                        diagnostics.increment_counter("tint_cache_hits")
                    return cached
        except Exception:
            state_key = (block.namespaced_name, ())
            key = (block.namespaced_name, (), int(height))
            cacheable = False
            tint_sensitive = False
        diagnostics.increment_counter("block_color_cache_misses")
        diagnostics.increment_counter("h5_block_color_cache_misses")
        if tint_sensitive:
            diagnostics.increment_counter("tint_sensitive_total")
            diagnostics.increment_counter("tint_sensitive_cached")
            diagnostics.increment_counter("tint_cache_misses")
            diagnostics.set_counter("tint_cache_key_mode", "canonical_state_key+default_tint_mode+height")
        started = perf_counter()
        color = color_for_block(block, height)
        elapsed = perf_counter() - started
        rgba = (color.red(), color.green(), color.blue(), color.alpha())
        key_hash = diagnostics.hash_text(f"{state_key}|{int(height)}", digest_size=8)
        with self._block_color_cache_lock:
            if elapsed > self._slowest_block_color_resolve[0]:
                self._slowest_block_color_resolve = (elapsed, key_hash)
                diagnostics.set_counter("h5_slowest_block_color_resolve", f"{elapsed:.6f}s key={key_hash}")
            if cacheable:
                self._block_color_cache[key] = rgba
                if tint_sensitive:
                    diagnostics.increment_counter("tint_default_color_used")
                else:
                    diagnostics.increment_counter("tint_fixed_color_used")
            else:
                diagnostics.increment_counter("h5_color_fallback")
                diagnostics.increment_counter("tint_unsafe_fallback_used")
        return rgba

    def _palette_color_for_index(
        self,
        tables: PaletteRenderTables,
        palette: list[RawBlock],
        palette_index: int,
        height: int,
        source: str,
    ) -> tuple[int, int, int, int]:
        if source == "top_view":
            diagnostics.increment_counter("h5_top_block_color_requests")
        elif source == "layer_slice":
            diagnostics.increment_counter("layer_slice_color_lazy_used")
        diagnostics.increment_counter("h5_lazy_color_resolve_requests")
        diagnostics.increment_counter("h5_palette_table_color_requests")
        key = (int(palette_index), int(height))
        try:
            with tables.lazy_lock:
                cached = tables.lazy_colors.get(key)
                if cached is not None:
                    diagnostics.increment_counter("palette_color_lazy_cache_hits")
                    diagnostics.increment_counter("h5_color_from_palette_table")
                    return cached
            started = perf_counter()
            rgba = self._rgba_for_block(palette[int(palette_index)], int(height), source=source)
            diagnostics.record_stage("palette_color_lazy_resolve_time", perf_counter() - started)
            with tables.lazy_lock:
                tables.lazy_colors[key] = rgba
                tables.lazy_indices.add(int(palette_index))
                if 0 <= int(palette_index) < len(tables.colors):
                    tables.colors[int(palette_index)] = rgba
                diagnostics.set_counter("palette_color_lazy_unique_indices", len(tables.lazy_indices))
            diagnostics.increment_counter("palette_color_lazy_cache_misses")
            diagnostics.increment_counter("palette_color_lazy_resolve_count")
            diagnostics.increment_counter("h5_color_from_palette_table")
            return rgba
        except Exception:
            diagnostics.increment_counter("h5_color_fallback")
            diagnostics.increment_counter("palette_unsafe_fallback_entries")
            try:
                color = color_for_block(palette[int(palette_index)], int(height))
                return color.red(), color.green(), color.blue(), color.alpha()
            except Exception:
                return 0, 0, 0, 0

    @staticmethod
    def _canonical_block_state_key(block: RawBlock) -> tuple[str, tuple[tuple[str, str], ...]]:
        properties: list[tuple[str, str]] = []
        for name, value in sorted(block.properties.items(), key=lambda item: str(item[0])):
            properties.append((str(name), RawBedrockRenderer._stable_property_value(value)))
        return block.namespaced_name, tuple(properties)

    @staticmethod
    def _stable_property_value(value: Any) -> str:
        for attribute in ("py_str", "py_int", "py_bool", "py_float"):
            if hasattr(value, attribute):
                try:
                    return f"{attribute}:{getattr(value, attribute)}"
                except Exception:
                    break
        return f"{type(value).__name__}:{str(value).strip(chr(34))}"

    @staticmethod
    def _block_color_cache_bypass(block: RawBlock) -> bool:
        key = block.base_name
        return (
            key in {"water", "flowing_water", "grass", "tallgrass", "fern", "large_fern"}
            or "leaves" in key
            or "foliage" in key
            or "vine" in key
            or "seagrass" in key
            or key in {"reeds", "sugar_cane"}
        )

    def _palette_render_tables(self, palette: list[RawBlock]) -> PaletteRenderTables:
        key_started = perf_counter()
        palette_key = self._stable_palette_key(palette)
        diagnostics.record_stage("palette_key_build_time", perf_counter() - key_started)
        diagnostics.set_counter("palette_cache_worker_count", 1)
        diagnostics.set_counter("palette_color_table_lazy_enabled", True)
        with self._palette_render_cache_lock:
            cached = self._palette_render_cache.get(palette_key)
            if cached is not None:
                self._palette_cache_hits_local += 1
                diagnostics.increment_counter("palette_cache_hits")
                diagnostics.increment_counter("palette_tables_cache_hits")
                self._update_palette_cache_stats()
                return cached
            self._palette_cache_misses_local += 1
        diagnostics.increment_counter("palette_cache_misses")
        diagnostics.increment_counter("palette_tables_cache_misses")
        started = perf_counter()
        try:
            visible_started = perf_counter()
            is_air = numpy.array(
                [is_air_name(block.base_name) or is_air_name(block.namespaced_name) for block in palette],
                dtype=bool,
            )
            is_visible = ~is_air
            diagnostics.record_stage("palette_visible_table_build_time", perf_counter() - visible_started)

            color_started = perf_counter()
            colors = numpy.zeros((len(palette), 4), dtype=numpy.uint8)
            needs_tint = numpy.zeros((len(palette),), dtype=bool)
            tint_count = 0
            for index, block in enumerate(palette):
                try:
                    tint = self._block_color_cache_bypass(block)
                    needs_tint[index] = tint
                    if tint:
                        tint_count += 1
                except Exception:
                    diagnostics.increment_counter("palette_unsafe_fallback_entries")
            diagnostics.record_stage("palette_color_table_build_time", perf_counter() - color_started)
            diagnostics.increment_counter("palette_tint_sensitive_entries", tint_count)
            diagnostics.increment_counter("palette_color_eager_avoided_count", len(palette))
            tables = PaletteRenderTables(palette_key, colors, is_air, is_visible, needs_tint)
        except Exception:
            diagnostics.increment_counter("palette_unsafe_fallback_entries")
            size = len(palette)
            tables = PaletteRenderTables(
                palette_key,
                numpy.zeros((size, 4), dtype=numpy.uint8),
                numpy.array([False] * size, dtype=bool),
                numpy.array([True] * size, dtype=bool),
                numpy.array([True] * size, dtype=bool),
            )
        diagnostics.record_stage("palette_tables_build_time", perf_counter() - started)
        with self._palette_render_cache_lock:
            self._palette_render_cache[palette_key] = tables
            diagnostics.increment_counter("palette_cache_puts")
            diagnostics.increment_counter("palette_tables_cache_puts")
            self._update_palette_cache_stats()
        return tables

    def _stable_palette_key(self, palette: list[RawBlock]) -> str:
        digest = hashlib.blake2b(digest_size=16)
        for block in palette:
            name, properties = self._canonical_block_state_key(block)
            digest.update(name.encode("utf-8", errors="replace"))
            digest.update(b"\0")
            for prop_name, prop_value in properties:
                digest.update(prop_name.encode("utf-8", errors="replace"))
                digest.update(b"=")
                digest.update(prop_value.encode("utf-8", errors="replace"))
                digest.update(b";")
            digest.update(b"\xff")
        palette_key = digest.hexdigest()
        self._remember_palette_key_sample(palette_key)
        return palette_key

    def _remember_palette_key_sample(self, palette_key: str) -> None:
        with self._block_color_cache_lock:
            if len(self._palette_key_samples) < 8 and palette_key not in self._palette_key_samples:
                self._palette_key_samples.append(palette_key)
                diagnostics.set_counter("palette_cache_key_samples", ", ".join(self._palette_key_samples))

    def _update_palette_cache_stats(self) -> None:
        size = len(self._palette_render_cache)
        diagnostics.set_counter("palette_cache_size", size)
        diagnostics.set_counter("palette_tables_cache_size", size)
        hits = self._palette_cache_hits_local
        misses = self._palette_cache_misses_local
        total = hits + misses
        if total:
            rate = round(hits / total, 4)
            diagnostics.set_counter("palette_cache_hit_rate", rate)
            diagnostics.set_counter("palette_tables_cache_hit_rate", rate)
        diagnostics.set_counter("palette_cache_merged_stats", "renderer_instance_shared")

    def _image_from_top_surface(self, colors: numpy.ndarray, heights: numpy.ndarray, step: int) -> QImage:
        size = 16 // step
        image = QImage(size, size, QImage.Format.Format_RGBA8888)
        image.fill(QColor(0, 0, 0, 0))
        for px, x0 in enumerate(range(0, 16, step)):
            for pz, z0 in enumerate(range(0, 16, step)):
                height_area = heights[x0 : min(x0 + step, 16), z0 : min(z0 + step, 16)]
                if not bool((height_area > -32768).any()):
                    continue
                local_index = int(numpy.argmax(height_area))
                dx, dz = numpy.unravel_index(local_index, height_area.shape)
                rgba = colors[x0 + dx, z0 + dz]
                image.setPixelColor(px, pz, QColor(int(rgba[0]), int(rgba[1]), int(rgba[2]), int(rgba[3])))
        return image

    @staticmethod
    def _record_top_y_stats(heights: numpy.ndarray) -> None:
        valid = heights[heights > -32768]
        if valid.size == 0:
            return
        diagnostics.set_counter("h4_top_y_min", int(valid.min()))
        diagnostics.set_counter("h4_top_y_max", int(valid.max()))
        diagnostics.set_counter("h4_top_y_avg", round(float(valid.mean()), 3))
        values, counts = numpy.unique(valid, return_counts=True)
        if values.size:
            top_index = int(numpy.argmax(counts))
            diagnostics.set_counter("h4_top_y_most_common", int(values[top_index]))
            pairs = sorted(zip(values.tolist(), counts.tolist()), key=lambda item: item[1], reverse=True)[:6]
            diagnostics.set_counter("h4_top_y_histogram_summary", ", ".join(f"{int(y)}:{int(count)}" for y, count in pairs))
            flat_confidence = round(float(counts[top_index]) / float(valid.size), 4)
            diagnostics.set_counter("flat_world_like_detected", flat_confidence >= 0.65)
            diagnostics.set_counter("flat_world_like_confidence", flat_confidence)

    def _top_blocks_in_subchunk(
        self,
        storages: list[tuple[numpy.ndarray, list[RawBlock]]],
    ) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None:
        diagnostics.set_counter("h4_numpy_fast_path_enabled", True)
        diagnostics.set_counter("h4_numpy_debug_compare_enabled", H4_NUMPY_DEBUG_COMPARE)
        try:
            result = self._top_blocks_in_subchunk_numpy(storages)
            if H4_NUMPY_DEBUG_COMPARE:
                diagnostics.increment_counter("h4_numpy_debug_compared_subchunks")
                fallback = self._top_blocks_in_subchunk_fallback(storages)
                if not self._top_results_equal(result, fallback):
                    diagnostics.increment_counter("h4_numpy_debug_mismatch_subchunks")
                    diagnostics.increment_counter("h4_numpy_debug_mismatch_columns", self._top_result_mismatch_columns(result, fallback))
                    return fallback
            return result
        except Exception as exc:
            diagnostics.increment_counter("h4_numpy_fast_path_fallback")
            diagnostics.set_counter("h4_numpy_fast_path_fallback_reasons", type(exc).__name__)
            started = perf_counter()
            result = self._top_blocks_in_subchunk_fallback(storages)
            diagnostics.record_stage("h4_python_fallback_time", perf_counter() - started)
            return result

    def _top_blocks_in_subchunk_numpy(
        self,
        storages: list[tuple[numpy.ndarray, list[RawBlock]]],
    ) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None:
        best_y = numpy.full((16, 16), -1, dtype=numpy.int16)
        best_block = numpy.zeros((16, 16), dtype=numpy.uint32)
        best_storage = numpy.zeros((16, 16), dtype=numpy.uint16)
        any_found = False

        for storage_index, (blocks, palette) in enumerate(storages):
            diagnostics.increment_counter("h4_numpy_fast_path_used")
            diagnostics.increment_counter("h4_subchunks_processed_top_view")
            diagnostics.increment_counter("h4_columns_checked", 256)
            diagnostics.increment_counter("h4_y_checks_total", int(blocks.size))
            self._h4_columns_checked_local += 256
            self._h4_y_checks_local += int(blocks.size)
            diagnostics.set_counter("h4_max_y_checks_per_column", 16)
            convert_started = perf_counter()
            if isinstance(blocks, numpy.ndarray):
                diagnostics.increment_counter("h4_indices_already_numpy_count")
                diagnostics.increment_counter("h4_indices_no_copy_fast_path_count")
                diagnostics.set_counter("h3_indices_output_dtype", str(blocks.dtype))
                diagnostics.set_counter("h3_indices_output_shape", "x".join(str(value) for value in blocks.shape))
            else:
                diagnostics.increment_counter("h4_indices_asarray_count")
                blocks = numpy.asarray(blocks)
            if blocks.dtype.kind not in {"u", "i"}:
                diagnostics.increment_counter("h4_indices_astype_count")
                blocks = blocks.astype(numpy.uint32, copy=False)
            if blocks.shape != (16, 16, 16):
                diagnostics.increment_counter("h4_indices_reshape_count")
                blocks = blocks.reshape((16, 16, 16))
            diagnostics.record_stage("h4_numpy_indices_convert_time", perf_counter() - convert_started)
            tables = self._palette_render_tables(palette)
            if bool(tables.is_air.all()):
                diagnostics.increment_counter("h4_visible_mask_skipped_all_air_palette")
                diagnostics.increment_counter("h4_palette_all_air_skipped")
                diagnostics.increment_counter("h4_numpy_empty_columns", 256)
                continue
            if not bool(tables.is_visible.any()):
                diagnostics.increment_counter("h4_visible_mask_skipped_all_invisible_palette")
                diagnostics.increment_counter("h4_numpy_empty_columns", 256)
                continue
            if len(palette) == 1 and bool(tables.is_visible[0]):
                diagnostics.increment_counter("h4_visible_mask_single_visible_palette_fast_path")
                has_visible = numpy.ones((16, 16), dtype=bool)
                top_y = numpy.full((16, 16), 15, dtype=numpy.int16)
                top_blocks = numpy.zeros((16, 16), dtype=blocks.dtype)
            else:
                diagnostics.increment_counter("h4_visible_mask_alloc_count")
                started = perf_counter()
                visible = tables.is_visible[blocks]
                diagnostics.record_stage("h4_numpy_visible_mask_time", perf_counter() - started)
                started = perf_counter()
                has_visible, top_y = self._compute_top_y(visible)
                top_blocks = numpy.take_along_axis(blocks, top_y[:, None, :], axis=1).squeeze(axis=1)
                diagnostics.record_stage("h4_numpy_top_y_time", perf_counter() - started)
            if not bool(has_visible.any()):
                diagnostics.increment_counter("h4_numpy_empty_columns", 256)
                continue
            update = has_visible & (top_y > best_y)
            if not bool(update.any()):
                continue
            found_columns = int(update.sum())
            diagnostics.increment_counter("h4_numpy_result_columns", int(has_visible.sum()))
            diagnostics.increment_counter("h4_columns_found_by_numpy", found_columns)
            best_y[update] = top_y[update]
            best_block[update] = top_blocks[update]
            best_storage[update] = storage_index
            any_found = True
            diagnostics.set_counter("h4_columns_remaining_for_lower_subchunks", int((best_y < 0).sum()))

        columns_checked = self._h4_columns_checked_local
        y_checks = self._h4_y_checks_local
        if columns_checked:
            diagnostics.set_counter("h4_avg_y_checks_per_column", round(y_checks / columns_checked, 4))
        if not any_found:
            return None
        return best_y, best_block, best_storage

    def _compute_top_y(self, visible: numpy.ndarray) -> tuple[numpy.ndarray, numpy.ndarray]:
        algorithm = H4_TOP_Y_ALGORITHM
        selected = "bitmask_lookup" if algorithm == "auto" else algorithm
        diagnostics.set_counter("h4_top_y_algorithm", selected)
        diagnostics.set_counter(
            "h4_top_y_algorithm_selected_reason",
            "auto_prefers_bitmask_lookup" if algorithm == "auto" else "configured",
        )
        try:
            if selected == "weighted_max":
                return self._compute_top_y_weighted_max(visible)
            if selected == "argmax":
                return self._compute_top_y_argmax(visible)
            return self._compute_top_y_bitmask_lookup(visible)
        except Exception as exc:
            diagnostics.increment_counter("h4_top_y_algorithm_fallback_count")
            diagnostics.set_counter("h4_top_y_algorithm_fallback_reasons", type(exc).__name__)
            return self._compute_top_y_argmax(visible)

    def _compute_top_y_argmax(self, visible: numpy.ndarray) -> tuple[numpy.ndarray, numpy.ndarray]:
        started = perf_counter()
        has_visible = visible.any(axis=1)
        reversed_visible = visible[:, ::-1, :]
        top_y = (15 - numpy.argmax(reversed_visible, axis=1)).astype(numpy.int16)
        top_y = numpy.where(has_visible, top_y, -1).astype(numpy.int16, copy=False)
        diagnostics.record_stage("h4_top_y_argmax_time", perf_counter() - started)
        return has_visible, top_y

    def _compute_top_y_weighted_max(self, visible: numpy.ndarray) -> tuple[numpy.ndarray, numpy.ndarray]:
        started = perf_counter()
        ys = numpy.arange(16, dtype=numpy.int16).reshape(1, 16, 1)
        top_y = numpy.where(visible, ys, -1).max(axis=1).astype(numpy.int16, copy=False)
        has_visible = top_y >= 0
        diagnostics.record_stage("h4_top_y_weighted_max_time", perf_counter() - started)
        return has_visible, top_y

    def _compute_top_y_bitmask_lookup(self, visible: numpy.ndarray) -> tuple[numpy.ndarray, numpy.ndarray]:
        started = perf_counter()
        lookup = self._highest_bit_lookup()
        column_masks = (visible.astype(numpy.uint32, copy=False) * _H4_Y_WEIGHTS_UINT32).sum(
            axis=1,
            dtype=numpy.uint32,
        )
        top_y = lookup[column_masks.astype(numpy.uint16, copy=False)]
        has_visible = top_y >= 0
        diagnostics.record_stage("h4_top_y_bitmask_lookup_time", perf_counter() - started)
        return has_visible, top_y.astype(numpy.int16, copy=False)

    @classmethod
    def _highest_bit_lookup(cls) -> numpy.ndarray:
        with cls._highest_bit_lookup_lock:
            if cls._highest_bit_lookup_cache is None:
                started = perf_counter()
                lookup = numpy.full((65536,), -1, dtype=numpy.int16)
                values = numpy.arange(1, 65536, dtype=numpy.uint32)
                lookup[1:] = numpy.floor(numpy.log2(values)).astype(numpy.int16)
                cls._highest_bit_lookup_cache = lookup
                diagnostics.record_stage("h4_top_y_lookup_build_time", perf_counter() - started)
            return cls._highest_bit_lookup_cache

    @staticmethod
    def _top_results_equal(
        left: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None,
        right: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None,
    ) -> bool:
        if left is None or right is None:
            return left is right
        return all(numpy.array_equal(a, b) for a, b in zip(left, right))

    @staticmethod
    def _top_result_mismatch_columns(
        left: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None,
        right: tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None,
    ) -> int:
        if left is None or right is None:
            return 256
        mismatch = (left[0] != right[0]) | (left[1] != right[1]) | (left[2] != right[2])
        return int(mismatch.sum())

    def _top_blocks_in_subchunk_fallback(
        self,
        storages: list[tuple[numpy.ndarray, list[RawBlock]]],
    ) -> tuple[numpy.ndarray, numpy.ndarray, numpy.ndarray] | None:
        best_y = numpy.full((16, 16), -1, dtype=numpy.int16)
        best_block = numpy.zeros((16, 16), dtype=numpy.uint32)
        best_storage = numpy.zeros((16, 16), dtype=numpy.uint16)
        any_found = False

        for storage_index, (blocks, palette) in enumerate(storages):
            air_ids = numpy.array(
                [
                    index
                    for index, block in enumerate(palette)
                    if is_air_name(block.base_name) or is_air_name(block.namespaced_name)
                ],
                dtype=numpy.uint32,
            )
            solid = ~numpy.isin(blocks, air_ids)
            has_solid = solid.any(axis=1)
            if not bool(has_solid.any()):
                continue
            reversed_solid = solid[:, ::-1, :]
            top_y = (15 - numpy.argmax(reversed_solid, axis=1)).astype(numpy.int16)
            top_blocks = numpy.take_along_axis(blocks, top_y[:, None, :], axis=1).squeeze(axis=1)
            update = has_solid & (top_y > best_y)
            if not bool(update.any()):
                continue
            best_y[update] = top_y[update]
            best_block[update] = top_blocks[update]
            best_storage[update] = storage_index
            any_found = True

        if not any_found:
            return None
        return best_y, best_block, best_storage

    def _read_subchunk_payloads(self, subchunks: list[tuple[int, bytes]]) -> list[tuple[int, bytes, bytes]] | None:
        payloads: list[tuple[int, bytes, bytes]] = []
        try:
            for cy, key in subchunks:
                payloads.append((cy, key, self._get_subchunk_data(key)))
        except Exception:
            return None
        return payloads

    def _get_subchunk_data(self, key: bytes) -> bytes:
        with self._raw_value_cache_lock:
            cached = self._raw_value_cache.get(key)
        if cached is not None:
            return cached
        data = self.db.get(key)
        with self._raw_value_cache_lock:
            self._raw_value_cache[key] = data
        return data

    def _chunk_content_hash(self, payloads: list[tuple[int, bytes, bytes]]) -> str:
        digest = hashlib.md5()
        for cy, key, data in payloads:
            digest.update(struct.pack("<i", cy))
            digest.update(struct.pack("<I", len(key)))
            digest.update(key)
            digest.update(struct.pack("<I", len(data)))
            digest.update(data)
        return digest.hexdigest()

    def _surface_cache_path(self, content_hash: str) -> Path:
        dimension = self.dimension.replace("minecraft:", "").replace(":", "_")
        return MAP_CACHE / "top_surface" / dimension / f"v{TOP_SURFACE_CACHE_VERSION}" / f"{content_hash}.pkl"

    def _tile_cache_path(self, content_hash: str, step: int) -> Path:
        dimension = self.dimension.replace("minecraft:", "").replace(":", "_")
        return MAP_CACHE / "chunk_tiles" / dimension / f"v{TILE_CACHE_VERSION}" / f"step_{step}" / f"{content_hash}.png"

    def _position_tile_cache_path(self, cx: int, cz: int, step: int) -> Path | None:
        if not self.cache_namespace:
            return None
        dimension = self.dimension.replace("minecraft:", "").replace(":", "_")
        return (
            MAP_CACHE
            / "position_tiles"
            / self.cache_namespace
            / dimension
            / f"v{POSITION_TILE_CACHE_VERSION}"
            / f"step_{step}"
            / f"{cx}_{cz}.png"
        )

    def _position_region_cache_path(self, rx: int, rz: int, step: int) -> Path | None:
        if not self.cache_namespace:
            return None
        dimension = self.dimension.replace("minecraft:", "").replace(":", "_")
        return (
            MAP_CACHE
            / "position_regions"
            / self.cache_namespace
            / dimension
            / f"v{POSITION_REGION_CACHE_VERSION}"
            / f"step_{step}"
            / f"{rx}_{rz}.png"
        )

    def _position_tile_group_marker_path(self, origin_cx: int, origin_cz: int, tile_chunks: int, step: int) -> Path | None:
        if not self.cache_namespace:
            return None
        dimension = self.dimension.replace("minecraft:", "").replace(":", "_")
        return (
            MAP_CACHE
            / "position_tile_groups"
            / self.cache_namespace
            / dimension
            / f"v{POSITION_TILE_GROUP_CACHE_VERSION}"
            / f"step_{step}"
            / f"{origin_cx}_{origin_cz}_{tile_chunks}.done"
        )

    def _delete_position_tile_group_markers_for_region(self, rx: int, rz: int, step: int) -> None:
        if not self.cache_namespace:
            return
        dimension = self.dimension.replace("minecraft:", "").replace(":", "_")
        marker_dir = (
            MAP_CACHE
            / "position_tile_groups"
            / self.cache_namespace
            / dimension
            / f"v{POSITION_TILE_GROUP_CACHE_VERSION}"
            / f"step_{step}"
        )
        if not marker_dir.exists():
            return
        min_cx = rx * POSITION_REGION_CHUNKS
        min_cz = rz * POSITION_REGION_CHUNKS
        max_cx = min_cx + POSITION_REGION_CHUNKS
        max_cz = min_cz + POSITION_REGION_CHUNKS
        for marker in marker_dir.glob("*.done"):
            try:
                parts = marker.stem.split("_")
                if len(parts) < 3:
                    continue
                origin_cx = int(parts[0])
                origin_cz = int(parts[1])
                if min_cx <= origin_cx < max_cx and min_cz <= origin_cz < max_cz:
                    marker.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def _position_region_key(self, cx: int, cz: int, step: int) -> tuple[int, int, int]:
        return cx // POSITION_REGION_CHUNKS, cz // POSITION_REGION_CHUNKS, step

    def _position_region_lock(self, key: tuple[int, int, int]) -> threading.RLock:
        with self._position_region_locks_guard:
            lock = self._position_region_locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._position_region_locks[key] = lock
            return lock

    def _load_position_region_cache(self, key: tuple[int, int, int]) -> QImage | None:
        if key in self._position_region_cache:
            return self._position_region_cache[key]
        rx, rz, step = key
        path = self._position_region_cache_path(rx, rz, step)
        if path is None or not path.exists():
            self._position_region_cache[key] = None
            return None
        if not self._cache_mode_compatible(path, RENDER_MODE_TOP_VIEW, None):
            self._position_region_cache[key] = None
            return None
        started = perf_counter()
        image = QImage(str(path))
        tile_size = 16 // step
        expected = POSITION_REGION_CHUNKS * tile_size
        if image.isNull() or image.width() != expected or image.height() != expected:
            self._position_region_cache[key] = None
            return None
        touch_cache_file(path)
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        self._position_region_cache[key] = image
        diagnostics.record_stage("E. 加载可视区域缓存图片", perf_counter() - started)
        return image

    def _tile_from_position_region(self, cx: int, cz: int, step: int) -> QImage | None:
        key = self._position_region_key(cx, cz, step)
        with self._position_region_lock(key):
            atlas = self._load_position_region_cache(key)
            if atlas is None:
                return None
            rx, rz, _ = key
            tile_size = 16 // step
            x = (cx - rx * POSITION_REGION_CHUNKS) * tile_size
            y = (cz - rz * POSITION_REGION_CHUNKS) * tile_size
            tile = atlas.copy(x, y, tile_size, tile_size)
            if tile.isNull():
                return None
            return tile

    def _update_position_region_cache(self, cx: int, cz: int, step: int, image: QImage) -> None:
        if not self.cache_namespace:
            return
        key = self._position_region_key(cx, cz, step)
        wait_started = perf_counter()
        with self._position_region_lock(key):
            diagnostics.record_stage("H9 锁等待/队列等待", perf_counter() - wait_started)
            atlas = self._load_position_region_cache(key)
            tile_size = 16 // step
            expected = POSITION_REGION_CHUNKS * tile_size
            if atlas is None:
                atlas = QImage(expected, expected, QImage.Format.Format_RGBA8888)
                atlas.fill(QColor(0, 0, 0, 0))
                self._position_region_cache[key] = atlas
            rx, rz, _ = key
            offset_x = (cx - rx * POSITION_REGION_CHUNKS) * tile_size
            offset_y = (cz - rz * POSITION_REGION_CHUNKS) * tile_size
            source = image.convertToFormat(QImage.Format.Format_RGBA8888)
            if source.width() != tile_size or source.height() != tile_size:
                source = source.scaled(tile_size, tile_size)
            painter = QPainter(atlas)
            painter.drawImage(offset_x, offset_y, source)
            painter.end()
            self._dirty_position_regions.add(key)

    def _flush_position_region_cache(self) -> None:
        if not self.cache_write_enabled:
            return
        for key in list(self._dirty_position_regions):
            rx, rz, step = key
            path = self._position_region_cache_path(rx, rz, step)
            atlas = self._position_region_cache.get(key)
            if path is None or atlas is None:
                continue
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                started = perf_counter()
                atlas.save(str(path), "PNG")
                diagnostics.record_stage("H7 缓存文件写入", perf_counter() - started)
                started = perf_counter()
                register_cache_file(path)
                update_cache_entry_metadata(
                    path,
                    {
                        "render_mode": RENDER_MODE_TOP_VIEW,
                        "layer_y": None,
                        "cache_key_render_mode": RENDER_MODE_TOP_VIEW,
                        "cache_key_layer_y": None,
                    },
                )
                diagnostics.record_stage("H8 cache_index 写入", perf_counter() - started)
            except Exception:
                pass
        self._dirty_position_regions.clear()

    def _load_position_tile_cache(self, cx: int, cz: int, step: int) -> QImage | None:
        region_tile = self._tile_from_position_region(cx, cz, step)
        if region_tile is not None:
            return region_tile
        path = self._position_tile_cache_path(cx, cz, step)
        if path is None or not path.exists():
            return None
        if not self._cache_mode_compatible(path, RENDER_MODE_TOP_VIEW, None):
            return None
        image = QImage(str(path))
        if image.isNull():
            return None
        expected = 16 // step
        if image.width() != expected or image.height() != expected:
            return None
        touch_cache_file(path)
        image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        if self.cache_write_enabled:
            self._update_position_region_cache(cx, cz, step, image)
        return image

    def _save_position_tile_cache(self, cx: int, cz: int, step: int, image: QImage) -> None:
        if not self.cache_write_enabled:
            return
        if not self.cache_namespace:
            return
        try:
            self._update_position_region_cache(cx, cz, step, image)
        except Exception:
            pass

    def _load_top_surface_cache(self, cx: int, cz: int, content_hash: str) -> tuple[numpy.ndarray, numpy.ndarray] | None:
        cached = self._surface_cache.get((cx, cz))
        if cached is not None:
            return cached
        path = self._surface_cache_path(content_hash)
        if not path.exists():
            return None
        try:
            with path.open("rb") as handle:
                payload = pickle.load(handle)
            if payload.get("version") != TOP_SURFACE_CACHE_VERSION:
                return None
            if payload.get("content_hash") != content_hash:
                return None
            colors = payload["colors"]
            heights = payload["heights"]
            if colors.shape != (16, 16, 4) or heights.shape != (16, 16):
                return None
            self._surface_cache[(cx, cz)] = (colors, heights)
            touch_cache_file(path)
            return colors, heights
        except Exception:
            return None

    def render_chunk_layer_slice(self, cx: int, cz: int, step: int, target_y: int) -> QImage | None:
        diagnostics.set_counter("render_mode", RENDER_MODE_LAYER_SLICE)
        diagnostics.set_counter("layer_y", int(target_y))
        diagnostics.set_counter("layer_slice_enabled", True)
        diagnostics.set_counter("layer_slice_target_y", int(target_y))
        subchunks = self.subchunk_keys.get((cx, cz))
        if not subchunks:
            diagnostics.increment_counter("layer_slice_missing_subchunks")
            return None
        subchunk_y = self._floor_div(target_y, 16)
        local_y = target_y - subchunk_y * 16
        diagnostics.set_counter("layer_slice_subchunk_y", int(subchunk_y))
        diagnostics.set_counter("layer_slice_local_y", int(local_y))
        key = next((raw_key for cy, raw_key in subchunks if cy == subchunk_y), None)
        if key is None:
            diagnostics.increment_counter("layer_slice_missing_subchunks")
            return None
        try:
            data = self._get_subchunk_data(key)
            decoded_cy, storage_previews = self._parse_subchunk_palette_preview(data, subchunk_y)
            if decoded_cy != subchunk_y:
                diagnostics.increment_counter("layer_slice_missing_subchunks")
                return None
            storages = self._decode_storage_previews(storage_previews)
            image = self.render_layer_slice_subchunk(storages, step, target_y, local_y)
            if image is not None:
                diagnostics.increment_counter("layer_slice_tiles_rendered")
            return image
        except Exception:
            diagnostics.increment_counter("layer_slice_missing_subchunks")
            return None

    def render_layer_slice_subchunk(
        self,
        storages: list[tuple[numpy.ndarray, list[RawBlock]]],
        step: int,
        target_y: int,
        local_y: int,
    ) -> QImage | None:
        try:
            diagnostics.set_counter("layer_slice_h4_not_used", True)
            started = perf_counter()
            layer_blocks: list[tuple[numpy.ndarray, list[RawBlock], PaletteRenderTables]] = []
            for blocks, palette in storages:
                tables = self._palette_render_tables(palette)
                layer = self.extract_layer_indices_numpy(blocks, local_y)
                layer_blocks.append((layer, palette, tables))
            diagnostics.record_stage("layer_slice_indices_extract_time", perf_counter() - started)
            diagnostics.set_counter("layer_slice_numpy_used", True)
            return self._image_from_layer_blocks(layer_blocks, step, target_y)
        except Exception:
            diagnostics.set_counter("layer_slice_numpy_used", False)
            return None

    @staticmethod
    def extract_layer_indices_numpy(blocks: numpy.ndarray, local_y: int) -> numpy.ndarray:
        return blocks[:, int(local_y), :]

    def _image_from_layer_blocks(
        self,
        layer_blocks: list[tuple[numpy.ndarray, list[RawBlock], PaletteRenderTables]],
        step: int,
        target_y: int,
    ) -> QImage | None:
        started = perf_counter()
        colors = numpy.zeros((16, 16, 4), dtype=numpy.uint8)
        visible = numpy.zeros((16, 16), dtype=bool)
        for layer, palette, tables in layer_blocks:
            layer_visible = tables.is_visible[layer] & ~visible
            if not bool(layer_visible.any()):
                continue
            unique_indices = numpy.unique(layer[layer_visible])
            diagnostics.increment_counter("layer_slice_unique_palette_indices", int(unique_indices.size))
            for palette_index in unique_indices:
                mask = layer_visible & (layer == palette_index)
                if not bool(mask.any()):
                    continue
                started_color = perf_counter()
                colors[mask] = self._palette_color_for_index(
                    tables,
                    palette,
                    int(palette_index),
                    int(target_y),
                    "layer_slice",
                )
                diagnostics.record_stage("layer_slice_color_lazy_resolve_time", perf_counter() - started_color)
                visible[mask] = True
        diagnostics.record_stage("layer_slice_color_map_time", perf_counter() - started)
        if not bool(visible.any()):
            return None
        image = self._image_from_top_surface(colors, numpy.where(visible, target_y, -32768).astype(numpy.int16), step)
        return image

    @staticmethod
    def _floor_div(value: int, divisor: int) -> int:
        return int(value // divisor)

    def _save_top_surface_cache(self, cx: int, cz: int, content_hash: str, colors: numpy.ndarray, heights: numpy.ndarray) -> None:
        if not self.cache_write_enabled:
            return
        path = self._surface_cache_path(content_hash)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": TOP_SURFACE_CACHE_VERSION,
                "content_hash": content_hash,
                "colors": colors,
                "heights": heights,
            }
            started = perf_counter()
            with path.open("wb") as handle:
                pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)
            diagnostics.record_stage("H7 缓存文件写入", perf_counter() - started)
            started = perf_counter()
            register_cache_file(path)
            diagnostics.record_stage("H8 cache_index 写入", perf_counter() - started)
        except Exception:
            pass

    def _load_tile_cache(self, content_hash: str, step: int) -> QImage | None:
        path = self._tile_cache_path(content_hash, step)
        if not path.exists():
            return None
        image = QImage(str(path))
        if image.isNull():
            return None
        expected = 16 // step
        if image.width() != expected or image.height() != expected:
            return None
        touch_cache_file(path)
        return image.convertToFormat(QImage.Format.Format_RGBA8888)

    def _save_tile_cache(self, content_hash: str, step: int, image: QImage) -> None:
        if not self.cache_write_enabled:
            return
        path = self._tile_cache_path(content_hash, step)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            started = perf_counter()
            image.save(str(path), "PNG")
            diagnostics.record_stage("H7 缓存文件写入", perf_counter() - started)
            started = perf_counter()
            register_cache_file(path)
            diagnostics.record_stage("H8 cache_index 写入", perf_counter() - started)
        except Exception:
            pass

    def _parse_subchunk_palette_preview(self, data: bytes, key_cy: int) -> tuple[int, list[StoragePreview]]:
        if not data:
            return key_cy, []
        version = data[0]
        if version == 1:
            storage_count = 1
            offset = 1
            cy = key_cy
        elif version == 8:
            storage_count = data[1]
            offset = 2
            cy = key_cy
        elif version == 9:
            storage_count = data[1]
            cy = struct.unpack("b", data[2:3])[0]
            offset = 3
        else:
            raise ValueError(f"Unsupported raw subchunk version {version}")

        payload = data[offset:]
        previews: list[StoragePreview] = []
        for _ in range(storage_count):
            packed_payload, palette, payload = self._parse_storage_palette_preview(payload)
            previews.append(StoragePreview(packed_payload, palette))
        return cy, previews

    def _parse_storage_palette_preview(self, data: bytes) -> tuple[bytes, list[RawBlock], bytes]:
        if not data:
            raise ValueError("Empty block storage.")
        bits_per_value = data[0] >> 1
        values_per_word = 0 if bits_per_value <= 0 else 32 // bits_per_value
        if values_per_word <= 0:
            candidates = [0]
        else:
            ceil_words = -(-4096 // values_per_word)
            floor_words = 4096 // values_per_word
            candidates = list(dict.fromkeys([ceil_words, floor_words]))
        last_error: Exception | None = None
        for word_count in candidates:
            packed_size = 1 + 4 * word_count
            if bits_per_value <= 0:
                if len(data) < packed_size + 1:
                    continue
                palette_len = 1
                palette_data = data[packed_size:]
            elif len(data) < packed_size + 4:
                continue
            else:
                palette_len = struct.unpack("<I", data[packed_size : packed_size + 4])[0]
                palette_data = data[packed_size + 4 :]
            try:
                packed_payload = data[:packed_size]
                if palette_len < 0 or palette_len > 4096:
                    continue
                if palette_len:
                    read_context = ReadContext()
                    palette_tags = load_many(
                        palette_data,
                        compressed=False,
                        count=palette_len,
                        little_endian=True,
                        read_context=read_context,
                    )
                    remaining = palette_data[read_context.offset :]
                else:
                    palette_tags = []
                    remaining = palette_data
                palette = [self._raw_block_from_tag(tag.compound) for tag in palette_tags]
                if not palette:
                    palette = [RawBlock("minecraft:air", {})]
                return packed_payload, palette, remaining
            except Exception as exc:
                last_error = exc
                continue
        if last_error is not None:
            raise last_error
        raise ValueError("Block storage is shorter than expected.")

    def _decode_storage_previews(self, previews: list[StoragePreview]) -> list[tuple[numpy.ndarray, list[RawBlock]]]:
        storages: list[tuple[numpy.ndarray, list[RawBlock]]] = []
        for preview in previews:
            started = perf_counter()
            _, bits_per_value, blocks = self._decode_packed_array(preview.packed_payload)
            diagnostics.record_stage("h3_indices_numpy_create_time", perf_counter() - started)
            if bits_per_value <= 0 or blocks is None:
                blocks = numpy.zeros((16, 16, 16), dtype=numpy.uint32)
                diagnostics.increment_counter("h3_indices_numpy_created_count")
            else:
                diagnostics.increment_counter("h3_indices_numpy_created_count")
            if isinstance(blocks, numpy.ndarray):
                diagnostics.increment_counter("h3_indices_numpy_ready_count")
                diagnostics.set_counter("h3_indices_output_type", "numpy.ndarray")
                diagnostics.set_counter("h3_indices_output_dtype", str(blocks.dtype))
                diagnostics.set_counter("h3_indices_output_shape", "x".join(str(value) for value in blocks.shape))
            converted = blocks.astype(numpy.uint32, copy=False)
            if converted is blocks:
                diagnostics.increment_counter("h3_indices_numpy_view_count")
            else:
                diagnostics.increment_counter("h3_indices_numpy_copy_count")
            storages.append((converted, preview.palette))
        return storages

    @classmethod
    def _storage_preview_all_air(cls, storage: StoragePreview) -> bool:
        air_ids = {
            index
            for index, block in enumerate(storage.palette)
            if is_air_name(block.base_name) or is_air_name(block.namespaced_name)
        }
        if not air_ids:
            return False
        if len(air_ids) == len(storage.palette):
            return True
        return cls._packed_indices_all_in_ids(storage.packed_payload, air_ids)

    @classmethod
    def _storage_preview_all_invalid_for_map(cls, storage: StoragePreview) -> bool:
        invalid_ids = {
            index
            for index, block in enumerate(storage.palette)
            if not cls._block_has_map_color(block)
        }
        if not invalid_ids:
            return False
        if len(invalid_ids) == len(storage.palette):
            return True
        return cls._packed_indices_all_in_ids(storage.packed_payload, invalid_ids)

    @staticmethod
    def _packed_indices_all_in_ids(packed_payload: bytes, allowed_ids: set[int]) -> bool:
        if not packed_payload:
            return False
        bits_per_value = packed_payload[0] >> 1
        if bits_per_value <= 0:
            return 0 in allowed_ids
        if len(allowed_ids) != 1:
            return False
        allowed = next(iter(allowed_ids))
        values_per_word = 32 // bits_per_value
        if values_per_word <= 0:
            return False
        word_count = (len(packed_payload) - 1) // 4
        if word_count <= 0:
            return False
        words = numpy.frombuffer(packed_payload[1 : 1 + word_count * 4], dtype="<u4", count=word_count)
        pattern = 0
        mask = (1 << bits_per_value) - 1
        for index in range(values_per_word):
            pattern |= (allowed & mask) << (index * bits_per_value)
        if allowed == 0:
            return bool((words == 0).all())
        if word_count == 1:
            return int(words[0]) == pattern
        if not bool((words[:-1] == pattern).all()):
            return False
        last = int(words[-1])
        if last == pattern:
            return True
        decoded_values_before_last = (word_count - 1) * values_per_word
        remaining_values = max(0, min(values_per_word, 4096 - decoded_values_before_last))
        if remaining_values <= 0:
            return True
        valid_bits = remaining_values * bits_per_value
        valid_mask = (1 << valid_bits) - 1
        return (last & valid_mask) == (pattern & valid_mask)

    @classmethod
    def _storages_all_air(cls, storages: list[tuple[numpy.ndarray, list[RawBlock]]]) -> bool:
        for blocks, palette in storages:
            air_ids = numpy.array(
                [
                    index
                    for index, block in enumerate(palette)
                    if is_air_name(block.base_name) or is_air_name(block.namespaced_name)
                ],
                dtype=numpy.uint32,
            )
            if air_ids.size == 0 or not bool(numpy.isin(blocks, air_ids).all()):
                return False
        return True

    @classmethod
    def _storages_all_invalid_for_map(cls, storages: list[tuple[numpy.ndarray, list[RawBlock]]]) -> bool:
        for blocks, palette in storages:
            invalid_ids = numpy.array(
                [index for index, block in enumerate(palette) if not cls._block_has_map_color(block)],
                dtype=numpy.uint32,
            )
            if invalid_ids.size == 0 or not bool(numpy.isin(blocks, invalid_ids).all()):
                return False
        return True

    @staticmethod
    def _block_has_map_color(block: RawBlock) -> bool:
        key = block.base_name
        if is_air_name(key) or is_air_name(block.namespaced_name):
            return False
        return key not in {
            "cave_air",
            "void_air",
            "structure_void",
            "reserved6",
            "client_request_placeholder_block",
            "invisible_bedrock",
        }

    def _decode_subchunk(self, data: bytes, key_cy: int) -> tuple[int, list[tuple[numpy.ndarray, list[RawBlock]]]]:
        if not data:
            return key_cy, []
        version = data[0]
        if version == 1:
            storage_count = 1
            offset = 1
            cy = key_cy
        elif version == 8:
            storage_count = data[1]
            offset = 2
            cy = key_cy
        elif version == 9:
            storage_count = data[1]
            cy = struct.unpack("b", data[2:3])[0]
            offset = 3
        else:
            # Legacy array formats are not used by current Bedrock worlds handled here.
            raise ValueError(f"Unsupported raw subchunk version {version}")

        storages = []
        payload = data[offset:]
        for _ in range(storage_count):
            blocks, palette, payload = self._load_palette_blocks(payload)
            storages.append((blocks, palette))
        return cy, storages

    def _load_palette_blocks(self, data: bytes) -> tuple[numpy.ndarray, list[RawBlock], bytes]:
        data, bits_per_value, blocks = self._decode_packed_array(data)
        if bits_per_value == 0 or blocks is None:
            blocks = numpy.zeros((16, 16, 16), dtype=numpy.uint32)
            palette_len = 1
        else:
            palette_len, data = struct.unpack("<I", data[:4])[0], data[4:]

        if palette_len:
            read_context = ReadContext()
            palette_tags = load_many(
                data,
                compressed=False,
                count=palette_len,
                little_endian=True,
                read_context=read_context,
            )
            data = data[read_context.offset :]
        else:
            palette_tags = []
        palette = [self._raw_block_from_tag(tag.compound) for tag in palette_tags]
        if not palette:
            palette = [RawBlock("minecraft:air", {})]
        return blocks.astype(numpy.uint32, copy=False), palette, data

    @staticmethod
    def _raw_block_from_tag(tag: CompoundTag) -> RawBlock:
        name = tag.get_string("name").py_str
        if "states" in tag:
            properties = tag.get_compound("states", CompoundTag()).py_dict
        else:
            properties = {"block_data": IntTag(tag.get_short("val").py_int if "val" in tag else 0)}
        return RawBlock(name, properties)

    @staticmethod
    def _decode_packed_array(data: bytes) -> tuple[bytes, int, numpy.ndarray | None]:
        bits_per_value = data[0] >> 1
        data = data[1:]
        if bits_per_value <= 0:
            return data, bits_per_value, None
        values_per_word = 32 // bits_per_value
        expected_word_count = -(-4096 // values_per_word)
        available_word_count = len(data) // 4
        word_count = min(expected_word_count, available_word_count)
        payload_size = 4 * word_count
        if word_count <= 0 or len(data) < payload_size:
            raise ValueError("Packed block array is shorter than expected.")
        words = numpy.frombuffer(data[:payload_size], dtype="<u4", count=word_count)
        decoded_values = min(4096, word_count * values_per_word)
        indices = numpy.arange(decoded_values, dtype=numpy.uint32)
        shifts = (indices % values_per_word) * bits_per_value
        values = (words[indices // values_per_word] >> shifts) & ((1 << bits_per_value) - 1)
        if decoded_values < 4096:
            values = numpy.pad(values, (0, 4096 - decoded_values), mode="constant")
        # Bedrock stores palette indices in x, z, y order. The renderer uses
        # x, y, z so top-surface searches can scan the y axis directly.
        arr = values.reshape((16, 16, 16)).swapaxes(1, 2)
        return data[4 * word_count :], bits_per_value, arr
