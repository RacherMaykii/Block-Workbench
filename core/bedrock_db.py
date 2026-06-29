from __future__ import annotations

import json
import pickle
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import diagnostics
from .constants import SNAPSHOT_DIR, normalize_dimension
from .leveldb_backend import open_leveldb


DIMENSION_IDS = {
    "minecraft:overworld": None,
    "minecraft:the_nether": 1,
    "minecraft:the_end": 2,
}


@dataclass(frozen=True)
class ChunkKey:
    cx: int
    cz: int
    dimension_id: int | None
    suffix: bytes
    subchunk_y: int | None = None


def dimension_id(dimension: str) -> int | None:
    return DIMENSION_IDS.get(normalize_dimension(dimension))


def chunk_prefix(cx: int, cz: int, dim_id: int | None) -> bytes:
    if dim_id is None:
        return struct.pack("<ii", cx, cz)
    return struct.pack("<iii", cx, cz, dim_id)


def parse_chunk_key(key: bytes) -> ChunkKey | None:
    if len(key) == 10 and key[8:9] == b"/":
        cx, cz = struct.unpack("<ii", key[:8])
        return ChunkKey(cx, cz, None, b"/" + key[9:10], struct.unpack("b", key[9:10])[0])
    if len(key) == 14 and key[12:13] == b"/":
        cx, cz, dim = struct.unpack("<iii", key[:12])
        return ChunkKey(cx, cz, dim, b"/" + key[13:14], struct.unpack("b", key[13:14])[0])
    if len(key) == 9:
        cx, cz = struct.unpack("<ii", key[:8])
        return ChunkKey(cx, cz, None, key[8:9], None)
    if len(key) == 13:
        cx, cz, dim = struct.unpack("<iii", key[:12])
        return ChunkKey(cx, cz, dim, key[12:13], None)
    return None


def make_chunk_key(cx: int, cz: int, dim_id: int | None, suffix: bytes) -> bytes:
    if suffix.startswith(b"/"):
        return chunk_prefix(cx, cz, dim_id) + b"/" + suffix[1:2]
    return chunk_prefix(cx, cz, dim_id) + suffix


def is_actor_suffix(suffix: bytes) -> bool:
    return suffix in {b"2", b"\x32"} or suffix.lower() in {b"actor", b"entity"}


def snapshot_path_for(cx: int, cz: int) -> Path:
    rx = cx // 32
    rz = cz // 32
    return SNAPSHOT_DIR / f"{rx}_{rz}.pkl"


def build_snapshot(
    world_path: Path,
    dimension: str,
    progress: Callable[[int, str], None] | None = None,
    *,
    original_path: Path | None = None,
    world_namespace: str | None = None,
    db_fingerprint: str | None = None,
) -> dict[str, object]:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    for old in SNAPSHOT_DIR.glob("*.pkl"):
        old.unlink(missing_ok=True)
    dim_id = dimension_id(dimension)
    grouped: dict[tuple[int, int], list[tuple[bytes, bytes]]] = {}
    db = open_leveldb(world_path / "db", create_if_missing=False)
    count = 0
    try:
        for key, value in db.iterate():
            parsed = parse_chunk_key(key)
            if parsed is None or parsed.dimension_id != dim_id:
                continue
            grouped.setdefault((parsed.cx, parsed.cz), []).append((parsed.suffix, value))
            count += 1
            if progress and count % 5000 == 0:
                progress(0, f"正在扫描区块记录 {count}")
    finally:
        db.close()

    shards: dict[tuple[int, int], dict[tuple[int, int], list[tuple[bytes, bytes]]]] = {}
    for coords, records in grouped.items():
        cx, cz = coords
        shard_key = (cx // 32, cz // 32)
        shards.setdefault(shard_key, {})[coords] = records

    for index, ((rx, rz), shard) in enumerate(sorted(shards.items()), 1):
        path = SNAPSHOT_DIR / f"{rx}_{rz}.pkl"
        with path.open("wb") as handle:
            pickle.dump(shard, handle, protocol=pickle.HIGHEST_PROTOCOL)
        if progress:
            progress(int(index / max(1, len(shards)) * 100), f"正在写入 snapshot {index}/{len(shards)}")

    metadata = {
        "dimension": normalize_dimension(dimension),
        "dimension_id": dim_id,
        "world_path": str(world_path.resolve()),
        "original_path": str(original_path.resolve()) if original_path else "",
        "world_namespace": world_namespace or "",
        "db_fingerprint": db_fingerprint or "",
        "chunks": len(grouped),
        "records": count,
        "shards": len(shards),
    }
    (SNAPSHOT_DIR / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return metadata


def snapshot_metadata() -> dict[str, object] | None:
    path = SNAPSHOT_DIR / "metadata.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def can_reuse_snapshot(
    dimension: str,
    *,
    world_path: Path | None = None,
    original_path: Path | None = None,
    world_namespace: str | None = None,
    db_fingerprint: str | None = None,
) -> bool:
    metadata = snapshot_metadata()
    if not metadata:
        return False
    if metadata.get("dimension") != normalize_dimension(dimension):
        return False
    if world_path is not None and metadata.get("world_path") != str(world_path.resolve()):
        return False
    if original_path is not None and metadata.get("original_path") != str(original_path.resolve()):
        return False
    if world_namespace is not None and metadata.get("world_namespace") != world_namespace:
        return False
    if db_fingerprint is not None and metadata.get("db_fingerprint") != db_fingerprint:
        return False
    try:
        shards = int(metadata.get("shards", 0))
    except (TypeError, ValueError):
        shards = 0
    return shards > 0 and any(SNAPSHOT_DIR.glob("*.pkl"))


def load_snapshot_chunk(cx: int, cz: int) -> list[tuple[bytes, bytes]]:
    path = snapshot_path_for(cx, cz)
    if not path.exists():
        return []
    with path.open("rb") as handle:
        shard = pickle.load(handle)
    return list(shard.get((cx, cz), []))


def save_snapshot_chunk(cx: int, cz: int, records: list[tuple[bytes, bytes]]) -> None:
    path = snapshot_path_for(cx, cz)
    if path.exists():
        with path.open("rb") as handle:
            shard = pickle.load(handle)
    else:
        shard = {}
    if records:
        shard[(cx, cz)] = records
    else:
        shard.pop((cx, cz), None)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        pickle.dump(shard, handle, protocol=pickle.HIGHEST_PROTOCOL)


def write_many_chunk_records(world_path: Path, dimension: str, chunks: dict[tuple[int, int], list[tuple[bytes, bytes]]]) -> None:
    if not chunks:
        return
    dim_id = dimension_id(dimension)
    wanted = set(chunks)
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        existing: dict[bytes, bytes] = {}
        batch: dict[bytes, bytes | None] = {}
        for key, value in db.iterate():
            parsed = parse_chunk_key(key)
            if parsed is not None and parsed.dimension_id == dim_id and (parsed.cx, parsed.cz) in wanted:
                existing[key] = value
        desired: dict[bytes, bytes] = {}
        for (cx, cz), records in chunks.items():
            for suffix, value in records:
                desired[make_chunk_key(cx, cz, dim_id, suffix)] = value
        for key in existing.keys() - desired.keys():
            batch[key] = None
        for key, value in desired.items():
            if existing.get(key) != value:
                batch[key] = value
        if batch:
            db.put_batch(batch)
    finally:
        db.close()
    for (cx, cz), records in chunks.items():
        save_snapshot_chunk(cx, cz, records)


def _delete_chunk_records_plain(world_path: Path, dimension: str, chunks: list[tuple[int, int]]) -> int:
    dim_id = dimension_id(dimension)
    wanted = set(chunks)
    db = open_leveldb(world_path / "db", create_if_missing=False)
    deleted = 0
    try:
        batch: dict[bytes, None] = {}
        for key, _ in db.iterate():
            parsed = parse_chunk_key(key)
            if parsed is not None and parsed.dimension_id == dim_id and (parsed.cx, parsed.cz) in wanted:
                batch[key] = None
        if batch:
            db.put_batch(batch)
            deleted = len(batch)
    finally:
        db.close()
    for cx, cz in wanted:
        save_snapshot_chunk(cx, cz, [])
    return deleted


def delete_chunk_records(world_path: Path, dimension: str, chunks: list[tuple[int, int]]) -> int:
    import time

    started = time.perf_counter()
    operation_id = diagnostics.log_operation_start(
        "region_delete",
        {"world_path": world_path, "dimension": dimension, "chunks_count": len(chunks)},
        "bedrock_db",
    )
    try:
        deleted = _delete_chunk_records_plain(world_path, dimension, chunks)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            time.perf_counter() - started,
            {"chunks_count": len(chunks), "records_deleted": deleted, "batch_put_count": deleted},
            module="bedrock_db",
        )
        return deleted
    except Exception as exc:
        diagnostics.log_exception(operation_id, "bedrock_db", "region_delete", exc, {"chunks_count": len(chunks)})
        diagnostics.log_operation_summary(operation_id, False, time.perf_counter() - started, errors=[str(exc)], module="bedrock_db")
        raise
