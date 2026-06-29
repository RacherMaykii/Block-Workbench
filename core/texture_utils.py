from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtGui import QColor, QImage


def find_texture_file(base_path: Path) -> Path | None:
    for suffix in (".png", ".tga"):
        path = base_path.with_suffix(suffix)
        if path.exists():
            return path
    return None


def load_texture_image(path: Path) -> QImage:
    image = QImage(str(path))
    if not image.isNull():
        return image.convertToFormat(QImage.Format.Format_RGBA8888)
    pillow_image = _load_with_pillow(path)
    if not pillow_image.isNull():
        return pillow_image
    if path.suffix.lower() == ".tga":
        return _load_tga(path)
    return QImage()


def average_texture_color(path: Path) -> QColor | None:
    image = load_texture_image(path)
    if image.isNull():
        return None
    red = green = blue = alpha = count = 0
    for y in range(image.height()):
        for x in range(image.width()):
            pixel = image.pixelColor(x, y)
            if pixel.alpha() < 12:
                continue
            red += pixel.red()
            green += pixel.green()
            blue += pixel.blue()
            alpha += pixel.alpha()
            count += 1
    if count == 0:
        return None
    return QColor(red // count, green // count, blue // count, alpha // count)


def save_texture_as_png(source: Path, target: Path) -> bool:
    image = load_texture_image(source)
    if image.isNull():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    return image.save(str(target), "PNG")


def _load_tga(path: Path) -> QImage:
    data = path.read_bytes()
    if len(data) < 18:
        return QImage()
    id_length = data[0]
    color_map_type = data[1]
    image_type = data[2]
    width = struct.unpack_from("<H", data, 12)[0]
    height = struct.unpack_from("<H", data, 14)[0]
    depth = data[16]
    descriptor = data[17]
    if color_map_type != 0 or width <= 0 or height <= 0 or depth not in {24, 32}:
        return QImage()
    offset = 18 + id_length
    pixel_size = depth // 8
    pixel_count = width * height
    pixels: list[tuple[int, int, int, int]] = []

    if image_type == 2:
        needed = pixel_count * pixel_size
        if len(data) < offset + needed:
            return QImage()
        for index in range(pixel_count):
            px = data[offset + index * pixel_size : offset + (index + 1) * pixel_size]
            pixels.append(_tga_pixel(px, pixel_size))
    elif image_type == 10:
        cursor = offset
        while len(pixels) < pixel_count and cursor < len(data):
            header = data[cursor]
            cursor += 1
            run_length = (header & 0x7F) + 1
            if header & 0x80:
                if cursor + pixel_size > len(data):
                    return QImage()
                pixel = _tga_pixel(data[cursor : cursor + pixel_size], pixel_size)
                cursor += pixel_size
                pixels.extend([pixel] * run_length)
            else:
                for _ in range(run_length):
                    if cursor + pixel_size > len(data):
                        return QImage()
                    pixels.append(_tga_pixel(data[cursor : cursor + pixel_size], pixel_size))
                    cursor += pixel_size
        if len(pixels) < pixel_count:
            return QImage()
        pixels = pixels[:pixel_count]
    else:
        return QImage()

    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    top_origin = bool(descriptor & 0x20)
    right_origin = bool(descriptor & 0x10)
    for row in range(height):
        target_y = row if top_origin else height - 1 - row
        for col in range(width):
            target_x = width - 1 - col if right_origin else col
            red, green, blue, alpha = pixels[row * width + col]
            image.setPixelColor(target_x, target_y, QColor(red, green, blue, alpha))
    return image


def _load_with_pillow(path: Path) -> QImage:
    try:
        from PIL import Image
    except Exception:
        return QImage()
    try:
        with Image.open(path) as source:
            rgba = source.convert("RGBA")
            width, height = rgba.size
            data = rgba.tobytes("raw", "RGBA")
    except Exception:
        return QImage()
    image = QImage(data, width, height, width * 4, QImage.Format.Format_RGBA8888)
    return image.copy()


def _tga_pixel(raw: bytes, pixel_size: int) -> tuple[int, int, int, int]:
    blue = raw[0]
    green = raw[1]
    red = raw[2]
    alpha = raw[3] if pixel_size == 4 else 255
    return red, green, blue, alpha
