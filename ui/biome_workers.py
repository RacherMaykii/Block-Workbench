from __future__ import annotations

from array import array
from time import perf_counter

from PySide6.QtCore import QObject, Signal, Slot

from core import biome_editor
from core import diagnostics
from core.cache_manager import db_fingerprint, stable_world_namespace
from core.bedrock_db import build_snapshot, can_reuse_snapshot, snapshot_metadata
from core.constants import BIOME_CACHE
from core.leveldb_backend import backend_name
from core.session import WorldSession


class BiomeLoadWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        session: WorldSession,
        dimension: str,
        render_step: int,
        include_background: bool,
        terrain_cache_namespace: str | None = None,
    ) -> None:
        super().__init__()
        self.session = session
        self.dimension = dimension
        self.render_step = render_step
        self.include_background = include_background
        self.terrain_cache_namespace = terrain_cache_namespace

    @Slot()
    def run(self) -> None:
        try:
            diagnostics.reset_run("生物群系加载")
            world_path = self.session.ensure_level_open()
            original_path = self.session.info.original_path if self.session.info else None
            diagnostics.log_settings(
                {
                    "biome_render_step": self.render_step,
                    "include_chunk_background": self.include_background,
                    "backend_name": backend_name(),
                    "biome_cache_root": BIOME_CACHE,
                    "command": f"load biome preview -> {world_path}",
                }
            )
            snapshot_started = perf_counter()
            snapshot_namespace = self.terrain_cache_namespace or stable_world_namespace(world_path, original_path, "balanced")
            snapshot_db_fingerprint = db_fingerprint(world_path, "balanced")
            if can_reuse_snapshot(
                self.dimension,
                world_path=world_path,
                original_path=original_path,
                world_namespace=snapshot_namespace,
                db_fingerprint=snapshot_db_fingerprint,
            ):
                snapshot_meta = snapshot_metadata() or {}
                diagnostics.log(
                    "biome_snapshot_reused: "
                    f"chunks={snapshot_meta.get('chunks')}, records={snapshot_meta.get('records')}, shards={snapshot_meta.get('shards')}"
                )
            else:
                snapshot_meta = build_snapshot(
                    world_path,
                    self.dimension,
                    progress=lambda percent, message: self.progress.emit(int(percent * 0.25), message),
                    original_path=original_path,
                    world_namespace=snapshot_namespace,
                    db_fingerprint=snapshot_db_fingerprint,
                )
                diagnostics.log(
                    "biome_snapshot_built: "
                    f"chunks={snapshot_meta.get('chunks')}, records={snapshot_meta.get('records')}, shards={snapshot_meta.get('shards')}"
                )
            diagnostics.record_stage("biome_snapshot_reuse_time", perf_counter() - snapshot_started)
            result = biome_editor.load_biome_preview(
                world_path,
                original_path,
                self.dimension,
                self.render_step,
                include_background=self.include_background,
                terrain_cache_namespace=self.terrain_cache_namespace,
                progress=lambda percent, message: self.progress.emit(percent, message),
            )
            diagnostics.log_summary()
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc))

class BiomeDraftSaveWorker(QObject):
    finished = Signal(int, int, bool, str)
    failed = Signal(str, int, bool, str)

    def __init__(
        self,
        namespace: str,
        dimension: str,
        step: int,
        fingerprint: str,
        width: int,
        height: int,
        original_pixels: array,
        current_pixels: array,
        revision: int,
        quiet: bool,
    ) -> None:
        super().__init__()
        self.namespace = namespace
        self.dimension = dimension
        self.step = step
        self.fingerprint = fingerprint
        self.width = width
        self.height = height
        self.original_pixels = original_pixels
        self.current_pixels = current_pixels
        self.revision = revision
        self.quiet = quiet

    @Slot()
    def run(self) -> None:
        try:
            count = biome_editor.save_biome_draft(
                self.namespace,
                self.dimension,
                self.step,
                self.fingerprint,
                self.width,
                self.height,
                self.original_pixels,
                self.current_pixels,
            )
            self.finished.emit(count, self.revision, self.quiet, self.namespace)
        except Exception as exc:
            self.failed.emit(str(exc), self.revision, self.quiet, self.namespace)

class BiomeApplyWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(int, int, object)
    failed = Signal(str)

    def __init__(self, session: WorldSession, dimension: str, result: object) -> None:
        super().__init__()
        self.session = session
        self.dimension = dimension
        self.result = result

    @Slot()
    def run(self) -> None:
        try:
            world_path = self.session.ensure_level_open()
            diagnostics.log(f"命令: apply biome changes -> {world_path}")
            written, skipped, changed = biome_editor.apply_biome_changes(
                world_path,
                self.dimension,
                self.result,
                progress=lambda percent, message: self.progress.emit(percent, message),
            )
            self.finished.emit(written, skipped, changed)
        except Exception as exc:
            self.failed.emit(str(exc))
