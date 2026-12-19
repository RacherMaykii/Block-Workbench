from __future__ import annotations

import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from time import perf_counter

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtGui import QColor, QImage, QPainter

from core import diagnostics
from core.cache_manager import (
    cache_debug_snapshot,
    cache_index_entry_count,
    cached_region_tile_count,
    db_fingerprint,
    last_db_fingerprint,
    legacy_world_namespaces,
    save_db_fingerprint,
    stable_world_namespace,
)
from core.bedrock_db import build_snapshot
from core.leveldb_backend import backend_name
from core.raw_bedrock_renderer import RawBedrockRenderer
from core.session import WorldSession


class OpenWorldWorker(QObject):
    progress = Signal(int, str)
    worldReady = Signal(object, str, object, tuple)
    tileReady = Signal(int, int, object)
    regionTileReady = Signal(int, int, int, object)
    finished = Signal(object, str, object, tuple, bool)
    failed = Signal(str)

    def __init__(
        self,
        world_path: Path | None = None,
        recover: bool = False,
        render_step: int = 4,
        cache_write_enabled: bool = True,
        safe_operation_mode: bool = True,
        chunk_read_mode: str = "balanced",
        worker_count: int = 0,
    ) -> None:
        super().__init__()
        self.world_path = world_path
        self.recover = recover
        self.render_step = render_step
        self.cache_write_enabled = cache_write_enabled
        self.safe_operation_mode = safe_operation_mode
        self.chunk_read_mode = chunk_read_mode
        self.configured_worker_count = worker_count
        self.cache_namespace: str | None = None
        self.db_fingerprint: str | None = None
        self.cache_maybe_stale = False
        self.session = WorldSession()
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    def worker_count(self) -> int:
        configured = int(self.configured_worker_count or 0)
        if configured > 0:
            return max(1, min(configured, os.cpu_count() or configured))
        return max(1, min(8, os.cpu_count() or 4))

    @Slot()
    def run(self) -> None:
        raw_renderer: RawBedrockRenderer | None = None
        try:
            diagnostics.reset_run("区块地图加载")
            diagnostics.log_settings(
                {
                    "render_step": self.render_step,
                    "cache_write_enabled": self.cache_write_enabled,
                    "safe_operation_mode": self.safe_operation_mode,
                    "chunk_read_mode": self.chunk_read_mode,
                    "backend_name": backend_name(),
                    "worker_count": self.worker_count(),
                    "recover": self.recover,
                }
            )
            self.progress.emit(0, "正在复制并打开存档" if self.safe_operation_mode else "正在直接打开存档")
            started = perf_counter()
            if self.recover:
                _, dimension = self.session.recover()
            else:
                if self.world_path is None:
                    raise RuntimeError("No world path was provided.")
                if self.safe_operation_mode:
                    _, dimension = self.session.open_world_copy(self.world_path)
                else:
                    _, dimension = self.session.open_world_direct(self.world_path)
            diagnostics.log_stage("A. 打开/检查世界目录", perf_counter() - started, f"dimension={dimension}")
            if not self.session.info:
                raise RuntimeError("No world session was created.")

            started = perf_counter()
            canonical_namespace = stable_world_namespace(
                self.session.info.world_path,
                self.session.info.original_path,
                self.chunk_read_mode,
            )
            self.cache_namespace = canonical_namespace
            legacy_namespaces = legacy_world_namespaces(self.session.info.world_path, self.session.info.original_path)
            namespace_candidates = [canonical_namespace] + [ns for ns in legacy_namespaces if ns != canonical_namespace]
            namespace_tile_counts = {
                namespace: cached_region_tile_count(namespace, dimension, self.render_step)
                for namespace in namespace_candidates
            }
            if namespace_tile_counts.get(canonical_namespace, 0) == 0:
                fallback_namespace = max(namespace_tile_counts, key=lambda item: namespace_tile_counts.get(item, 0))
                if namespace_tile_counts.get(fallback_namespace, 0) > 0:
                    self.cache_namespace = fallback_namespace
            self.db_fingerprint = db_fingerprint(self.session.info.world_path, self.chunk_read_mode)
            previous_db_fingerprint = last_db_fingerprint(self.cache_namespace)
            db_changed = bool(previous_db_fingerprint and previous_db_fingerprint != self.db_fingerprint)
            self.cache_maybe_stale = db_changed
            diagnostics.set_world_context(
                stable_world_namespace=self.cache_namespace,
                current_db_fingerprint=self.db_fingerprint,
                last_db_fingerprint=previous_db_fingerprint,
                db_fingerprint_changed=db_changed,
                cache_maybe_stale=db_changed,
                dimension=dimension,
                safe_operation_mode=self.safe_operation_mode,
            )
            diagnostics.log_stage(
                "B. 计算 db fingerprint",
                perf_counter() - started,
                f"stable_world_namespace={self.cache_namespace}, current_db_fingerprint={self.db_fingerprint}",
            )
            diagnostics.log(f"canonical_world_namespace: {canonical_namespace}")
            diagnostics.log(f"namespace_tile_counts_for_current_world: {namespace_tile_counts}")
            if self.cache_namespace != canonical_namespace:
                diagnostics.log(
                    "cache_namespace_fallback: "
                    f"{canonical_namespace} -> {self.cache_namespace} "
                    f"({namespace_tile_counts.get(self.cache_namespace, 0)} cached tiles)"
                )
            diagnostics.log(f"stable_world_namespace: {self.cache_namespace}")
            diagnostics.log(f"current_db_fingerprint: {self.db_fingerprint}")
            diagnostics.log(f"last_db_fingerprint: {previous_db_fingerprint or 'None'}")
            diagnostics.log(f"db_fingerprint_changed: {db_changed}")
            diagnostics.log(f"cache_maybe_stale: {db_changed}")
            diagnostics.log(f"命令: rebuild snapshot -> {self.session.info.world_path / 'db'}")

            def snapshot_progress(percent: int, message: str) -> None:
                self.progress.emit(percent, message)

            started = perf_counter()
            snapshot_meta = build_snapshot(
                self.session.info.world_path,
                dimension,
                progress=snapshot_progress,
                original_path=self.session.info.original_path,
                world_namespace=self.cache_namespace,
                db_fingerprint=self.db_fingerprint,
            )
            diagnostics.log_stage(
                "S. 重建 session snapshot",
                perf_counter() - started,
                f"chunks={snapshot_meta.get('chunks')}, records={snapshot_meta.get('records')}, shards={snapshot_meta.get('shards')}",
            )

            started = perf_counter()
            cache_entries = cache_index_entry_count()
            diagnostics.log_stage("C. 读取 cache_index", perf_counter() - started, f"entries={cache_entries}")

            started = perf_counter()
            cached_tiles = cached_region_tile_count(self.cache_namespace, dimension, self.render_step)
            diagnostics.log_stage("D. 枚举 cached tiles", perf_counter() - started, f"region_tiles={cached_tiles}")
            snapshot = cache_debug_snapshot(self.cache_namespace, dimension, self.render_step)
            diagnostics.log(f"当前 namespace: {self.cache_namespace}")
            diagnostics.log(f"cache_index 中已有 namespace 列表和数量: {snapshot['namespaces']}")
            diagnostics.log(f"tile_namespace_counts: {snapshot['tile_namespace_counts']}")
            diagnostics.log(f"chunk_namespace_counts: {snapshot['chunk_namespace_counts']}")
            diagnostics.log(f"当前 dimension: {dimension}")
            diagnostics.log(f"cache_index 中已有 dimension 列表和数量: {snapshot['dimensions']}")
            diagnostics.log(f"当前 render_step: {self.render_step}")
            diagnostics.log(f"cache_index 中已有 render_step 列表和数量: {snapshot['render_steps']}")
            diagnostics.log(f"cache root 路径: {snapshot['cache_root']}")
            diagnostics.log(f"expected tile dir 路径: {snapshot['expected_tile_dir']}")
            diagnostics.log(f"expected tile dir 是否存在: {snapshot['expected_tile_dir_exists']}")
            diagnostics.log(f"tile 文件数量: {snapshot['tile_file_count']}")
            diagnostics.log(f"cache_index entries 数量: {snapshot['cache_index_entries']}")
            diagnostics.log(f"cache_index 实际存在 entries 数量: {snapshot['cache_index_existing_entries']}")
            diagnostics.log(f"cache_index 文件缺失 entries 数量: {snapshot['cache_index_missing_entries']}")
            diagnostics.log(f"chunk cache entries 数量: {snapshot['chunk_cache_entries']}")
            diagnostics.log(f"tile cache entries 数量: {snapshot['tile_cache_entries']}")

            raw_renderer = RawBedrockRenderer.from_world_path(
                self.session.info.world_path,
                dimension,
                cache_write_enabled=self.cache_write_enabled,
                cache_namespace=self.cache_namespace,
            )
            coords = sorted(raw_renderer.chunk_coords())
            if not coords:
                self.worldReady.emit(self.session, dimension, coords, (0, 0, 0, 0))
                self.finished.emit(self.session, dimension, coords, (0, 0, 0, 0), self.cancelled)
                return

            bounds = (
                min(cx for cx, _ in coords),
                min(cz for _, cz in coords),
                max(cx for cx, _ in coords),
                max(cz for _, cz in coords),
            )
            self.worldReady.emit(self.session, dimension, coords, bounds)
            QThread.msleep(50)
            self._render_tiles(raw_renderer, coords, cache_maybe_stale=self.cache_maybe_stale)
            raw_renderer.close()
            raw_renderer = None
            counters = diagnostics.counter_snapshot()
            decoded_chunks = max(1, int(counters.get("rebuilt_chunks", 0)))
            diagnostics.log(
                "avg_subchunks_decoded_per_chunk: "
                f"{int(counters.get('subchunks_decoded', 0)) / decoded_chunks:.4f}"
            )
            diagnostics.log(
                "avg_subchunks_block_decoded_per_chunk: "
                f"{int(counters.get('subchunks_block_indices_decoded', 0)) / decoded_chunks:.4f}"
            )
            # A cancelled pass has not validated all tiles against this database.
            if not self.cancelled:
                save_db_fingerprint(self.cache_namespace, self.db_fingerprint)
            self.finished.emit(self.session, dimension, coords, bounds, self.cancelled)
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            if raw_renderer is not None:
                raw_renderer.close()

    def _render_tiles(self, raw_renderer: RawBedrockRenderer, coords: list[tuple[int, int]], cache_maybe_stale: bool = False) -> None:
        total = len(coords)
        max_workers = self.worker_count()
        tile_size_chunks = 16
        started = perf_counter()
        grouped: dict[tuple[int, int], list[tuple[int, int]]] = {}
        for cx, cz in coords:
            grouped.setdefault((cx // tile_size_chunks, cz // tile_size_chunks), []).append((cx, cz))
        tile_items = sorted(grouped.items())
        diagnostics.record_stage("H1 tile 准备/分组", perf_counter() - started)
        diagnostics.increment_counter("chunks_total", total)
        diagnostics.increment_counter("tiles_total", len(tile_items))
        diagnostics.increment_counter("avg_chunks_per_tile", int(total / max(1, len(tile_items))))
        diagnostics.log(f"avg_chunks_per_tile: {total / max(1, len(tile_items)):.4f}")
        world_size_level = self._world_size_level(total)
        estimated_cache_hits = sum(
            1
            for (tile_x, tile_z), _tile_coords in tile_items
            if raw_renderer.cached_tile_group_image(tile_x * tile_size_chunks, tile_z * tile_size_chunks, tile_size_chunks, self.render_step) is not None
        )
        estimated_cache_misses = max(0, len(tile_items) - estimated_cache_hits)
        if estimated_cache_misses == 0:
            plan_mode = "cache_only"
            plan_reason = "all_tile_groups_have_cache"
        elif estimated_cache_hits:
            plan_mode = "partial_rebuild"
            plan_reason = "some_tile_groups_missing_or_dirty"
        else:
            plan_mode = "full_rebuild"
            plan_reason = "no_tile_group_cache_available"
        diagnostics.set_counter("world_size_chunks_total", total)
        diagnostics.set_counter("world_size_tiles_total", len(tile_items))
        diagnostics.set_counter("world_size_avg_chunks_per_tile", round(total / max(1, len(tile_items)), 4))
        diagnostics.set_counter("world_size_level", world_size_level)
        diagnostics.set_counter("render_plan_mode", plan_mode)
        diagnostics.set_counter("render_plan_reason", plan_reason)
        diagnostics.set_counter("render_order_mode", "cache_first")
        diagnostics.set_counter("estimated_tiles_to_rebuild", estimated_cache_misses)
        diagnostics.set_counter("estimated_chunks_to_rebuild", sum(len(coords) for _tile_id, coords in tile_items) if estimated_cache_misses else 0)
        diagnostics.set_counter("estimated_cache_hit_tiles", estimated_cache_hits)
        diagnostics.set_counter("estimated_cache_miss_tiles", estimated_cache_misses)
        diagnostics.set_counter("expected_slow_first_render", plan_mode == "full_rebuild" and total >= 30000)
        diagnostics.set_counter("expected_fast_cache_load", plan_mode == "cache_only")

        def render_one(item: tuple[tuple[int, int], list[tuple[int, int]]]):
            tile_id, tile_coords = item
            return self._render_tile_group(raw_renderer, tile_id, tile_coords, tile_size_chunks, cache_maybe_stale)

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            next_index = 0
            completed = 0
            active = set()
            window = max_workers * 4
            while next_index < len(tile_items) and len(active) < window:
                active.add(pool.submit(render_one, tile_items[next_index]))
                next_index += 1

            while active:
                if self.cancelled:
                    for queued in active:
                        queued.cancel()
                    break
                done, active = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    completed += 1
                    while next_index < len(tile_items) and len(active) < window:
                        active.add(pool.submit(render_one, tile_items[next_index]))
                        next_index += 1
                    cx, cz, image = future.result()
                    if image is not None:
                        self.regionTileReady.emit(cx, cz, tile_size_chunks, image)
                    if completed == 1 or completed % 10 == 0 or completed == len(tile_items):
                        self.progress.emit(
                            int(completed / max(1, len(tile_items)) * 100),
                            f"正在生成地图 tile {completed}/{len(tile_items)} ({max_workers} 线程)",
                        )

    def _render_tile_group(
        self,
        raw_renderer: RawBedrockRenderer,
        tile_id: tuple[int, int],
        coords: list[tuple[int, int]],
        tile_size_chunks: int,
        cache_maybe_stale: bool = False,
    ) -> tuple[int, int, QImage | None]:
        tile_x, tile_z = tile_id
        origin_cx = tile_x * tile_size_chunks
        origin_cz = tile_z * tile_size_chunks
        chunk_pixels = 16 // self.render_step

        started = perf_counter()
        cached_tile = raw_renderer.cached_tile_group_image(origin_cx, origin_cz, tile_size_chunks, self.render_step)
        diagnostics.record_stage("G. 判断 dirty/missing tiles", perf_counter() - started)
        dirty_reason = "cache_file_missing"
        current_tile_fingerprint: str | None = None
        if cached_tile is not None:
            diagnostics.increment_counter("cache_hit_tiles_initial")
            if self._looks_like_sparse_position_cache(cached_tile, len(coords), chunk_pixels):
                diagnostics.increment_counter("invalid_sparse_position_tiles")
                diagnostics.add_reason("sparse_position_region", len(coords))
                raw_renderer.invalidate_position_region(origin_cx, origin_cz, self.render_step)
                dirty_reason = "sparse_position_region"
            elif self._tile_group_has_missing_expected_chunks(cached_tile, origin_cx, origin_cz, coords, chunk_pixels):
                diagnostics.increment_counter("invalid_sparse_position_tiles")
                diagnostics.add_reason("incomplete_position_region", len(coords))
                raw_renderer.invalidate_position_region(origin_cx, origin_cz, self.render_step)
                dirty_reason = "incomplete_position_region"
            else:
                if not cache_maybe_stale:
                    if not raw_renderer.cached_tile_group_fingerprint(origin_cx, origin_cz, tile_size_chunks, self.render_step):
                        started = perf_counter()
                        current_tile_fingerprint = raw_renderer.tile_fingerprint(coords)
                        diagnostics.record_stage("tile_fingerprint_check_existing_cache", perf_counter() - started)
                        diagnostics.increment_counter("tile_fingerprint_missing")
                        raw_renderer.mark_position_tile_group_cached(
                            origin_cx,
                            origin_cz,
                            tile_size_chunks,
                            self.render_step,
                            current_tile_fingerprint,
                        )
                    diagnostics.increment_counter("cache_hit_tiles")
                    diagnostics.increment_counter("top_view_cache_hit_tiles")
                    diagnostics.increment_counter("cache_hit_tiles_after_validation")
                    diagnostics.increment_counter("cache_hit_chunks", len(coords))
                    return origin_cx, origin_cz, cached_tile
                started = perf_counter()
                diagnostics.increment_counter("tiles_checked_for_fingerprint")
                current_tile_fingerprint = raw_renderer.tile_fingerprint(coords)
                cached_tile_fingerprint = raw_renderer.cached_tile_group_fingerprint(
                    origin_cx,
                    origin_cz,
                    tile_size_chunks,
                    self.render_step,
                )
                diagnostics.record_stage("tile_fingerprint_check_existing_cache", perf_counter() - started)
                if not cached_tile_fingerprint:
                    diagnostics.increment_counter("tile_fingerprint_missing")
                    dirty_reason = "fingerprint_missing"
                elif cached_tile_fingerprint == current_tile_fingerprint:
                    diagnostics.increment_counter("tile_fingerprint_unchanged")
                    diagnostics.increment_counter("cache_hit_tiles")
                    diagnostics.increment_counter("top_view_cache_hit_tiles")
                    diagnostics.increment_counter("cache_hit_tiles_after_validation")
                    diagnostics.increment_counter("cache_hit_chunks", len(coords))
                    diagnostics.increment_counter("db_changed_but_cache_reused")
                    diagnostics.add_reason("db_changed_but_cache_reused")
                    return origin_cx, origin_cz, cached_tile
                else:
                    diagnostics.increment_counter("tile_fingerprint_changed")
                    diagnostics.add_reason("fingerprint_changed", len(coords))
                    dirty_reason = "fingerprint_changed"

        tile_image = QImage(tile_size_chunks * chunk_pixels, tile_size_chunks * chunk_pixels, QImage.Format.Format_RGBA8888)
        tile_image.fill(QColor(0, 0, 0, 0))
        images: dict[tuple[int, int], QImage] = {}
        diagnostics.increment_counter("cache_miss_tiles")
        diagnostics.increment_counter("top_view_cache_miss_tiles")
        diagnostics.increment_counter("dirty_tiles")
        diagnostics.increment_counter("missing_tiles")
        diagnostics.increment_counter("tiles_to_rebuild")
        diagnostics.increment_counter("chunks_to_rebuild", len(coords))
        diagnostics.increment_counter("chunks_covered_by_missing_tiles", len(coords))
        diagnostics.increment_counter(f"tile_dirty_reason.{dirty_reason}")
        if dirty_reason == "cache_file_missing":
            diagnostics.add_reason("cache_file_missing", len(coords))
        rebuild_started = perf_counter()
        started = perf_counter()
        raw_renderer.clear_position_tile_group_area(origin_cx, origin_cz, tile_size_chunks, self.render_step)
        diagnostics.record_stage("H1 tile 准备/分组", perf_counter() - started)
        for cx, cz in coords:
            image = raw_renderer.render_chunk_top_first(cx, cz, self.render_step)
            if image is not None:
                images[(cx, cz)] = image

        diagnostics.increment_counter("rebuilt_chunks", len(images))
        started = perf_counter()
        painter = QPainter(tile_image)
        for (cx, cz), image in images.items():
            x = (cx - origin_cx) * chunk_pixels
            y = (cz - origin_cz) * chunk_pixels
            if image.width() != chunk_pixels or image.height() != chunk_pixels:
                image = image.scaled(chunk_pixels, chunk_pixels)
            painter.drawImage(x, y, image)
        painter.end()
        diagnostics.record_stage("H6 tile 图像合成", perf_counter() - started)
        if current_tile_fingerprint is None:
            started = perf_counter()
            current_tile_fingerprint = raw_renderer.tile_fingerprint(coords)
            diagnostics.record_stage("tile_fingerprint_compute_for_cache", perf_counter() - started)
        raw_renderer.mark_position_tile_group_cached(
            origin_cx,
            origin_cz,
            tile_size_chunks,
            self.render_step,
            current_tile_fingerprint,
        )
        diagnostics.record_stage("H. 重建 missing/dirty tiles", perf_counter() - rebuild_started)
        return origin_cx, origin_cz, tile_image

    @staticmethod
    def _looks_like_sparse_position_cache(image: QImage, chunk_count: int, chunk_pixels: int) -> bool:
        if chunk_pixels <= 1 or image.isNull():
            return False
        nontransparent = 0
        threshold = max(chunk_count * 2, 1)
        for y in range(image.height()):
            for x in range(image.width()):
                if image.pixelColor(x, y).alpha() > 0:
                    nontransparent += 1
                    if nontransparent > threshold:
                        return False
        return nontransparent > 0

    @staticmethod
    def _tile_group_has_missing_expected_chunks(
        image: QImage,
        origin_cx: int,
        origin_cz: int,
        coords: list[tuple[int, int]],
        chunk_pixels: int,
    ) -> bool:
        if image.isNull() or chunk_pixels <= 0:
            return True
        width = image.width()
        height = image.height()
        for cx, cz in coords:
            start_x = (cx - origin_cx) * chunk_pixels
            start_y = (cz - origin_cz) * chunk_pixels
            if start_x < 0 or start_y < 0 or start_x + chunk_pixels > width or start_y + chunk_pixels > height:
                return True
            opaque_found = False
            for py in range(start_y, start_y + chunk_pixels):
                for px in range(start_x, start_x + chunk_pixels):
                    if image.pixelColor(px, py).alpha() > 0:
                        opaque_found = True
                        break
                if opaque_found:
                    break
            if not opaque_found:
                return True
        return False

    @staticmethod
    def _world_size_level(chunks_total: int) -> str:
        if chunks_total < 5000:
            return "small"
        if chunks_total < 30000:
            return "medium"
        if chunks_total < 100000:
            return "large"
        return "huge"
