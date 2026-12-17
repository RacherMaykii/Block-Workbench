from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from PySide6.QtGui import QImage


PACKAGE_FORMAT = "block-workbench-map-art-package"
PACKAGE_VERSION = 1
MAP_SIZE = 128


@dataclass(frozen=True)
class MapArtPackageAsset:
    asset_id: str
    file: str
    name: str
    aliases: tuple[str, ...]
    order: int
    group: str
    rgba: bytes


@dataclass(frozen=True)
class MapArtPackageLogicalMap:
    """One named in-game map item, which may share pixels with another item."""

    asset_id: str
    name: str
    path: str
    group: str
    order: int


@dataclass(frozen=True)
class MapArtPackage:
    path: Path
    source_line: str
    assets: tuple[MapArtPackageAsset, ...]
    logical_maps: tuple[MapArtPackageLogicalMap, ...]

    @property
    def unique_count(self) -> int:
        return len(self.assets)

    @property
    def logical_count(self) -> int:
        return len(self.logical_maps)

    @property
    def duplicate_count(self) -> int:
        return max(0, self.logical_count - self.unique_count)

    @property
    def chest_count(self) -> int:
        return (self.logical_count + 26) // 27


def _safe_member_name(value: object) -> str:
    name = str(value or "").replace("\\", "/")
    path = PurePosixPath(name)
    if not name or path.is_absolute() or ".." in path.parts:
        raise ValueError(f"地图画包包含不安全的文件路径：{name!r}")
    return str(path)


def _require_dict(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} 必须是对象。")
    return value


def _decode_strict_rgba(payload: bytes, file_name: str) -> bytes:
    image = QImage.fromData(payload, "PNG")
    if image.isNull():
        raise ValueError(f"无法解码 PNG：{file_name}")
    if image.width() != MAP_SIZE or image.height() != MAP_SIZE:
        raise ValueError(f"{file_name} 为 {image.width()}×{image.height()}，地图画包只接受 128×128。")
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if image.bytesPerLine() != MAP_SIZE * 4:
        image = image.copy()
    rgba = bytes(image.constBits()[: image.sizeInBytes()])
    expected = MAP_SIZE * MAP_SIZE * 4
    if len(rgba) != expected:
        raise ValueError(f"{file_name} 解码后的 RGBA 长度异常：{len(rgba)}。")
    return rgba


def load_map_art_package(path: Path) -> MapArtPackage:
    path = Path(path)
    if path.suffix.lower() != ".zip":
        raise ValueError("请选择站序图生成器导出的 .zip 地图画导入包。")
    try:
        archive = zipfile.ZipFile(path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("无法打开地图画导入包，文件可能已损坏。") from exc

    with archive:
        members: dict[str, zipfile.ZipInfo] = {}
        total_uncompressed = 0
        for info in archive.infolist():
            if info.is_dir():
                continue
            member_name = _safe_member_name(info.filename)
            if member_name in members:
                raise ValueError(f"地图画包包含重复 ZIP 路径：{member_name}")
            total_uncompressed += info.file_size
            if total_uncompressed > 512 * 1024 * 1024:
                raise ValueError("地图画包解压后超过 512 MB，已拒绝读取。")
            members[member_name] = info
        manifest_info = members.get("manifest.json")
        if manifest_info is None:
            raise ValueError("地图画包缺少 manifest.json。")
        if manifest_info.file_size > 4 * 1024 * 1024:
            raise ValueError("manifest.json 体积异常。")
        try:
            manifest = _require_dict(json.loads(archive.read(manifest_info).decode("utf-8")), "manifest")
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("manifest.json 不是有效的 UTF-8 JSON。") from exc

        if manifest.get("format") != PACKAGE_FORMAT:
            raise ValueError("这不是方块工坊地图画导入包。")
        if manifest.get("version") != PACKAGE_VERSION:
            raise ValueError(f"不支持的地图画包版本：{manifest.get('version')!r}。")
        image_meta = _require_dict(manifest.get("image"), "image")
        if (image_meta.get("width"), image_meta.get("height"), str(image_meta.get("format", "")).lower()) != (128, 128, "png"):
            raise ValueError("清单必须声明 128×128 PNG。")
        raw_assets = manifest.get("assets")
        if not isinstance(raw_assets, list) or not raw_assets:
            raise ValueError("地图画包没有可导入的 assets。")
        if len(raw_assets) > 4096:
            raise ValueError("单个地图画包最多允许 4096 张唯一图片。")

        seen_ids: set[str] = set()
        seen_files: set[str] = set()
        assets: list[MapArtPackageAsset] = []
        for index, raw in enumerate(raw_assets, 1):
            item = _require_dict(raw, f"assets[{index - 1}]")
            file_name = _safe_member_name(item.get("file"))
            info = members.get(file_name)
            if info is None:
                raise ValueError(f"清单引用的图片不存在：{file_name}")
            if info.file_size > 2 * 1024 * 1024:
                raise ValueError(f"图片体积异常：{file_name}")
            asset_id = str(item.get("sha256Pixels") or item.get("id") or "").lower()
            if len(asset_id) != 64 or any(char not in "0123456789abcdef" for char in asset_id):
                raise ValueError(f"{file_name} 的像素哈希无效。")
            if asset_id in seen_ids or file_name in seen_files:
                raise ValueError(f"清单包含重复资源：{file_name}")
            rgba = _decode_strict_rgba(archive.read(info), file_name)
            actual_hash = hashlib.sha256(rgba).hexdigest()
            if actual_hash != asset_id:
                raise ValueError(f"{file_name} 的像素哈希不匹配，包内容可能已被修改。")
            aliases_value = item.get("aliases", [])
            aliases = tuple(str(alias) for alias in aliases_value) if isinstance(aliases_value, list) else ()
            assets.append(
                MapArtPackageAsset(
                    asset_id=asset_id,
                    file=file_name,
                    name=str(item.get("name") or f"地图画 {index}"),
                    aliases=aliases,
                    order=int(item.get("order") or index),
                    group=str(item.get("group") or "未分组"),
                    rgba=rgba,
                )
            )
            seen_ids.add(asset_id)
            seen_files.add(file_name)

        assets.sort(key=lambda asset: (asset.order, asset.file))
        assets_by_id = {asset.asset_id: asset for asset in assets}

        # v1 originally contained only ``assets``.  In that format every pixel
        # asset is also one in-game item.  Newer v1 manifests optionally carry
        # ``maps`` so several named map items can safely point to one asset.
        raw_maps = manifest.get("maps")
        logical_maps: list[MapArtPackageLogicalMap] = []
        if raw_maps is None:
            logical_maps = [
                MapArtPackageLogicalMap(
                    asset_id=asset.asset_id,
                    name=asset.name,
                    path=asset.file,
                    group=asset.group,
                    order=asset.order,
                )
                for asset in assets
            ]
        else:
            if not isinstance(raw_maps, list) or not raw_maps:
                raise ValueError("maps 必须是至少包含一个逻辑地图条目的数组。")
            if len(raw_maps) > 110592:
                raise ValueError("单个地图画包最多允许 110592 个逻辑地图条目。")
            for index, raw in enumerate(raw_maps, 1):
                item = _require_dict(raw, f"maps[{index - 1}]")
                explicit_asset_id = str(item.get("assetId") or "").lower()
                pixels_hash = str(item.get("sha256Pixels") or "").lower()
                legacy_id = str(item.get("id") or "").lower()
                asset_id = explicit_asset_id or pixels_hash or legacy_id
                if not asset_id:
                    raise ValueError(f"maps[{index - 1}] 缺少 assetId。")
                if explicit_asset_id and pixels_hash and pixels_hash != explicit_asset_id:
                    raise ValueError(f"maps[{index - 1}] 的 assetId 与 sha256Pixels 不一致。")
                # Early v1 export wrote ``maps: assets``.  Its ``id`` is the
                # pixel hash and it has no assetId/path, so retain that shape.
                if not explicit_asset_id and pixels_hash and legacy_id and legacy_id != pixels_hash:
                    raise ValueError(f"maps[{index - 1}] 的 id 与 sha256Pixels 不一致。")
                asset = assets_by_id.get(asset_id)
                if asset is None:
                    raise ValueError(f"maps[{index - 1}] 引用了不存在的 assetId：{asset_id}")
                logical_maps.append(
                    MapArtPackageLogicalMap(
                        asset_id=asset.asset_id,
                        name=str(item.get("name") or asset.name),
                        path=_safe_member_name(item.get("path") or item.get("file") or asset.file),
                        group=str(item.get("group") or asset.group),
                        order=int(item.get("order") or index),
                    )
                )
            logical_maps.sort(key=lambda item: (item.order, item.path, item.name))
        source = manifest.get("source")
        source_line = str(source.get("lineName") or "") if isinstance(source, dict) else ""
        return MapArtPackage(path, source_line, tuple(assets), tuple(logical_maps))
