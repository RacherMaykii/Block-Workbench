from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage

from core.bedrock_nbt import CompoundTag, IntTag, ListTag, LongTag, NamedTag, load
from core.map_art_depot import DepotLayout, _chest_specs, _serialize, build_depot_preview, import_map_art_depot
from core.map_art_package import MapArtPackage, MapArtPackageAsset, MapArtPackageLogicalMap, load_map_art_package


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
    def test_committed_depot_uses_clean_locked_maps_even_if_cache_refresh_fails(self) -> None:
        rgba = bytes((1, 2, 3, 255)) * (128 * 128)
        digest = hashlib.sha256(rgba).hexdigest()
        asset = MapArtPackageAsset(digest, "tile.png", "站点", (), 1, "站点", rgba)
        logical = tuple(MapArtPackageLogicalMap(digest, f"站点{i}", "tile.png", "站点", i) for i in range(28))
        package = MapArtPackage(Path("test.zip"), "六号线", (asset,), logical)
        db = MagicMock()
        template = CompoundTag({
            "mapId": LongTag(81), "parentMapId": LongTag(70), "xCenter": IntTag(555),
            "decorations": ListTag([CompoundTag({"x": IntTag(1)})], element_type=10),
            "colors": CompoundTag(),
        })
        db.iterate.return_value = [(b"map_81", _serialize(NamedTag(template)))]
        edits = SimpleNamespace(updates={b"chest": b"value"}, changed_chunks=((0, 0),))
        with (
            patch("core.map_art_depot.open_leveldb", return_value=db),
            patch("core.map_art_depot.build_chest_world_edits", return_value=edits) as build,
            patch("core.map_art_depot._refresh_snapshot_cache", side_effect=OSError("cache")) as refresh,
        ):
            result = import_map_art_depot(Path("mock"), "overworld", package, DepotLayout(0, 64, 0))
            self.assertIn("无需再次导入", result.cache_warning)
            self.assertEqual(result.map_ids, (82,))
            self.assertEqual([len(chest.items) for chest in build.call_args.args[2]], [27, 1])
            db.put_batch.assert_called_once()
            writes = db.put_batch.call_args.args[0]
            self.assertEqual(set(writes), {b"map_82", b"chest"})
            record = load(writes[b"map_82"], compressed=False, little_endian=True).compound
            self.assertEqual(record["mapId"].py_int, 82)
            self.assertEqual(record["mapLocked"].py_int, 1)
            self.assertEqual(record["parentMapId"].py_int, -1)
            self.assertEqual(record["xCenter"].py_int, 0)
            self.assertEqual(len(record["decorations"]), 0)
            db.put_batch.side_effect = OSError("write failed")
            with self.assertRaisesRegex(OSError, "write failed"):
                import_map_art_depot(Path("mock"), "overworld", package, DepotLayout(0, 64, 0))
            refresh.assert_called_once()

    def test_loads_assets_only_v1_package_as_one_item_per_asset(self) -> None:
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
        self.assertEqual(package.logical_count, 1)
        self.assertEqual(package.duplicate_count, 0)
        self.assertEqual(package.assets[0].rgba, rgba)
        self.assertEqual(len(package.logical_maps), 1)
        self.assertEqual(package.logical_maps[0].name, "测试站·当前")

    def test_loads_legacy_maps_equal_assets_shape(self) -> None:
        rgba = bytes((10, 20, 30, 255)) * (128 * 128)
        digest = hashlib.sha256(rgba).hexdigest()
        legacy_asset = {
            "id": digest,
            "sha256Pixels": digest,
            "file": "images/0001.png",
            "name": "旧版地图画",
            "order": 1,
        }
        manifest = {
            "format": "block-workbench-map-art-package",
            "version": 1,
            "image": {"width": 128, "height": 128, "format": "png"},
            "assets": [legacy_asset],
            "maps": [legacy_asset],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                archive.writestr("images/0001.png", png_bytes(rgba))
            package = load_map_art_package(path)
        self.assertEqual(package.logical_count, 1)
        self.assertEqual(package.logical_maps[0].asset_id, digest)
        self.assertEqual(package.logical_maps[0].path, "images/0001.png")

    def test_logical_maps_share_unique_asset_but_create_named_items(self) -> None:
        rgba = bytes((10, 20, 30, 255)) * (128 * 128)
        digest = hashlib.sha256(rgba).hexdigest()
        manifest = {
            "format": "block-workbench-map-art-package",
            "version": 1,
            "source": {"lineName": "六号线"},
            "image": {"width": 128, "height": 128, "format": "png"},
            "deduplication": {"logicalCount": 3, "uniqueCount": 1},
            "assets": [{"id": digest, "sha256Pixels": digest, "file": "images/0001.png", "name": "共享像素", "order": 1}],
            "maps": [
                {"assetId": digest, "sha256Pixels": digest, "name": "枫叶港·未到站", "path": "正向/枫叶港·未到站.png", "group": "正向", "order": 1},
                {"assetId": digest, "sha256Pixels": digest, "name": "淼海路·当前站", "path": "正向/淼海路·当前站.png", "group": "正向", "order": 2},
                {"assetId": digest, "sha256Pixels": digest, "name": "六号线·反向", "path": "反向/六号线·当前站.png", "group": "反向", "order": 3},
            ],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                archive.writestr("images/0001.png", png_bytes(rgba))
            package = load_map_art_package(path)

        preview = build_depot_preview(package, DepotLayout(0, 64, 0))
        self.assertEqual(package.unique_count, 1)
        self.assertEqual(package.logical_count, 3)
        self.assertEqual(preview.map_count, 1)
        self.assertEqual(preview.chest_count, 1)
        specs = _chest_specs(package, {digest: 42}, preview.positions)
        items = specs[0].items
        self.assertEqual(len(items), 3)
        self.assertEqual([item["tag"]["display"]["Name"].py_str for item in items], ["枫叶港·未到站", "淼海路·当前站", "六号线·反向"])
        self.assertEqual([item["tag"]["map_uuid"].py_int for item in items], [42, 42, 42])

    def test_rejects_logical_map_with_unknown_asset(self) -> None:
        rgba = bytes((10, 20, 30, 255)) * (128 * 128)
        digest = hashlib.sha256(rgba).hexdigest()
        manifest = {
            "format": "block-workbench-map-art-package",
            "version": 1,
            "image": {"width": 128, "height": 128, "format": "png"},
            "assets": [{"id": digest, "file": "images/0001.png", "name": "共享像素", "order": 1}],
            "maps": [{"assetId": "0" * 64, "name": "错误引用", "path": "错误.png", "group": "测试", "order": 1}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "package.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
                archive.writestr("images/0001.png", png_bytes(rgba))
            with self.assertRaisesRegex(ValueError, "不存在的 assetId"):
                load_map_art_package(path)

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
