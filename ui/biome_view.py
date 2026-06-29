from __future__ import annotations

import math
from array import array
from collections.abc import Callable
from collections import deque

from PySide6.QtCore import QPoint, QRectF, Qt, Signal, QSize, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsEllipseItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView

from core.biome_editor import NO_BIOME, UNSUPPORTED_BIOME_COLOR, BiomeLoadResult, biome_color, biome_label


class BiomeView(QGraphicsView):
    pixelHovered = Signal(int, int, int, int, int)
    draftChanged = Signal()
    undoStateChanged = Signal(bool, bool)
    biomePicked = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor(244, 247, 248))
        self.result: BiomeLoadResult | None = None
        self.background_item: QGraphicsPixmapItem | None = None
        self.biome_item: QGraphicsPixmapItem | None = None
        self.preview_item: QGraphicsRectItem | QGraphicsEllipseItem | None = None
        self.drag_item: QGraphicsRectItem | None = None
        self.active_biome = 1
        self.secondary_biome = 4
        self.tool = "point"
        self.brush_size = 1
        self.opacity = 1.0
        self.use_restore = False
        self.panning = False
        self.pan_last_pos = QPoint()
        self.painting = False
        self.drag_start: tuple[int, int] | None = None
        self.last_painted: tuple[int, int] | None = None
        self.undo_stack: list[array] = []
        self.redo_stack: list[array] = []
        self.edit_snapshot: array | None = None
        self.filter_biome: int | None = None
        self._image_refresh_pending = False
        self._changed_in_edit = False
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(24)
        self.refresh_timer.timeout.connect(self._flush_image_refresh)

    def reset(self) -> None:
        self.resetTransform()
        self.scene().clear()
        self.result = None
        self.background_item = None
        self.biome_item = None
        self.preview_item = None
        self.drag_item = None
        self.painting = False
        self.drag_start = None
        self.last_painted = None
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.edit_snapshot = None
        self._image_refresh_pending = False
        self._changed_in_edit = False
        self.refresh_timer.stop()
        self.undoStateChanged.emit(False, False)

    def set_result(self, result: BiomeLoadResult, opacity: int = 100) -> None:
        self.reset()
        self.result = result
        if result.background is not None and not result.background.isNull():
            self.background_item = self.scene().addPixmap(QPixmap.fromImage(result.background))
            self.background_item.setZValue(0)
        self.biome_item = self.scene().addPixmap(QPixmap.fromImage(result.image))
        self.biome_item.setZValue(10)
        self.set_opacity(opacity)
        self.scene().setSceneRect(QRectF(0, 0, result.image.width(), result.image.height()))
        if result.image.width() > 0 and result.image.height() > 0:
            self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def set_tool(self, tool: str) -> None:
        self.tool = tool if tool in {"point", "box", "circle", "bucket", "eyedropper"} else "point"

    def set_brush_size(self, size: int) -> None:
        self.brush_size = max(1, min(64, int(size)))

    def set_opacity(self, percent: int) -> None:
        self.opacity = max(0.0, min(1.0, percent / 100))
        if self.biome_item is not None:
            self.biome_item.setOpacity(self.opacity)

    def set_background_visible(self, visible: bool) -> None:
        if self.background_item is not None:
            self.background_item.setVisible(visible)

    def set_biome_overlay_visible(self, visible: bool) -> None:
        if self.biome_item is not None:
            self.biome_item.setVisible(visible)

    def set_active_biome(self, biome_id: int, restore: bool = False) -> None:
        self.active_biome = int(biome_id)
        self.use_restore = bool(restore)

    def set_secondary_biome(self, biome_id: int) -> None:
        self.secondary_biome = int(biome_id)

    def has_changes(self) -> bool:
        if self.result is None:
            return False
        return self.result.current_pixels != self.result.original_pixels

    def set_filter_biome(self, biome_id: int | None) -> None:
        self.filter_biome = biome_id
        self.repaint_pixels()

    def refresh_image(self) -> None:
        if self.result is None or self.biome_item is None:
            return
        self.biome_item.setPixmap(QPixmap.fromImage(self.result.image))

    def _schedule_image_refresh(self) -> None:
        self._image_refresh_pending = True
        if not self.refresh_timer.isActive():
            self.refresh_timer.start()

    def _flush_image_refresh(self) -> None:
        if self._image_refresh_pending:
            self._image_refresh_pending = False
            self.refresh_image()

    def repaint_pixels(self, progress: Callable[[int, str], None] | None = None) -> None:
        if self.result is None:
            return
        width = self.result.image.width()
        height = self.result.image.height()
        if progress:
            progress(0, "正在重绘生物群系预览...")
        for y in range(height):
            for x in range(width):
                self._set_image_pixel(x, y, self.result.current_pixels[y * width + x])
            if progress and (y % 32 == 0 or y == height - 1):
                progress(int((y + 1) * 100 / max(1, height)), "正在重绘生物群系预览...")
                QApplication.processEvents()
        self.refresh_image()

    def reset_edits(self, progress: Callable[[int, str], None] | None = None) -> None:
        if self.result is None:
            return
        self._begin_edit()
        self.result.current_pixels = array("H", self.result.original_pixels)
        self.repaint_pixels(progress=progress)
        self._finish_edit()
        self.draftChanged.emit()

    def undo(self) -> None:
        if self.result is None or not self.undo_stack:
            return
        self.redo_stack.append(array("H", self.result.current_pixels))
        self.result.current_pixels = self.undo_stack.pop()
        self.repaint_pixels()
        self.draftChanged.emit()
        self.undoStateChanged.emit(bool(self.undo_stack), bool(self.redo_stack))

    def redo(self) -> None:
        if self.result is None or not self.redo_stack:
            return
        self.undo_stack.append(array("H", self.result.current_pixels))
        self.result.current_pixels = self.redo_stack.pop()
        self.repaint_pixels()
        self.draftChanged.emit()
        self.undoStateChanged.emit(bool(self.undo_stack), bool(self.redo_stack))

    def _begin_edit(self) -> None:
        if self.result is not None and self.edit_snapshot is None:
            self.edit_snapshot = array("H", self.result.current_pixels)
            self._changed_in_edit = False

    def _finish_edit(self) -> bool:
        if self.result is None or self.edit_snapshot is None:
            self.edit_snapshot = None
            self._changed_in_edit = False
            return False
        changed = self._changed_in_edit
        if changed:
            self.undo_stack.append(self.edit_snapshot)
            if len(self.undo_stack) > 80:
                self.undo_stack.pop(0)
            self.redo_stack.clear()
            self.undoStateChanged.emit(bool(self.undo_stack), bool(self.redo_stack))
        self.edit_snapshot = None
        self._changed_in_edit = False
        return changed

    def _scene_pixel(self, pos: QPoint) -> tuple[int, int] | None:
        if self.result is None:
            return None
        scene_pos = self.mapToScene(pos)
        x = math.floor(scene_pos.x())
        y = math.floor(scene_pos.y())
        if 0 <= x < self.result.image.width() and 0 <= y < self.result.image.height():
            return x, y
        return None

    def _paint_at(self, x: int, y: int, biome_id: int | None = None, restore: bool | None = None) -> bool:
        if self.result is None:
            return False
        biome_id = self.active_biome if biome_id is None else biome_id
        restore = self.use_restore if restore is None else restore
        pixels = self._brush_pixels(x, y)
        changed = False
        width = self.result.image.width()
        for px, py in pixels:
            index = py * width + px
            if not self._editable_pixel(px, py):
                continue
            value = self.result.original_pixels[index] if restore else biome_id
            if value == NO_BIOME:
                continue
            if self.result.current_pixels[index] == value:
                continue
            self.result.current_pixels[index] = int(value)
            self._set_image_pixel(px, py, int(value))
            changed = True
        if changed:
            self._changed_in_edit = True
            self._schedule_image_refresh()
        return changed

    def _paint_box(self, start: tuple[int, int], end: tuple[int, int]) -> bool:
        if self.result is None:
            return False
        min_x, max_x = sorted((start[0], end[0]))
        min_y, max_y = sorted((start[1], end[1]))
        changed = False
        width = self.result.image.width()
        for y in range(min_y, max_y + 1):
            for x in range(min_x, max_x + 1):
                index = y * width + x
                if not self._editable_pixel(x, y):
                    continue
                value = self.result.original_pixels[index] if self.use_restore else self.active_biome
                if value == NO_BIOME or self.result.current_pixels[index] == value:
                    continue
                self.result.current_pixels[index] = int(value)
                self._set_image_pixel(x, y, int(value))
                changed = True
        if changed:
            self._changed_in_edit = True
            self._schedule_image_refresh()
        return changed

    def _bucket_fill(self, x: int, y: int) -> bool:
        if self.result is None:
            return False
        width = self.result.image.width()
        height = self.result.image.height()
        start_index = y * width + x
        if not self._editable_pixel(x, y):
            return False
        target = self.result.current_pixels[start_index]
        replacement = self.result.original_pixels[start_index] if self.use_restore else self.active_biome
        if target == NO_BIOME or replacement == NO_BIOME or target == replacement:
            return False
        queue = deque([(x, y)])
        visited = set()
        changed = False
        while queue:
            px, py = queue.popleft()
            if (px, py) in visited or not (0 <= px < width and 0 <= py < height):
                continue
            visited.add((px, py))
            index = py * width + px
            if not self._editable_pixel(px, py):
                continue
            if self.result.current_pixels[index] != target:
                continue
            self.result.current_pixels[index] = int(replacement)
            self._set_image_pixel(px, py, int(replacement))
            changed = True
            queue.extend(((px + 1, py), (px - 1, py), (px, py + 1), (px, py - 1)))
        if changed:
            self._changed_in_edit = True
            self._schedule_image_refresh()
        return changed

    def _brush_pixels(self, x: int, y: int) -> list[tuple[int, int]]:
        if self.result is None:
            return []
        radius = max(0, self.brush_size // 2)
        pixels: list[tuple[int, int]] = []
        if self.tool == "circle":
            if self.brush_size <= 1:
                return [(x, y)] if self._valid_pixel(x, y) else []
            radius = self.brush_size / 2
            center = (self.brush_size - 1) / 2
            start_x = x - int(center)
            start_y = y - int(center)
            for oy in range(self.brush_size):
                for ox in range(self.brush_size):
                    px = start_x + ox
                    py = start_y + oy
                    if (ox - center) ** 2 + (oy - center) ** 2 <= radius**2 and self._valid_pixel(px, py):
                        pixels.append((px, py))
            return pixels
        half = max(0, self.brush_size // 2)
        for py in range(y - half, y - half + self.brush_size):
            for px in range(x - half, x - half + self.brush_size):
                if self._valid_pixel(px, py):
                    pixels.append((px, py))
        return pixels

    def _valid_pixel(self, x: int, y: int) -> bool:
        return bool(self.result and 0 <= x < self.result.image.width() and 0 <= y < self.result.image.height())

    def _editable_pixel(self, x: int, y: int) -> bool:
        if self.result is None or not self._valid_pixel(x, y):
            return False
        min_cx, min_cz, _max_cx, _max_cz = self.result.bounds
        chunk_pixels = max(1, 16 // self.result.step)
        cx = min_cx + x // chunk_pixels
        cz = min_cz + y // chunk_pixels
        return (cx, cz) in self.result.editable_chunks

    def _set_image_pixel(self, x: int, y: int, biome_id: int) -> None:
        if self.result is None:
            return
        if biome_id == NO_BIOME:
            self.result.image.setPixelColor(x, y, UNSUPPORTED_BIOME_COLOR)
        elif self.filter_biome is not None and biome_id != self.filter_biome:
            color = biome_color(biome_id)
            dim = QColor(
                int(color.red() * 0.24 + 230 * 0.76),
                int(color.green() * 0.24 + 234 * 0.76),
                int(color.blue() * 0.24 + 236 * 0.76),
            )
            self.result.image.setPixelColor(x, y, dim)
        else:
            self.result.image.setPixelColor(x, y, biome_color(biome_id))

    def _show_hover(self, x: int, y: int) -> None:
        if self.result is None:
            return
        size = self.brush_size if self.tool != "bucket" else 1
        want_circle = self.tool == "circle" and size > 1
        if self.preview_item is not None and ((want_circle and not isinstance(self.preview_item, QGraphicsEllipseItem)) or (not want_circle and not isinstance(self.preview_item, QGraphicsRectItem))):
            self.scene().removeItem(self.preview_item)
            self.preview_item = None
        if self.preview_item is None:
            self.preview_item = QGraphicsEllipseItem() if want_circle else QGraphicsRectItem()
            self.preview_item.setBrush(QColor(255, 226, 80, 50))
            pen = QPen(QColor(220, 150, 10), 1)
            if want_circle:
                pen.setStyle(Qt.PenStyle.DashLine)
            self.preview_item.setPen(pen)
            self.preview_item.setZValue(30)
            self.scene().addItem(self.preview_item)
        if self.tool == "circle" and size <= 1:
            self.preview_item.setRect(QRectF(x, y, 1, 1))
        elif self.tool == "eyedropper":
            self.preview_item.setRect(QRectF(x, y, 1, 1))
        else:
            self.preview_item.setRect(QRectF(x - size // 2, y - size // 2, max(1, size), max(1, size)))
        self.preview_item.setVisible(True)

    def _show_drag(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        if self.drag_item is None:
            self.drag_item = QGraphicsRectItem()
            self.drag_item.setBrush(QColor(18, 150, 136, 42))
            self.drag_item.setPen(QPen(QColor(8, 120, 108), 1))
            self.drag_item.setZValue(31)
            self.scene().addItem(self.drag_item)
        min_x, max_x = sorted((start[0], end[0]))
        min_y, max_y = sorted((start[1], end[1]))
        self.drag_item.setRect(QRectF(min_x, min_y, max_x - min_x + 1, max_y - min_y + 1))
        self.drag_item.setVisible(True)

    def mousePressEvent(self, event):
        pixel = self._scene_pixel(event.pos())
        if event.button() == Qt.MouseButton.LeftButton and pixel is not None:
            if self.tool == "eyedropper":
                x, y = pixel
                if self.result is not None:
                    biome_id = int(self.result.current_pixels[y * self.result.image.width() + x])
                    if biome_id != NO_BIOME:
                        self.biomePicked.emit(biome_id)
                event.accept()
                return
            if self.tool == "bucket":
                self._begin_edit()
                self._bucket_fill(*pixel)
                if self._finish_edit():
                    self.draftChanged.emit()
            elif self.tool == "box":
                self._begin_edit()
                self.drag_start = pixel
                self._show_drag(pixel, pixel)
            else:
                self._begin_edit()
                self.painting = True
                self._paint_at(*pixel)
                self.last_painted = pixel
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.panning = True
            self.pan_last_pos = event.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pixel = self._scene_pixel(event.pos())
        if pixel is not None and self.result is not None:
            x, y = pixel
            min_cx, min_cz, _max_cx, _max_cz = self.result.bounds
            chunk_pixels = max(1, 16 // self.result.step)
            cx = min_cx + x // chunk_pixels
            cz = min_cz + y // chunk_pixels
            biome_id = self.result.current_pixels[y * self.result.image.width() + x]
            self.pixelHovered.emit(cx, cz, x, y, int(biome_id))
            self._show_hover(x, y)
            if self.painting and self.tool in {"point", "circle"} and pixel != self.last_painted:
                self._paint_at(x, y)
                self.last_painted = pixel
            if self.drag_start is not None and self.tool == "box":
                self._show_drag(self.drag_start, pixel)
        if self.panning:
            delta = event.pos() - self.pan_last_pos
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            self.pan_last_pos = event.pos()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pixel = self._scene_pixel(event.pos())
        if event.button() == Qt.MouseButton.LeftButton:
            if self.drag_start is not None and pixel is not None and self.tool == "box":
                self._paint_box(self.drag_start, pixel)
            if self.painting or self.drag_start is not None:
                if self._finish_edit():
                    self.draftChanged.emit()
            self.painting = False
            self.drag_start = None
            if self.drag_item is not None:
                self.drag_item.setVisible(False)
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton and self.panning:
            self.panning = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)

    def leaveEvent(self, event) -> None:
        if self.preview_item is not None:
            self.preview_item.setVisible(False)
        super().leaveEvent(event)
