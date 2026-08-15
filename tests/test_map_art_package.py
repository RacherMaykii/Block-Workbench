from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage

from core.map_art_package import load_map_art_package


def png_bytes(rgba: bytes, width: int = 128, height: int = 128) -> bytes:
    image = QImage(rgba, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
    payload = QByteArray()
    buffer = QBuffer(payload)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("PNG encode failed")
    buffer.close()
    return bytes(payload)


class MapArtPackageTests(unittest.TestCase):
    def test_loads_strict_package_and_preserves_alias_count(self) -> None:
        rgba = bytes((10, 20, 30, 255)) * (128 * 128)
        digest = hashlib.sha256(rgba).hexdigest()
        manifest = {
            "format": "block-workbench-map-art-package",
            "version": 1,
            "source": {"lineName": "测试线"},
            "image": {"width": 128, "height": 128, "format": "png", "colorMode": "RGBA"},
            "deduplication": {"logicalCount": 3, "uniqueCount": 1},
            "assets": [
                {
                    "id": digest,
                    "sha256Pixels": digest,
                    "file": "images/0001.png",
                    "name": "测试站·当前",
                    "aliases": ["正向/当前.png", "反向/当前.png", "侧式/当前.png"],
                    "order": 1,
                    "group": "站点",
                    "width": 128,
                    "height": 128,
                }
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                archive.writestr("images/0001.png", png_bytes(rgba))
            package = load_map_art_package(path)
        self.assertEqual(package.source_line, "测试线")
        self.assertEqual(package.unique_count, 1)
        self.assertEqual(package.logical_count, 3)
        self.assertEqual(package.duplicate_count, 2)
        self.assertEqual(package.assets[0].rgba, rgba)

    def test_rejects_non_128_image(self) -> None:
        rgba = bytes((0, 0, 0, 255)) * (64 * 64)
        digest = hashlib.sha256(rgba).hexdigest()
        manifest = {
            "format": "block-workbench-map-art-package",
            "version": 1,
            "image": {"width": 128, "height": 128, "format": "png"},
            "assets": [{"id": digest, "file": "images/small.png", "name": "small", "order": 1}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr("images/small.png", png_bytes(rgba, 64, 64))
            with self.assertRaisesRegex(ValueError, "128×128"):
                load_map_art_package(path)


if __name__ == "__main__":
    unittest.main()
