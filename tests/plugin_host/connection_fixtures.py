"""LevelDB fixtures that prove the horizontal neighborhood is readable.

Connection topology validation deliberately refuses a shape/support change when
one of its four neighboring cells is absent from the reviewed region.  Legacy
write tests use cells at a chunk edge, so they need real v9 air subchunks in
the adjacent chunks rather than a mocked topology result.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Iterable

from core.bedrock_db import make_chunk_key
from core.block_editor import BlockStorage, SubchunkData, encode_subchunk


def add_known_air_neighbors(
    records: dict[bytes, bytes], air_tag: object, positions: Iterable[tuple[int, int, int]],
) -> dict[bytes, bytes]:
    """Add missing lateral v9 air records for chunks containing ``positions``."""
    chunks = {(x // 16, y // 16, z // 16) for x, y, z in positions}
    for cx, cy, cz in chunks:
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                if dx == dz == 0:
                    continue
                key = make_chunk_key(cx + dx, cz + dz, None, b"/" + bytes([cy & 255]))
                records.setdefault(key, encode_subchunk(SubchunkData(
                    9, cy, [BlockStorage(1, [0] * 4096, [deepcopy(air_tag)])],
                )))
    return records


def topology_box(box: tuple[tuple[int, int, int], tuple[int, int, int]]) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Expand a reviewed box by one lateral cell for topology evidence."""
    (min_x, min_y, min_z), (max_x, max_y, max_z) = box
    return ((min_x - 1, min_y, min_z - 1), (max_x + 1, max_y, max_z + 1))
