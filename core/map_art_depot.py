from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from core.bedrock_nbt import (
    ByteArrayTag,
    ByteTag,
    CompoundTag,
    IntTag,
    ListTag,
    LongTag,
    NamedTag,
    ShortTag,
    StringTag,
)
from core.bedrock_db import load_snapshot_chunk, parse_chunk_key, save_snapshot_chunk
from core.block_editor import ChestSpec, build_chest_world_edits
from core.leveldb_backend import open_leveldb
from core.map_art_package import MapArtPackage, MapArtPackageLogicalMap


@dataclass(frozen=True)
class DepotLayout:
    x: int
    y: int
    z: int
    direction: str = "+x"
    spacing: int = 2


@dataclass(frozen=True)
class DepotPreview:
    map_count: int
    chest_count: int
    positions: tuple[tuple[int, int, int], ...]
    logical_count: int
    duplicate_count: int


@dataclass(frozen=True)
class DepotImportResult:
    map_ids: tuple[int, ...]
    chest_positions: tuple[tuple[int, int, int], ...]
    changed_chunks: tuple[tuple[int, int], ...]
    cache_warning: str | None = None


def _serialize(tag: NamedTag) -> bytes:
    buffer = BytesIO()
    tag.save_to(buffer, compressed=False, little_endian=True)
    return buffer.getvalue()


def _positions(layout: DepotLayout, count: int) -> tuple[tuple[int, int, int], ...]:
    if layout.spacing < 2:
        raise ValueError("独立单箱之间至少间隔 2 格，避免自动合并为大箱子。")
    vectors = {"+x": (1, 0), "-x": (-1, 0), "+z": (0, 1), "-z": (0, -1)}
    if layout.direction not in vectors:
        raise ValueError(f"未知的箱子排列方向：{layout.direction}")
    dx, dz = vectors[layout.direction]
    return tuple((layout.x + dx * layout.spacing * index, layout.y, layout.z + dz * layout.spacing * index) for index in range(count))


def build_depot_preview(package: MapArtPackage, layout: DepotLayout) -> DepotPreview:
    count = package.chest_count
    return DepotPreview(
        map_count=package.unique_count,
        chest_count=count,
        positions=_positions(layout, count),
        logical_count=package.logical_count,
        duplicate_count=package.duplicate_count,
    )


def _map_record(map_id: int, rgba: bytes) -> bytes:
    # Each locked picture starts clean, independent of any world map or its markers.
    return _serialize(NamedTag(
        CompoundTag(
            {
                "colors": ByteArrayTag(rgba),
                "decorations": ListTag(),
                "dimension": ByteTag(0),
                "fullyExplored": ByteTag(0),
                "height": ShortTag(128),
                "mapId": LongTag(map_id),
                "mapLocked": ByteTag(1),
                "parentMapId": LongTag(-1),
                "scale": ByteTag(4),
                "unlimitedTracking": ByteTag(0),
                "width": ShortTag(128),
                "xCenter": IntTag(0),
                "zCenter": IntTag(0),
            }
        )
    ))


def _next_map_id(db) -> int:
    maximum = -1
    for key, _ in db.iterate():
        if not key.startswith(b"map_"):
            continue
        try:
            maximum = max(maximum, int(key[4:].decode("utf-8")))
        except ValueError:
            pass
    return maximum + 1


def _filled_map_item(logical_map: MapArtPackageLogicalMap, map_id: int, slot: int) -> CompoundTag:
    display_name = logical_map.name[:120]
    return CompoundTag(
        {
            "Count": ByteTag(1),
            "Damage": ShortTag(0),
            "Name": StringTag("minecraft:filled_map"),
            "Slot": ByteTag(slot),
            "WasPickedUp": ByteTag(0),
            "tag": CompoundTag(
                {
                    "map_uuid": LongTag(map_id),
                    "display": CompoundTag({"Name": StringTag(display_name)}),
                }
            ),
        }
    )


def _chest_specs(
    package: MapArtPackage,
    map_ids_by_asset: dict[str, int],
    positions: tuple[tuple[int, int, int], ...],
) -> tuple[ChestSpec, ...]:
    specs: list[ChestSpec] = []
    total = len(positions)
    line_prefix = f"{package.source_line} · " if package.source_line else ""
    for chest_index, position in enumerate(positions):
        start = chest_index * 27
        end = min(start + 27, package.logical_count)
        items = [
            _filled_map_item(
                package.logical_maps[item_index],
                map_ids_by_asset[package.logical_maps[item_index].asset_id],
                item_index - start,
            )
            for item_index in range(start, end)
        ]
        name = f"{line_prefix}地图画 {chest_index + 1}/{total}"
        specs.append(ChestSpec(*position, name=name[:64], items=ListTag(items, element_type=10)))
    return tuple(specs)


def preflight_map_art_depot(world_path: Path, dimension: str, package: MapArtPackage, layout: DepotLayout) -> DepotPreview:
    preview = build_depot_preview(package, layout)
    db = open_leveldb(Path(world_path) / "db", create_if_missing=False)
    try:
        dummy_ids = {asset.asset_id: index for index, asset in enumerate(package.assets)}
        build_chest_world_edits(db, dimension, _chest_specs(package, dummy_ids, preview.positions))
        return preview
    finally:
        db.close()


def import_map_art_depot(world_path: Path, dimension: str, package: MapArtPackage, layout: DepotLayout) -> DepotImportResult:
    preview = build_depot_preview(package, layout)
    db = open_leveldb(Path(world_path) / "db", create_if_missing=False)
    try:
        first_map_id = _next_map_id(db)
        map_ids = [first_map_id + index for index in range(package.unique_count)]
        map_ids_by_asset = {asset.asset_id: map_id for asset, map_id in zip(package.assets, map_ids)}
        specs = _chest_specs(package, map_ids_by_asset, preview.positions)
        chest_edits = build_chest_world_edits(db, dimension, specs)
        updates = dict(chest_edits.updates)
        for asset, map_id in zip(package.assets, map_ids):
            updates[f"map_{map_id}".encode("utf-8")] = _map_record(map_id, asset.rgba)
        db.put_batch(updates)
        warning = None
        try:
            _refresh_snapshot_cache(chest_edits.updates, chest_edits.changed_chunks)
        except Exception as exc:
            # The atomic write already succeeded. Retrying would create more map IDs.
            warning = f"地图和箱子已写入工作副本，无需再次导入。区块缓存刷新失败，请保存并重新打开存档后再编辑相关区块。\n{exc}"
        return DepotImportResult(tuple(map_ids), preview.positions, chest_edits.changed_chunks, warning)
    finally:
        db.close()


def _refresh_snapshot_cache(updates: dict[bytes, bytes], chunks: tuple[tuple[int, int], ...]) -> None:
    """Keep the optional session snapshot coherent after the atomic LevelDB write."""
    updates_by_chunk: dict[tuple[int, int], dict[bytes, bytes]] = {}
    for key, value in updates.items():
        parsed = parse_chunk_key(key)
        if parsed is not None:
            updates_by_chunk.setdefault((parsed.cx, parsed.cz), {})[parsed.suffix] = value
    for cx, cz in chunks:
        records = load_snapshot_chunk(cx, cz)
        if not records:
            continue
        replacements = updates_by_chunk.get((cx, cz), {})
        merged = dict(records)
        merged.update(replacements)
        save_snapshot_chunk(cx, cz, list(merged.items()))
