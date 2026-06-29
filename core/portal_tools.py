from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from math import dist
from pathlib import Path
from typing import Callable

import numpy

from .leveldb_backend import open_leveldb
from .raw_bedrock_renderer import RawBedrockRenderer


PORTAL_DIMENSIONS = ("minecraft:overworld", "minecraft:the_nether")
PORTAL_BLOCK_NAMES = {"portal", "nether_portal"}


@dataclass(frozen=True)
class PortalCluster:
    id: int
    dimension: str
    block_count: int
    min_x: int
    min_y: int
    min_z: int
    max_x: int
    max_y: int
    max_z: int

    @property
    def center(self) -> tuple[float, float, float]:
        return (
            (self.min_x + self.max_x) / 2,
            (self.min_y + self.max_y) / 2,
            (self.min_z + self.max_z) / 2,
        )

    @property
    def label(self) -> str:
        cx, cy, cz = self.center
        return f"#{self.id} ({cx:.1f}, {cy:.1f}, {cz:.1f})"


@dataclass(frozen=True)
class PortalMapping:
    source: PortalCluster
    target_dimension: str
    expected_x: float
    expected_y: float
    expected_z: float
    candidate: PortalCluster | None
    distance: float | None
    status: str


@dataclass(frozen=True)
class PortalScanResult:
    portals: list[PortalCluster]
    mappings: list[PortalMapping]
    cache_keys: list[bytes]


def scan_portals(world_path: Path, progress: Callable[[int, str], None] | None = None) -> PortalScanResult:
    portals: list[PortalCluster] = []
    next_id = 1
    for dim_index, dimension in enumerate(PORTAL_DIMENSIONS):
        if progress:
            progress(dim_index * 45, f"正在扫描{_dimension_label(dimension)}传送门")
        clusters = _scan_dimension(world_path, dimension, next_id, progress, dim_index)
        portals.extend(clusters)
        next_id += len(clusters)
    if progress:
        progress(92, "正在分析传送门匹配关系")
    mappings = _build_mappings(portals)
    cache_keys = list_portal_cache_keys(world_path)
    if progress:
        progress(100, "传送门分析完成")
    return PortalScanResult(portals, mappings, cache_keys)


def list_portal_cache_keys(world_path: Path) -> list[bytes]:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        return [key for key, _ in db.iterate() if key.lower().startswith(b"portals")]
    finally:
        db.close()


def clear_portal_cache(world_path: Path) -> int:
    keys = list_portal_cache_keys(world_path)
    if not keys:
        return 0
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        for key in keys:
            db.delete(key)
        return len(keys)
    finally:
        db.close()


def _scan_dimension(
    world_path: Path,
    dimension: str,
    first_id: int,
    progress: Callable[[int, str], None] | None,
    dim_index: int,
) -> list[PortalCluster]:
    renderer = RawBedrockRenderer.from_world_path(world_path, dimension)
    try:
        coords = renderer.chunk_coords()
        positions: set[tuple[int, int, int]] = set()
        total = len(coords)
        for index, (cx, cz) in enumerate(coords, start=1):
            positions.update(_portal_positions_in_chunk(renderer, cx, cz))
            if progress and (index == 1 or index % 250 == 0 or index == total):
                base = dim_index * 45
                progress(base + int(index / max(1, total) * 40), f"正在扫描{_dimension_label(dimension)} {index}/{total}")
        return _cluster_positions(positions, dimension, first_id)
    finally:
        renderer.close()


def _portal_positions_in_chunk(renderer: RawBedrockRenderer, cx: int, cz: int) -> set[tuple[int, int, int]]:
    found: set[tuple[int, int, int]] = set()
    for key_cy, key in renderer.subchunk_keys.get((cx, cz), []):
        try:
            decoded_cy, storages = renderer._decode_subchunk(renderer.db.get(key), key_cy)
        except Exception:
            continue
        for blocks, palette in storages:
            portal_ids = [
                index
                for index, block in enumerate(palette)
                if block.base_name in PORTAL_BLOCK_NAMES or block.namespaced_name.split(":")[-1] in PORTAL_BLOCK_NAMES
            ]
            if not portal_ids:
                continue
            mask = numpy.isin(blocks, numpy.array(portal_ids, dtype=numpy.uint32))
            xs, ys, zs = numpy.where(mask)
            for x, y, z in zip(xs, ys, zs):
                found.add((cx * 16 + int(x), decoded_cy * 16 + int(y), cz * 16 + int(z)))
    return found


def _cluster_positions(positions: set[tuple[int, int, int]], dimension: str, first_id: int) -> list[PortalCluster]:
    remaining = set(positions)
    clusters: list[PortalCluster] = []
    next_id = first_id
    while remaining:
        start = remaining.pop()
        group = [start]
        queue = deque([start])
        while queue:
            x, y, z = queue.popleft()
            for neighbor in ((x + 1, y, z), (x - 1, y, z), (x, y + 1, z), (x, y - 1, z), (x, y, z + 1), (x, y, z - 1)):
                if neighbor not in remaining:
                    continue
                remaining.remove(neighbor)
                group.append(neighbor)
                queue.append(neighbor)
        xs = [x for x, _, _ in group]
        ys = [y for _, y, _ in group]
        zs = [z for _, _, z in group]
        clusters.append(
            PortalCluster(
                next_id,
                dimension,
                len(group),
                min(xs),
                min(ys),
                min(zs),
                max(xs),
                max(ys),
                max(zs),
            )
        )
        next_id += 1
    clusters.sort(key=lambda portal: (portal.dimension, portal.min_x, portal.min_z, portal.min_y))
    return clusters


def _build_mappings(portals: list[PortalCluster]) -> list[PortalMapping]:
    by_dimension = {dimension: [portal for portal in portals if portal.dimension == dimension] for dimension in PORTAL_DIMENSIONS}
    mappings: list[PortalMapping] = []
    for portal in portals:
        target_dimension, expected = _expected_target(portal)
        candidate = _nearest_portal(expected, by_dimension.get(target_dimension, []))
        distance = dist(expected, candidate.center) if candidate else None
        if candidate is None:
            status = "目标维度未发现候选门，游戏可能新建传送门"
        elif distance is not None and distance <= 24:
            status = "候选门很近，通常会匹配"
        elif distance is not None and distance <= 128:
            status = "候选门在搜索范围内，但可能受高度/地形影响"
        else:
            status = "候选门较远，可能重新生成或匹配异常"
        mappings.append(PortalMapping(portal, target_dimension, expected[0], expected[1], expected[2], candidate, distance, status))
    return mappings


def _expected_target(portal: PortalCluster) -> tuple[str, tuple[float, float, float]]:
    x, y, z = portal.center
    if portal.dimension == "minecraft:overworld":
        return "minecraft:the_nether", (x / 8, y, z / 8)
    return "minecraft:overworld", (x * 8, y, z * 8)


def _nearest_portal(expected: tuple[float, float, float], candidates: list[PortalCluster]) -> PortalCluster | None:
    if not candidates:
        return None
    return min(candidates, key=lambda portal: dist(expected, portal.center))


def _dimension_label(dimension: str) -> str:
    return {
        "minecraft:overworld": "主世界",
        "minecraft:the_nether": "下界",
        "minecraft:the_end": "末地",
    }.get(dimension, dimension)
