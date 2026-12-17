"""Viewport-only overlays, keyed per plugin and layer. Never add objects to the scene."""
import math

from PySide6.QtCore import QPointF, QRectF, Qt, QThread
from PySide6.QtGui import QColor, QPen


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2 or not all(
            type(n) is int and abs(n) <= 30_000_000 for n in value):
        raise ValueError("坐标必须为有效的整数对。")
    return tuple(value)


class MapAPI:
    def __init__(self, view, events, busy):
        self.view = view
        self.events = events
        self.busy = busy
        self.layers = {}
        self.changing = False
        self.closed = False
        view.plugin_maps.append(self)

    def _check(self):
        if self.closed or QThread.currentThread() != self.view.thread():
            raise RuntimeError("地图接口已关闭或不在界面线程。")

    def set_layer(self, name, shapes):
        self._check()
        if not self.view.map_bounds:
            raise RuntimeError("请先加载区块地图。")
        if not isinstance(name, str) or not 1 <= len(name) <= 64:
            raise ValueError("图层名称无效。")
        if name not in self.layers and len(self.layers) >= 16:
            raise ValueError("每个插件最多 16 个图层。")
        if not isinstance(shapes, (list, tuple)) or len(shapes) > 2048:
            raise ValueError("每层最多 2048 个标注。")
        prepared = []
        for shape in shapes:
            kind = shape["type"]
            if kind not in ("line", "rect", "point"):
                raise ValueError("不支持的标注类型。")
            start = _point(shape["at"])
            end = start if kind == "point" else _point(shape["to"])
            color = shape.get("color", "#00867a")
            text = shape.get("label", "")
            if not isinstance(color, str) or not QColor.isValidColorName(color):
                raise ValueError("标注颜色无效。")
            if not isinstance(text, str) or len(text) > 100:
                raise ValueError("标注文字过长。")
            prepared.append((kind, start, end, QColor(color), text))
        self.layers[name] = prepared
        self.view.viewport().update()

    def clear(self, name=None):
        self._check()
        if name is None:
            self.layers.clear()
        else:
            self.layers.pop(name, None)
        self.view.viewport().update()

    def dispose(self):
        if not self.closed:
            self.clear()
            self.view.plugin_maps.remove(self)
            self.closed = True

    def pointer(self, event, pos):
        if not self.view.map_bounds:
            return
        scene = self.view.mapToScene(pos)
        scale = 16 / self.view.chunk_pixels
        x, z = math.floor(scene.x() * scale), math.floor(scene.y() * scale)
        self.events.emit(event, {"x": x, "z": z, "cx": x // 16, "cz": z // 16})

    def draw(self, painter, exposed):
        if not self.layers or not self.view.map_bounds:
            return
        scale = self.view.chunk_pixels / 16
        painter.save()
        try:
            # Map scene coordinates to viewport pixels so labels stay legible when zooming.
            transform = painter.worldTransform()
            painter.resetTransform()
            for shapes in self.layers.values():
                for kind, (x, z), (x2, z2), color, label in shapes:
                    start = QPointF(x * scale, z * scale)
                    end = QPointF(x2 * scale, z2 * scale)
                    rect = QRectF(start, end).normalized().adjusted(-1, -1, 1, 1)
                    if not exposed.intersects(rect) and not label:
                        continue
                    a, b = transform.map(start), transform.map(end)
                    painter.setPen(QPen(color, 2))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    if kind == "rect":
                        painter.drawRect(QRectF(a, b).normalized())
                    elif kind == "line":
                        painter.drawLine(a, b)
                    else:
                        painter.setBrush(color)
                        painter.drawEllipse(a, 4, 4)
                    if label:
                        painter.drawText(a + QPointF(7, -5), label)
        finally:
            painter.restore()

    def select(self, chunks, mode="replace"):
        self._check()
        view = self.view
        if self.changing or self.busy() or view.paste_mode or view.drag_start_chunk or not view.map_bounds:
            raise RuntimeError("地图未就绪或正在操作选区。")
        if mode not in ("replace", "add", "remove"):
            raise ValueError("选区模式无效。")
        if not isinstance(chunks, (list, tuple, set)) or len(chunks) > 4096:
            raise ValueError("一次最多提交 4096 个区块。")
        points = {_point(p) for p in chunks}
        left, top, right, bottom = view.map_bounds
        if any(not (left <= x <= right and top <= z <= bottom) for x, z in points):
            raise ValueError("区块超出当前地图范围。")
        add = points - view.selected if mode != "remove" else set()
        remove = view.selected - points if mode == "replace" else view.selected & points if mode == "remove" else set()
        if not add and not remove:
            return
        self.changing = True
        try:
            for pos in remove:
                view._set_selected(pos, False)
            for pos in add:
                view._set_selected(pos, True)
            view.selectionChanged.emit(len(view.selected))
        finally:
            self.changing = False
