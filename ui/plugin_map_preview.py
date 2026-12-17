"""Render only the map layers already held by the GUI, at their native resolution."""
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QPainter

from core.constants import normalize_dimension
from core.plugin_contract import PluginHostAPIError


def capture_preview(host, *, tiled=False):
    view = host.map_view
    if host.loading or host.rendering:
        raise PluginHostAPIError("MAP_BUSY", "请等待地图加载和渲染完成。")
    if view.map_bounds is None:
        raise PluginHostAPIError("MAP_EMPTY", "请先在区块操作中加载地图。")
    left, top, right, bottom = view.map_bounds
    if view.selected:
        xx, zz = zip(*view.selected)
        x0, z0, x1, z1 = min(xx), min(zz), max(xx), max(zz)
        if x0 < left or z0 < top or x1 > right or z1 > bottom:
            raise PluginHostAPIError("MAP_OUTSIDE", "所选区块超出地图，请重新选择。")
        left, top, right, bottom = x0, z0, x1, z1
    scale = view.chunk_pixels
    width, height = (right - left + 1) * scale, (bottom - top + 1) * scale
    if scale not in (1, 2, 4, 8, 16) or min(width, height) < 1:
        raise PluginHostAPIError("MAP_SCALE", "地图范围或分辨率无效。")
    meta = {
        "dimension": normalize_dimension(host.dimension),
        "origin": [left * 16, top * 16],
        "size": [width, height],
        "blocks_per_pixel": 16 // scale,
    }
    if tiled and max(width, height) > 1024:
        if max(width, height) > 32768:
            raise PluginHostAPIError("MAP_TOO_LARGE", "底图边长超过 32768 像素，请缩小选区。")
        return dict(meta, tiles=_tiles(view, left, top, width, height, scale))
    if max(width, height) > 4096:
        raise PluginHostAPIError("MAP_TOO_LARGE", "底图边长超过 4096 像素，请在区块地图框选较小区域。")
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(0)
    painter = QPainter(image)
    try:
        for tiles in (view.region_tiles, view.tiles):
            for key, item in tiles.items():
                x, z = key[:2]
                span = key[2] if len(key) == 3 else 1
                if x <= right and z <= bottom and x + span > left and z + span > top:
                    painter.drawPixmap((x - left) * scale, (z - top) * scale, item.pixmap())
    finally:
        painter.end()
    if not any(image.constBits()[3::4]):
        raise PluginHostAPIError("MAP_EMPTY", "范围内没有已绘制的区块。")
    return dict(meta, png_base64=_encode(image))


def _encode(image):
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buf, "PNG"):
        raise PluginHostAPIError("MAP_ENCODE", "无法生成地图底图。")
    return bytes(buf.data().toBase64()).decode("ascii")


def _tiles(view, left, top, width, height, scale):
    # Assign each intersecting source once. Region pixels precede individual overrides.
    side = 512
    groups = {}
    for layer in (view.region_tiles, view.tiles):
        for key, item in layer.items():
            x, z = (key[0] - left) * scale, (key[1] - top) * scale
            span = (key[2] if len(key) == 3 else 1) * scale
            for tx in range(max(0, x // side), (min(width, x+span)-1)//side + 1):
                for tz in range(max(0, z // side), (min(height, z+span)-1)//side + 1):
                    groups.setdefault((tx*side, tz*side), []).append((x, z, item))
    output = []
    total = 0
    for (u, v), elements in sorted(groups.items()):
        image = QImage(min(side, width-u), min(side, height-v), QImage.Format.Format_RGBA8888)
        image.fill(0)
        painter = QPainter(image)
        try:
            for x, z, item in elements:
                painter.drawPixmap(x-u, z-v, item.pixmap())
        finally:
            painter.end()
        if not any(image.constBits()[3::4]):
            continue
        encoded = _encode(image)
        total += len(encoded)
        if total > 120 * 1024 ** 2:
            raise PluginHostAPIError("MAP_TOO_LARGE", "底图压缩数据超过 120 MiB，请缩小选区。")
        output.append({"offset": [u, v], "png_base64": encoded})
    if not output:
        raise PluginHostAPIError("MAP_EMPTY", "范围内没有已绘制的区块。")
    return output
