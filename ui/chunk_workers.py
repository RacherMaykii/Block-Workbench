from __future__ import annotations

from PySide6.QtCore import QObject, Signal, Slot
from PySide6.QtGui import QImage

from core import chunk_package
from core.bedrock_db import delete_chunk_records
from core.raw_bedrock_renderer import RawBedrockRenderer
from core.session import WorldSession


class ChunkCopyWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        session: WorldSession,
        dimension: str,
        chunks: set[tuple[int, int]],
        name: str,
        render_step: int,
        thumbnail_image: QImage | None = None,
    ) -> None:
        super().__init__()
        self.session = session
        self.dimension = dimension
        self.chunks = set(chunks)
        self.name = name
        self.render_step = render_step
        self.thumbnail_image = thumbnail_image

    @Slot()
    def run(self) -> None:
        try:
            world_path = self.session.ensure_level_open()

            def report(done: int, total: int, message: str) -> None:
                percent = int(done / max(1, total) * 100)
                self.progress.emit(percent, message)

            package = chunk_package.export_package(
                world_path,
                self.dimension,
                self.chunks,
                self.name,
                self.render_step,
                progress=report,
                thumbnail_image=self.thumbnail_image,
            )
            self.progress.emit(100, "复制完成")
            self.finished.emit(package)
        except Exception as exc:
            self.failed.emit(str(exc))

class ChunkPasteWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(object, object)
    failed = Signal(str)

    def __init__(
        self,
        session: WorldSession,
        dimension: str,
        package: chunk_package.ChunkPackage,
        anchor: tuple[int, int],
        render_step: int,
        include_biomes: bool,
        include_block_entities: bool,
        include_entities: bool,
    ) -> None:
        super().__init__()
        self.session = session
        self.dimension = dimension
        self.package = package
        self.anchor = anchor
        self.render_step = render_step
        self.include_biomes = include_biomes
        self.include_block_entities = include_block_entities
        self.include_entities = include_entities

    @Slot()
    def run(self) -> None:
        try:
            world_path = self.session.ensure_level_open()

            def report(done: int, total: int, message: str) -> None:
                percent = int(done / max(1, total) * 80)
                self.progress.emit(percent, message)

            changed = chunk_package.paste_package(
                world_path,
                self.dimension,
                self.package,
                self.anchor,
                include_biomes=self.include_biomes,
                include_block_entities=self.include_block_entities,
                include_entities=self.include_entities,
                progress=report,
            )
            rendered = []
            raw_renderer = RawBedrockRenderer.from_world_path(world_path, self.dimension, cache_write_enabled=False)
            try:
                total = max(1, len(changed))
                for index, (cx, cz) in enumerate(changed, 1):
                    self.progress.emit(80 + int(index / total * 20), f"正在刷新预览 {index}/{len(changed)}")
                    image = raw_renderer.render_chunk_top_first(cx, cz, self.render_step)
                    if image is not None:
                        rendered.append((cx, cz, image))
            finally:
                raw_renderer.close()
            self.progress.emit(100, "粘贴完成")
            self.finished.emit(changed, rendered)
        except Exception as exc:
            self.failed.emit(str(exc))

class ChunkDeleteWorker(QObject):
    progress = Signal(int, str)
    finished = Signal(int, object)
    failed = Signal(str)

    def __init__(self, session: WorldSession, dimension: str, chunks: list[tuple[int, int]]) -> None:
        super().__init__()
        self.session = session
        self.dimension = dimension
        self.chunks = list(chunks)

    @Slot()
    def run(self) -> None:
        try:
            world_path = self.session.ensure_level_open()
            self.progress.emit(10, f"正在删除 {len(self.chunks)} 个区块")
            deleted = delete_chunk_records(world_path, self.dimension, self.chunks)
            self.progress.emit(100, "删除完成")
            self.finished.emit(deleted, self.chunks)
        except Exception as exc:
            self.failed.emit(str(exc))
