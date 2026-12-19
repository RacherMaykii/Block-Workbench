from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt, Signal, QSize
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from core.constants import CHUNK_PIXELS
from core.map_renderer import grass_fill_color


class MapView(QGraphicsView):
    chunkHovered = Signal(int, int, int, int)
    selectionChanged = Signal(int)
    pluginMenuRequested = Signal(QPoint)
    pastePositionChanged = Signal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor(244, 247, 248))
        self.tiles: dict[tuple[int, int], QGraphicsPixmapItem] = {}
        self.region_tiles: dict[tuple[int, int, int], QGraphicsPixmapItem] = {}
        self.hidden_chunks: set[tuple[int, int]] = set()
        self.protected_chunks: set[tuple[int, int]] = set()
        self.chunk_pixels = CHUNK_PIXELS
        self.plugin_maps = []
        self.empty_grid = False
        self.map_bounds: tuple[int, int, int, int] | None = None
        self.selected: set[tuple[int, int]] = set()
        self.selection_items: dict[tuple[int, int], QGraphicsRectItem] = {}
        self.hover_chunk: tuple[int, int] | None = None
        self.hover_item: QGraphicsRectItem | None = None
        self.drag_preview_item: QGraphicsRectItem | None = None
        self.grass_placeholder_item: QGraphicsRectItem | None = None
        self.drag_start_chunk: tuple[int, int] | None = None
        self.drag_start_selected = False
        self.dragging_selection = False
        self.press_pos = QPoint()
        self.panning = False
        self.pan_last_pos = QPoint()
        self.paste_mode = False
        self.paste_anchor: tuple[int, int] | None = None
        self.paste_preview: QGraphicsPixmapItem | None = None
        self.paste_width = 0
        self.paste_depth = 0

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        if self.empty_grid:
            painter.save()
            painter.fillRect(rect, QColor("#f6faf9"))
            step = self.chunk_pixels
            while step * self.transform().m11() < 12 and step < 2**30:
                step *= 4
            for vertical in (True, False):
                start, end = (rect.left(), rect.right()) if vertical else (rect.top(), rect.bottom())
                for offset in range(math.floor(start / step) * step, math.ceil(end), step):
                    color = "#12867c" if not offset else "#bfd6d3" if offset % (step * 8) == 0 else "#dfeae9"
                    painter.setPen(QPen(QColor(color), 0))
                    if vertical:
                        painter.drawLine(offset, math.floor(rect.top()), offset, math.ceil(rect.bottom()))
                    else:
                        painter.drawLine(math.floor(rect.left()), offset, math.ceil(rect.right()), offset)
            painter.restore()
            return
        tile = 12
        while tile * self.transform().m11() < 3 and tile < 2**30:
            tile *= 4
        light = QColor(247, 250, 250)
        dark = QColor(235, 241, 242)
        left = math.floor(rect.left() / tile) * tile
        top = math.floor(rect.top() / tile) * tile
        x = left
        while x < rect.right():
            y = top
            while y < rect.bottom():
                parity = (int(x / tile) + int(y / tile)) % 2
                painter.fillRect(QRectF(x, y, tile, tile), dark if parity else light)
                y += tile
            x += tile

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        for overlay in self.plugin_maps:
            overlay.draw(painter, rect)

    def reset(self) -> None:
        self.resetTransform()
        self.scene().clear()
        self.tiles.clear()
        self.region_tiles.clear()
        self.hidden_chunks.clear()
        self.protected_chunks.clear()
        self.selected.clear()
        self.selection_items.clear()
        self.hover_chunk = None
        self.hover_item = None
        self.drag_preview_item = None
        self.grass_placeholder_item = None
        self.paste_anchor = None
        self.paste_preview = None
        self.map_bounds = None
        self.empty_grid = False
        for overlay in tuple(self.plugin_maps):
            overlay.clear()
            overlay.events.emit("map_reset")
        self.selectionChanged.emit(0)

    def set_empty_grid(self):
        self.set_scene_bounds((-16, -12, 15, 11))
        self.empty_grid = True
        self.viewport().update()

    def locate_chunk(self, cx, cz):
        unit = self.chunk_pixels
        # Navigation must not enlarge the bounds used for PNG exports.
        area = QRectF((cx - 16) * unit, (cz - 12) * unit,
                      (32 + self.paste_width) * unit, (24 + self.paste_depth) * unit)
        self.scene().setSceneRect(self.scene().sceneRect().united(area))
        self.centerOn((cx + 0.5) * unit, (cz + 0.5) * unit)
        self.set_paste_anchor(cx, cz)
        self._set_hover_chunk((cx, cz))

    def set_scene_bounds(self, bounds: tuple[int, int, int, int]) -> None:
        min_cx, min_cz, max_cx, max_cz = bounds
        self.empty_grid = False
        self.map_bounds = bounds
        margin = 10 * self.chunk_pixels
        self.scene().setSceneRect(
            QRectF(
                min_cx * self.chunk_pixels - margin,
                min_cz * self.chunk_pixels - margin,
                (max_cx - min_cx + 1) * self.chunk_pixels + margin * 2,
                (max_cz - min_cz + 1) * self.chunk_pixels + margin * 2,
            )
        )

    def show_grass_placeholder(self, bounds: tuple[int, int, int, int]) -> None:
        min_cx, min_cz, max_cx, max_cz = bounds
        rect = QRectF(
            min_cx * self.chunk_pixels,
            min_cz * self.chunk_pixels,
            (max_cx - min_cx + 1) * self.chunk_pixels,
            (max_cz - min_cz + 1) * self.chunk_pixels,
        )
        if self.grass_placeholder_item is None:
            self.grass_placeholder_item = QGraphicsRectItem()
            self.grass_placeholder_item.setZValue(-30)
            self.scene().addItem(self.grass_placeholder_item)
        fill = QColor(grass_fill_color())
        fill.setAlpha(190)
        self.grass_placeholder_item.setBrush(fill)
        self.grass_placeholder_item.setPen(QPen(QColor(67, 128, 58, 180), 1))
        self.grass_placeholder_item.setRect(rect)
        self.grass_placeholder_item.setVisible(True)

    def hide_grass_placeholder(self) -> None:
        if self.grass_placeholder_item is not None:
            self.grass_placeholder_item.setVisible(False)

    def fit_to_map_bounds(self) -> None:
        if not self.map_bounds:
            return
        min_cx, min_cz, max_cx, max_cz = self.map_bounds
        rect = QRectF(
            min_cx * self.chunk_pixels,
            min_cz * self.chunk_pixels,
            (max_cx - min_cx + 1) * self.chunk_pixels,
            (max_cz - min_cz + 1) * self.chunk_pixels,
        )
        if rect.width() > 0 and rect.height() > 0:
            self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)

    def add_tile(self, cx: int, cz: int, image) -> None:
        pixmap = self._pixmap_for_chunks(image, 1, 1)
        key = (cx, cz)
        if key in self.hidden_chunks:
            return
        if key in self.protected_chunks:
            return
        if key in self.tiles:
            self.tiles[key].setPixmap(pixmap)
        else:
            item = self.scene().addPixmap(pixmap)
            item.setPos(cx * self.chunk_pixels, cz * self.chunk_pixels)
            item.setZValue(0)
            self.tiles[key] = item

    def add_region_tile(self, origin_cx: int, origin_cz: int, tile_chunks: int, image) -> None:
        key = (origin_cx, origin_cz, tile_chunks)
        pixmap = self._pixmap_for_chunks(image, tile_chunks, tile_chunks)
        if key in self.region_tiles:
            self.region_tiles[key].setPixmap(pixmap)
            return
        item = self.scene().addPixmap(pixmap)
        item.setPos(origin_cx * self.chunk_pixels, origin_cz * self.chunk_pixels)
        item.setZValue(-1)
        self.region_tiles[key] = item

    def remove_tile(self, cx: int, cz: int, hide_future_tiles: bool = True) -> None:
        key = (cx, cz)
        if hide_future_tiles:
            self.hidden_chunks.add(key)
        item = self.tiles.pop(key, None)
        if item is not None:
            self.scene().removeItem(item)
        self._clear_chunk_from_region_tiles(cx, cz)

    def _clear_chunk_from_region_tiles(self, cx: int, cz: int) -> None:
        for (origin_cx, origin_cz, tile_chunks), item in list(self.region_tiles.items()):
            if not (origin_cx <= cx < origin_cx + tile_chunks and origin_cz <= cz < origin_cz + tile_chunks):
                continue
            image = item.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
            x = (cx - origin_cx) * self.chunk_pixels
            y = (cz - origin_cz) * self.chunk_pixels
            painter = QPainter(image)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(x, y, self.chunk_pixels, self.chunk_pixels, QColor(0, 0, 0, 0))
            painter.end()
            item.setPixmap(QPixmap.fromImage(image))

    def allow_tile(self, cx: int, cz: int) -> None:
        self.hidden_chunks.discard((cx, cz))

    def set_tile(self, cx: int, cz: int, image, protect_from_background: bool = False) -> None:
        key = (cx, cz)
        self.hidden_chunks.discard(key)
        if protect_from_background:
            self.protected_chunks.add(key)
        pixmap = self._pixmap_for_chunks(image, 1, 1)
        if key in self.tiles:
            self.tiles[key].setPixmap(pixmap)
        else:
            item = self.scene().addPixmap(pixmap)
            item.setPos(cx * self.chunk_pixels, cz * self.chunk_pixels)
            item.setZValue(0)
            self.tiles[key] = item

    def clear_selection(self) -> None:
        for item in self.selection_items.values():
            self.scene().removeItem(item)
        self.selection_items.clear()
        self.selected.clear()
        self._clear_drag_preview()
        self.selectionChanged.emit(0)

    def clear_paste_preview(self) -> None:
        self.paste_mode = False
        self.paste_anchor = None
        if self.paste_preview is not None:
            self.scene().removeItem(self.paste_preview)
            self.paste_preview = None

    def set_paste_preview(self, thumbnail_path: Path | None, width_chunks: int = 0, depth_chunks: int = 0) -> None:
        self.paste_mode = thumbnail_path is not None
        self.paste_anchor = None
        self.paste_width = width_chunks
        self.paste_depth = depth_chunks
        if self.paste_preview is not None:
            self.scene().removeItem(self.paste_preview)
            self.paste_preview = None
        if thumbnail_path:
            pixmap = QPixmap(str(thumbnail_path))
            if width_chunks and depth_chunks:
                pixmap = pixmap.scaled(
                    QSize(width_chunks * self.chunk_pixels, depth_chunks * self.chunk_pixels),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
            self.paste_preview = self.scene().addPixmap(pixmap)
            self.paste_preview.setOpacity(0.62)
            self.paste_preview.setZValue(30)
            self.paste_preview.setVisible(False)

    def export_image(self, path: Path, fill_transparent_with_grass: bool = False) -> None:
        if not self.map_bounds:
            raise RuntimeError("没有可导出的地图。")
        min_cx, min_cz, max_cx, max_cz = self.map_bounds
        width = (max_cx - min_cx + 1) * self.chunk_pixels
        height = (max_cz - min_cz + 1) * self.chunk_pixels
        if width * height > 134217728:
            raise ValueError("区块分布范围过大，请降低地图精度后再导出。")
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        if fill_transparent_with_grass:
            image.fill(grass_fill_color())
        else:
            image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        for (origin_cx, origin_cz, _tile_chunks), item in self.region_tiles.items():
            x = (origin_cx - min_cx) * self.chunk_pixels
            z = (origin_cz - min_cz) * self.chunk_pixels
            painter.drawPixmap(x, z, item.pixmap())
        for (cx, cz), item in self.tiles.items():
            x = (cx - min_cx) * self.chunk_pixels
            z = (cz - min_cz) * self.chunk_pixels
            painter.drawPixmap(x, z, item.pixmap())
        painter.end()
        if not image.save(str(path), "PNG"):
            raise RuntimeError("PNG 导出失败。")

    def snapshot_chunks(self, chunks: set[tuple[int, int]]) -> QImage | None:
        if not chunks:
            return None
        min_cx = min(cx for cx, _ in chunks)
        min_cz = min(cz for _, cz in chunks)
        max_cx = max(cx for cx, _ in chunks)
        max_cz = max(cz for _, cz in chunks)
        width = (max_cx - min_cx + 1) * self.chunk_pixels
        height = (max_cz - min_cz + 1) * self.chunk_pixels
        image = QImage(width, height, QImage.Format.Format_RGBA8888)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)

        def draw_chunk_pixmap(cx: int, cz: int, pixmap: QPixmap, source_x: int = 0, source_z: int = 0) -> None:
            target_x = (cx - min_cx) * self.chunk_pixels
            target_z = (cz - min_cz) * self.chunk_pixels
            painter.drawPixmap(
                target_x,
                target_z,
                pixmap,
                source_x,
                source_z,
                self.chunk_pixels,
                self.chunk_pixels,
            )

        for cx, cz in sorted(chunks):
            drawn = False
            for (origin_cx, origin_cz, tile_chunks), item in self.region_tiles.items():
                if origin_cx <= cx < origin_cx + tile_chunks and origin_cz <= cz < origin_cz + tile_chunks:
                    source_x = (cx - origin_cx) * self.chunk_pixels
                    source_z = (cz - origin_cz) * self.chunk_pixels
                    draw_chunk_pixmap(cx, cz, item.pixmap(), source_x, source_z)
                    drawn = True
                    break
            tile_item = self.tiles.get((cx, cz))
            if tile_item is not None:
                draw_chunk_pixmap(cx, cz, tile_item.pixmap())
                drawn = True
            if not drawn:
                continue
        painter.end()
        return image

    def set_paste_anchor(self, cx: int, cz: int) -> None:
        if not self.paste_mode or self.paste_preview is None:
            return
        self.paste_anchor = (cx, cz)
        self.paste_preview.setPos(cx * self.chunk_pixels, cz * self.chunk_pixels)
        self.paste_preview.setVisible(True)
        self.pastePositionChanged.emit(cx, cz)

    def _chunk_at_view_pos(self, pos: QPoint) -> tuple[int, int]:
        scene_pos = self.mapToScene(pos)
        return math.floor(scene_pos.x() / self.chunk_pixels), math.floor(scene_pos.y() / self.chunk_pixels)

    def _set_selected(self, chunk: tuple[int, int], selected: bool) -> None:
        if selected and chunk not in self.selected:
            self.selected.add(chunk)
            cx, cz = chunk
            rect = QGraphicsRectItem(cx * self.chunk_pixels, cz * self.chunk_pixels, self.chunk_pixels, self.chunk_pixels)
            rect.setBrush(QColor(38, 126, 220, 82))
            rect.setPen(QPen(QColor(20, 88, 180), 1))
            rect.setZValue(20)
            self.scene().addItem(rect)
            self.selection_items[chunk] = rect
        elif not selected and chunk in self.selected:
            self.selected.remove(chunk)
            item = self.selection_items.pop(chunk, None)
            if item:
                self.scene().removeItem(item)

    def _set_hover_chunk(self, chunk: tuple[int, int]) -> None:
        if self.drag_start_chunk is not None:
            return
        if self.hover_chunk == chunk and self.hover_item is not None:
            return
        self.hover_chunk = chunk
        if self.hover_item is None:
            self.hover_item = QGraphicsRectItem()
            self.hover_item.setBrush(QColor(245, 180, 40, 42))
            self.hover_item.setPen(QPen(QColor(226, 137, 24), 1))
            self.hover_item.setZValue(25)
            self.scene().addItem(self.hover_item)
        cx, cz = chunk
        self.hover_item.setRect(cx * self.chunk_pixels, cz * self.chunk_pixels, self.chunk_pixels, self.chunk_pixels)
        self.hover_item.setVisible(True)

    def _clear_hover(self) -> None:
        self.hover_chunk = None
        if self.hover_item is not None:
            self.hover_item.setVisible(False)

    def _set_drag_preview(self, end_chunk: tuple[int, int]) -> None:
        if self.drag_start_chunk is None:
            return
        sx, sz = self.drag_start_chunk
        ex, ez = end_chunk
        min_cx = min(sx, ex)
        min_cz = min(sz, ez)
        width = abs(ex - sx) + 1
        depth = abs(ez - sz) + 1
        if self.drag_preview_item is None:
            self.drag_preview_item = QGraphicsRectItem()
            self.drag_preview_item.setZValue(24)
            self.scene().addItem(self.drag_preview_item)
        if self.drag_start_selected:
            self.drag_preview_item.setBrush(QColor(220, 80, 80, 48))
            self.drag_preview_item.setPen(QPen(QColor(185, 55, 55), 1))
        else:
            self.drag_preview_item.setBrush(QColor(18, 150, 136, 48))
            self.drag_preview_item.setPen(QPen(QColor(8, 120, 108), 1))
        self.drag_preview_item.setRect(
            min_cx * self.chunk_pixels,
            min_cz * self.chunk_pixels,
            width * self.chunk_pixels,
            depth * self.chunk_pixels,
        )
        self.drag_preview_item.setVisible(True)

    def _clear_drag_preview(self) -> None:
        if self.drag_preview_item is not None:
            self.drag_preview_item.setVisible(False)

    def _apply_drag_rect(self, end_chunk: tuple[int, int]) -> None:
        if self.drag_start_chunk is None:
            return
        sx, sz = self.drag_start_chunk
        ex, ez = end_chunk
        add = not self.drag_start_selected
        for cx in range(min(sx, ex), max(sx, ex) + 1):
            for cz in range(min(sz, ez), max(sz, ez) + 1):
                self._set_selected((cx, cz), add)
        self.selectionChanged.emit(len(self.selected))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            chunk = self._chunk_at_view_pos(event.pos())
            if self.paste_mode:
                self.set_paste_anchor(*chunk)
                return
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.drag_start_chunk = chunk
            self.drag_start_selected = chunk in self.selected
            self.dragging_selection = False
            self.press_pos = event.pos()
            self._clear_hover()
            self._set_drag_preview(chunk)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.panning = True
            self.pan_origin = event.pos()
            self.pan_last_pos = event.pos()
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        chunk = self._chunk_at_view_pos(event.pos())
        block_x = chunk[0] * 16
        block_z = chunk[1] * 16
        self.chunkHovered.emit(chunk[0], chunk[1], block_x, block_z)
        for overlay in tuple(self.plugin_maps):
            overlay.pointer("map_move", event.position().toPoint())
        if self.drag_start_chunk and (event.pos() - self.press_pos).manhattanLength() > 4:
            self.dragging_selection = True
            self._set_drag_preview(chunk)
        elif self.drag_start_chunk is None:
            self._set_hover_chunk(chunk)
        if self.panning:
            if self.pan_origin is not None and (event.pos() - self.pan_origin).manhattanLength() > 4:
                self.pan_origin = None
            delta = event.pos() - self.pan_last_pos
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            self.pan_last_pos = event.pos()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.drag_start_chunk is not None:
            end_chunk = self._chunk_at_view_pos(event.pos())
            clicked = not self.dragging_selection
            if self.dragging_selection:
                self._apply_drag_rect(end_chunk)
            else:
                self._set_selected(self.drag_start_chunk, self.drag_start_chunk not in self.selected)
                self.selectionChanged.emit(len(self.selected))
            self.drag_start_chunk = None
            self.dragging_selection = False
            self._clear_drag_preview()
            self._set_hover_chunk(end_chunk)
            if clicked:
                for overlay in tuple(self.plugin_maps):
                    overlay.pointer("map_click", event.position().toPoint())
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton and self.panning:
            self.panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if self.pan_origin is not None and (event.pos() - self.pan_origin).manhattanLength() <= 4:
                self.pluginMenuRequested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)

    def leaveEvent(self, event) -> None:
        self._clear_hover()
        super().leaveEvent(event)

    def set_chunk_pixels(self, chunk_pixels: int) -> None:
        self.chunk_pixels = chunk_pixels

    def _pixmap_for_chunks(self, image, width_chunks: int, depth_chunks: int) -> QPixmap:
        pixmap = QPixmap.fromImage(image)
        expected = QSize(width_chunks * self.chunk_pixels, depth_chunks * self.chunk_pixels)
        if pixmap.size() == expected:
            return pixmap
        return pixmap.scaled(
            expected,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
