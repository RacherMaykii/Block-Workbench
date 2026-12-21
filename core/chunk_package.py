from __future__ import annotations

import base64
import json
import re
import shutil
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Callable

from PySide6.QtGui import QImage

from . import diagnostics
from . import bedrock_nbt
from .bedrock_db import (
    is_actor_suffix,
    load_snapshot_chunk,
    write_many_chunk_records,
)
from .constants import CHUNK_LIBRARY, FORMAT_VERSION, directory_size_bytes, ensure_app_dirs


RAW_PACKAGE_VERSION = 2
BLOCK_ENTITY_SUFFIXES = {b"1"}
BIOME_SUFFIXES = {b"+", b"-"}


@dataclass
class ChunkPackage:
    path: Path
    metadata: dict


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[\\/:*?\"<>|]+", "_", name).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned or "未命名区块"


def unique_package_path(name: str) -> Path:
    ensure_app_dirs()
    base = safe_name(name)
    path = CHUNK_LIBRARY / base
    index = 2
    while path.exists():
        path = CHUNK_LIBRARY / f"{base}_{index}"
        index += 1
    return path


def _incomplete_metadata(path: Path, reason: str) -> dict:
    return {
        "format_version": FORMAT_VERSION,
        "package_format": "incomplete",
        "raw_package_version": 0,
        "name": path.name,
        "created_at": "",
        "dimension": "",
        "source_bounds": [0, 0, 0, 0],
        "width_chunks": 0,
        "depth_chunks": 0,
        "thumbnail_step": 0,
        "chunks": [],
        "package_size_bytes": directory_size_bytes(path),
        "thumbnail": "thumbnail.png",
        "incomplete": True,
        "incomplete_reason": reason,
    }


def cleanup_temp_packages() -> int:
    ensure_app_dirs()
    removed = 0
    for path in CHUNK_LIBRARY.iterdir():
        if path.is_dir() and path.name.startswith(".tmp-"):
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
    return removed


def chunk_bounds(coords: set[tuple[int, int]]) -> tuple[int, int, int, int]:
    return (
        min(cx for cx, _ in coords),
        min(cz for _, cz in coords),
        max(cx for cx, _ in coords),
        max(cz for _, cz in coords),
    )


def _export_package_plain(
    world_path: Path,
    dimension: str,
    chunks: set[tuple[int, int]],
    name: str,
    render_step: int = 4,
    progress: Callable[[int, int, str], None] | None = None,
    thumbnail_image: QImage | None = None,
    *,
    record_loader: Callable[[int, int], list[tuple[bytes, bytes]]] | None = None,
) -> ChunkPackage:
    if not chunks:
        raise ValueError("No chunks selected.")
    final_package_path = unique_package_path(name)
    package_path = CHUNK_LIBRARY / f".tmp-{final_package_path.name}-{time.time_ns()}"
    records_dir = package_path / "records"
    records_dir.mkdir(parents=True, exist_ok=False)
    min_cx, min_cz, max_cx, max_cz = chunk_bounds(chunks)
    saved_chunks = []
    package_bytes = 0
    skipped_actor_records = 0

    try:
        sorted_chunks = sorted(chunks)
        for index, (cx, cz) in enumerate(sorted_chunks, 1):
            if progress:
                progress(index - 1, len(sorted_chunks), f"正在复制区块 {index}/{len(sorted_chunks)}")
            records = []
            for suffix, value in (record_loader or load_snapshot_chunk)(cx, cz):
                if is_actor_suffix(suffix):
                    skipped_actor_records += 1
                    continue
                records.append(
                    {
                        "suffix": base64.b64encode(suffix).decode("ascii"),
                        "value": base64.b64encode(value).decode("ascii"),
                    }
                )
                package_bytes += len(suffix) + len(value)
            file_name = f"{cx}_{cz}.bin"
            (records_dir / file_name).write_bytes(json.dumps(records, separators=(",", ":")).encode("utf-8"))
            saved_chunks.append(
                {
                    "source": [cx, cz],
                    "relative": [cx - min_cx, cz - min_cz],
                    "file": file_name,
                    "record_count": len(records),
                }
            )

        if progress:
            progress(len(sorted_chunks), len(sorted_chunks), "正在保存缩略图")
        if thumbnail_image is not None and not thumbnail_image.isNull():
            thumbnail_image.save(str(package_path / "thumbnail.png"))
        else:
            image = QImage(128, 128, QImage.Format.Format_RGBA8888)
            image.fill(0)
            image.save(str(package_path / "thumbnail.png"))

        metadata = {
            "format_version": FORMAT_VERSION,
            "package_format": "raw_leveldb_v2",
            "raw_package_version": RAW_PACKAGE_VERSION,
            "name": safe_name(name),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "dimension": dimension,
            "source_bounds": [min_cx, min_cz, max_cx, max_cz],
            "width_chunks": max_cx - min_cx + 1,
            "depth_chunks": max_cz - min_cz + 1,
            "thumbnail_step": render_step,
            "chunks": saved_chunks,
            "package_size_bytes": package_bytes,
            "skipped_actor_records": skipped_actor_records,
            "thumbnail": "thumbnail.png",
        }
        (package_path / "metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        if final_package_path.exists():
            final_package_path = unique_package_path(name)
        package_path.rename(final_package_path)
        if progress:
            progress(len(sorted_chunks), len(sorted_chunks), "区块包已保存")
        return ChunkPackage(final_package_path, metadata)
    except Exception:
        shutil.rmtree(package_path, ignore_errors=True)
        raise


def list_packages() -> list[ChunkPackage]:
    ensure_app_dirs()
    cleanup_temp_packages()
    packages = []
    for path in sorted(CHUNK_LIBRARY.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
        if not path.is_dir():
            continue
        meta_path = path / "metadata.json"
        if not meta_path.exists():
            packages.append(ChunkPackage(path, _incomplete_metadata(path, "metadata_missing")))
            continue
        try:
            packages.append(ChunkPackage(path, json.loads(meta_path.read_text(encoding="utf-8"))))
        except Exception:
            packages.append(ChunkPackage(path, _incomplete_metadata(path, "metadata_invalid")))
    return packages


def load_package(path: Path) -> ChunkPackage:
    meta_path = path / "metadata.json"
    if not meta_path.exists():
        return ChunkPackage(path, _incomplete_metadata(path, "metadata_missing"))
    try:
        return ChunkPackage(path, json.loads(meta_path.read_text(encoding="utf-8")))
    except Exception:
        return ChunkPackage(path, _incomplete_metadata(path, "metadata_invalid"))


def is_compatible_package(package: ChunkPackage) -> bool:
    return package.metadata.get("package_format") == "raw_leveldb_v2"


def _paste_package_plain(
    world_path: Path,
    dimension: str,
    package: ChunkPackage,
    dst_chunk: tuple[int, int],
    *,
    include_biomes: bool = True,
    include_block_entities: bool = True,
    include_entities: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[tuple[int, int]]:
    if not is_compatible_package(package):
        raise ValueError("旧格式区块包不兼容，请重新复制生成。")
    changed = []
    chunk_updates: dict[tuple[int, int], list[tuple[bytes, bytes]]] = {}
    records_dir = package.path / "records"
    entries = list(package.metadata["chunks"])
    for index, entry in enumerate(entries, 1):
        if progress:
            progress(index - 1, len(entries), f"正在粘贴区块 {index}/{len(entries)}")
        rel_cx, rel_cz = entry["relative"]
        dst_cx = dst_chunk[0] + rel_cx
        dst_cz = dst_chunk[1] + rel_cz
        target_records = load_snapshot_chunk(dst_cx, dst_cz)
        target_by_suffix = {suffix: value for suffix, value in target_records}
        raw_records = json.loads((records_dir / entry["file"]).read_bytes().decode("utf-8"))
        records = []
        used_suffixes: set[bytes] = set()
        for record in raw_records:
            suffix = base64.b64decode(record["suffix"])
            value = base64.b64decode(record["value"])
            if is_actor_suffix(suffix):
                if include_entities:
                    records.append((suffix, value))
                    used_suffixes.add(suffix)
                continue
            if _is_block_entity_suffix(suffix) and not include_block_entities:
                target_value = target_by_suffix.get(suffix)
                if target_value is not None:
                    records.append((suffix, target_value))
                    used_suffixes.add(suffix)
                continue
            if _is_block_entity_suffix(suffix):
                value = _migrate_block_entity_positions(value, entry["source"], (dst_cx, dst_cz))
            if _is_biome_suffix(suffix) and not include_biomes:
                target_value = target_by_suffix.get(suffix)
                merged = _merge_without_biome_overwrite(suffix, value, target_value)
                if merged is not None:
                    records.append((suffix, merged))
                    used_suffixes.add(suffix)
                continue
            records.append((suffix, value))
            used_suffixes.add(suffix)
        for suffix, value in target_records:
            if suffix in used_suffixes:
                continue
            if is_actor_suffix(suffix):
                records.append((suffix, value))
                used_suffixes.add(suffix)
            elif _is_block_entity_suffix(suffix) and not include_block_entities:
                records.append((suffix, value))
                used_suffixes.add(suffix)
            elif _is_biome_suffix(suffix) and not include_biomes:
                records.append((suffix, value))
                used_suffixes.add(suffix)
        chunk_updates[(dst_cx, dst_cz)] = records
        changed.append((dst_cx, dst_cz))
    write_many_chunk_records(world_path, dimension, chunk_updates)
    if progress:
        progress(len(entries), len(entries), "区块包已写入")
    return changed


def export_package(
    world_path: Path,
    dimension: str,
    chunks: set[tuple[int, int]],
    name: str,
    render_step: int = 4,
    progress: Callable[[int, int, str], None] | None = None,
    thumbnail_image: QImage | None = None,
) -> ChunkPackage:
    started = time.perf_counter()
    operation_id = diagnostics.log_operation_start(
        "region_copy",
        {"world_path": world_path, "dimension": dimension, "chunks_count": len(chunks), "name": name, "render_step": render_step},
        "chunk_package",
    )
    try:
        package = _export_package_plain(world_path, dimension, chunks, name, render_step, progress, thumbnail_image)
        diagnostics.log_operation_summary(
            operation_id,
            True,
            time.perf_counter() - started,
            {
                "chunks_copied": len(chunks),
                "package_name": package.path.name,
                "package_size_bytes": package.metadata.get("package_size_bytes", 0),
                "skipped_actor_records": package.metadata.get("skipped_actor_records", 0),
            },
            module="chunk_package",
        )
        return package
    except Exception as exc:
        diagnostics.log_exception(operation_id, "chunk_package", "region_copy", exc, {"chunks_count": len(chunks)})
        diagnostics.log_operation_summary(operation_id, False, time.perf_counter() - started, errors=[str(exc)], module="chunk_package")
        raise


def paste_package(
    world_path: Path,
    dimension: str,
    package: ChunkPackage,
    dst_chunk: tuple[int, int],
    *,
    include_biomes: bool = True,
    include_block_entities: bool = True,
    include_entities: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
) -> list[tuple[int, int]]:
    started = time.perf_counter()
    operation_id = diagnostics.log_operation_start(
        "region_paste",
        {
            "world_path": world_path,
            "dimension": dimension,
            "package_name": package.path.name,
            "dst_chunk": dst_chunk,
            "include_biomes": include_biomes,
            "include_block_entities": include_block_entities,
            "include_entities": include_entities,
        },
        "chunk_package",
    )
    try:
        changed = _paste_package_plain(
            world_path,
            dimension,
            package,
            dst_chunk,
            include_biomes=include_biomes,
            include_block_entities=include_block_entities,
            include_entities=include_entities,
            progress=progress,
        )
        diagnostics.log_operation_summary(operation_id, True, time.perf_counter() - started, {"chunks_changed": len(changed)}, module="chunk_package")
        return changed
    except Exception as exc:
        diagnostics.log_exception(operation_id, "chunk_package", "region_paste", exc, {"package_name": package.path.name, "dst_chunk": dst_chunk})
        diagnostics.log_operation_summary(operation_id, False, time.perf_counter() - started, errors=[str(exc)], module="chunk_package")
        raise


def delete_package(package: ChunkPackage) -> None:
    started = time.perf_counter()
    operation_id = diagnostics.log_operation_start("chunk_package_delete", {"package_name": package.path.name, "package_path": package.path}, "chunk_package")
    try:
        _delete_package_plain(package)
        diagnostics.log_operation_summary(operation_id, True, time.perf_counter() - started, {"package_name": package.path.name}, module="chunk_package")
    except Exception as exc:
        diagnostics.log_exception(operation_id, "chunk_package", "delete_package", exc, {"package_name": package.path.name})
        diagnostics.log_operation_summary(operation_id, False, time.perf_counter() - started, errors=[str(exc)], module="chunk_package")
        raise


def _delete_package_plain(package: ChunkPackage) -> None:
    if package.path.exists() and package.path.is_dir():
        shutil.rmtree(package.path)


def _is_block_entity_suffix(suffix: bytes) -> bool:
    return suffix in BLOCK_ENTITY_SUFFIXES or suffix.lower() in {b"blockentity", b"block_entities"}


def _is_biome_suffix(suffix: bytes) -> bool:
    return suffix in BIOME_SUFFIXES or suffix.lower() in {b"biome", b"biomedata", b"biome_data"}


def _merge_without_biome_overwrite(suffix: bytes, package_value: bytes, target_value: bytes | None) -> bytes | None:
    if suffix == b"-":
        if target_value is not None and len(package_value) >= 768 and len(target_value) >= 768:
            return package_value[:512] + target_value[512:768] + package_value[768:]
        return package_value
    if target_value is not None:
        return target_value
    return None


def _migrate_block_entity_positions(value: bytes, source_chunk: list[int], destination_chunk: tuple[int, int]) -> bytes:
    dx = (destination_chunk[0] - int(source_chunk[0])) * 16
    dz = (destination_chunk[1] - int(source_chunk[1])) * 16
    if dx == 0 and dz == 0:
        return value
    try:
        tags = bedrock_nbt.load_many(value)
        if not tags:
            return value
        buffer = BytesIO()
        changed = False
        for tag in tags:
            if isinstance(tag, bedrock_nbt.NamedTag):
                compound = tag.compound
                if "x" in compound and hasattr(compound["x"], "value"):
                    compound["x"].value = int(compound["x"].value) + dx
                    changed = True
                if "z" in compound and hasattr(compound["z"], "value"):
                    compound["z"].value = int(compound["z"].value) + dz
                    changed = True
                tag.save_to(buffer)
            else:
                return value
        return buffer.getvalue() if changed else value
    except Exception:
        return value
