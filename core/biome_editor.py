from __future__ import annotations

import hashlib
import json
import pickle
import struct
import time
from array import array
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtGui import QColor, QImage, QPainter

from .bedrock_db import load_snapshot_chunk, save_snapshot_chunk, write_many_chunk_records
from .cache_manager import POSITION_REGION_CACHE_VERSION, stable_world_namespace, touch_cache_file
from .constants import BIOME_CACHE, MAP_CACHE, SNAPSHOT_DIR, normalize_dimension
from .raw_bedrock_renderer import RawBedrockRenderer


NO_BIOME = 65535
BIOME_CACHE_VERSION = 4
UNSUPPORTED_BIOME_COLOR = QColor(202, 211, 214)
BIOME_EDIT_STEP = 1
POSITION_REGION_CHUNKS = 32


BIOMES: list[tuple[int, str, str, tuple[int, int, int]]] = [
    (0, "ocean", "海洋", (47, 82, 156)),
    (1, "plains", "平原", (141, 179, 96)),
    (2, "desert", "沙漠", (250, 222, 85)),
    (3, "extreme_hills", "山地", (96, 96, 96)),
    (4, "forest", "森林", (5, 102, 33)),
    (5, "taiga", "针叶林", (11, 102, 89)),
    (6, "swampland", "沼泽", (47, 76, 29)),
    (7, "river", "河流", (38, 71, 153)),
    (8, "hell", "下界", (119, 37, 28)),
    (9, "the_end", "末地", (128, 128, 96)),
    (10, "legacy_frozen_ocean", "冻洋", (96, 160, 186)),
    (11, "frozen_river", "冻河", (96, 164, 223)),
    (12, "ice_plains", "积雪平原", (220, 240, 255)),
    (13, "ice_mountains", "冰刺山地", (180, 220, 240)),
    (14, "mushroom_island", "蘑菇岛", (255, 0, 255)),
    (15, "mushroom_island_shore", "蘑菇岛岸", (160, 0, 255)),
    (16, "beach", "沙滩", (250, 240, 160)),
    (17, "desert_hills", "沙漠丘陵", (210, 185, 50)),
    (18, "forest_hills", "森林丘陵", (34, 85, 28)),
    (19, "taiga_hills", "针叶林丘陵", (22, 57, 51)),
    (20, "extreme_hills_edge", "山地边缘", (114, 120, 114)),
    (21, "jungle", "丛林", (83, 123, 9)),
    (22, "jungle_hills", "丛林丘陵", (44, 66, 5)),
    (23, "jungle_edge", "丛林边缘", (98, 139, 23)),
    (24, "deep_ocean", "深海", (24, 49, 119)),
    (25, "stone_beach", "石岸", (162, 162, 132)),
    (26, "cold_beach", "寒冷沙滩", (250, 240, 192)),
    (27, "birch_forest", "桦木森林", (48, 116, 68)),
    (28, "birch_forest_hills", "桦木森林丘陵", (31, 95, 50)),
    (29, "roofed_forest", "黑森林", (32, 48, 25)),
    (30, "cold_taiga", "冷针叶林", (49, 85, 74)),
    (31, "cold_taiga_hills", "冷针叶林丘陵", (36, 63, 54)),
    (32, "mega_taiga", "巨型针叶林", (89, 102, 81)),
    (33, "mega_taiga_hills", "巨型针叶林丘陵", (69, 79, 62)),
    (34, "extreme_hills_plus_trees", "繁茂山地", (80, 112, 80)),
    (35, "savanna", "热带草原", (189, 178, 95)),
    (36, "savanna_plateau", "热带高原", (167, 157, 100)),
    (37, "mesa", "恶地", (217, 69, 21)),
    (38, "mesa_plateau_stone", "恶地高原", (176, 151, 101)),
    (39, "mesa_plateau", "繁茂恶地高原", (202, 140, 101)),
    (40, "warm_ocean", "暖水海洋", (45, 101, 174)),
    (41, "deep_warm_ocean", "暖水深海", (36, 84, 149)),
    (42, "lukewarm_ocean", "温水海洋", (52, 110, 185)),
    (43, "deep_lukewarm_ocean", "温水深海", (42, 91, 163)),
    (44, "cold_ocean", "冷水海洋", (57, 87, 156)),
    (45, "deep_cold_ocean", "冷水深海", (44, 68, 135)),
    (46, "frozen_ocean", "冻洋", (112, 166, 207)),
    (47, "deep_frozen_ocean", "冻洋深海", (75, 120, 170)),
    (48, "bamboo_jungle", "竹林", (118, 142, 20)),
    (49, "bamboo_jungle_hills", "竹林丘陵", (86, 109, 9)),
    (129, "sunflower_plains", "向日葵平原", (181, 219, 92)),
    (130, "desert_mutated", "变种沙漠", (255, 234, 95)),
    (131, "extreme_hills_mutated", "变种山地", (112, 112, 112)),
    (132, "flower_forest", "繁花森林", (45, 142, 48)),
    (133, "taiga_mutated", "变种针叶林", (22, 122, 109)),
    (134, "swampland_mutated", "变种沼泽", (63, 92, 45)),
    (140, "ice_plains_spikes", "冰刺平原", (205, 235, 255)),
    (149, "jungle_mutated", "变种丛林", (95, 140, 16)),
    (151, "jungle_edge_mutated", "变种丛林边缘", (110, 155, 30)),
    (155, "birch_forest_mutated", "高大桦木森林", (58, 126, 78)),
    (156, "birch_forest_hills_mutated", "高大桦木丘陵", (42, 105, 62)),
    (157, "roofed_forest_mutated", "变种黑森林", (42, 58, 35)),
    (158, "cold_taiga_mutated", "变种冷针叶林", (59, 95, 84)),
    (160, "redwood_taiga_mutated", "巨型云杉针叶林", (99, 112, 91)),
    (161, "redwood_taiga_hills_mutated", "巨型云杉丘陵", (79, 89, 72)),
    (162, "extreme_hills_plus_trees_mutated", "沙砾山地", (108, 128, 108)),
    (163, "savanna_mutated", "破碎热带草原", (199, 188, 105)),
    (164, "savanna_plateau_mutated", "破碎热带高原", (177, 167, 110)),
    (165, "mesa_bryce", "侵蚀恶地", (227, 79, 31)),
    (166, "mesa_plateau_stone_mutated", "变种恶地高原", (186, 161, 111)),
    (167, "mesa_plateau_mutated", "变种繁茂恶地高原", (212, 150, 111)),
    (178, "soulsand_valley", "灵魂沙峡谷", (96, 72, 64)),
    (179, "crimson_forest", "绯红森林", (120, 28, 42)),
    (180, "warped_forest", "诡异森林", (20, 130, 120)),
    (181, "basalt_deltas", "玄武岩三角洲", (74, 70, 74)),
    (182, "jagged_peaks", "尖峭山峰", (205, 218, 224)),
    (183, "frozen_peaks", "冰封山峰", (220, 240, 250)),
    (184, "snowy_slopes", "积雪山坡", (215, 232, 238)),
    (185, "grove", "雪林", (140, 175, 160)),
    (186, "meadow", "草甸", (176, 208, 108)),
    (187, "lush_caves", "繁茂洞穴", (76, 150, 58)),
    (188, "dripstone_caves", "溶洞", (120, 112, 104)),
    (189, "stony_peaks", "裸岩山峰", (170, 164, 145)),
    (190, "deep_dark", "深暗之域", (32, 36, 45)),
    (191, "mangrove_swamp", "红树林沼泽", (61, 88, 48)),
    (192, "cherry_grove", "樱花树林", (244, 176, 196)),
    (193, "pale_garden", "苍白花园", (164, 174, 160)),
    (194, "sulfur_caves", "硫磺洞穴", (188, 172, 88)),
]

BIOME_BY_ID = {biome_id: (name, label, color) for biome_id, name, label, color in BIOMES}


@dataclass
class BiomeLoadResult:
    bounds: tuple[int, int, int, int]
    step: int
    namespace: str
    dimension: str
    fingerprint: str
    image: QImage
    background: QImage | None
    original_pixels: array
    current_pixels: array
    cells_by_chunk: dict[tuple[int, int], bytes]
    supported_chunks: set[tuple[int, int]]
    editable_chunks: set[tuple[int, int]]
    readonly_chunks: set[tuple[int, int]]
    data3d_chunks: set[tuple[int, int]]
    unsupported_chunks: set[tuple[int, int]]
    draft_loaded: bool = False
    cache_hit: bool = False


def biome_color(biome_id: int) -> QColor:
    data = BIOME_BY_ID.get(int(biome_id))
    if data:
        r, g, b = data[2]
        return QColor(r, g, b)
    digest = hashlib.blake2b(str(biome_id).encode("ascii", errors="replace"), digest_size=3).digest()
    return QColor(70 + digest[0] // 2, 70 + digest[1] // 2, 70 + digest[2] // 2)


def biome_label(biome_id: int) -> str:
    data = BIOME_BY_ID.get(int(biome_id))
    if not data:
        return f"未知生物群系 {biome_id}"
    return f"{data[1]} ({data[0]})"


def biome_options() -> list[tuple[int, str]]:
    return [(biome_id, biome_label(biome_id)) for biome_id, _name, _label, _color in BIOMES]


def preview_cache_size_bytes() -> int:
    return _directory_size(BIOME_CACHE)


def clear_biome_cache() -> None:
    if BIOME_CACHE.exists():
        import shutil

        shutil.rmtree(BIOME_CACHE, ignore_errors=True)
    BIOME_CACHE.mkdir(parents=True, exist_ok=True)


def load_biome_preview(
    world_path: Path,
    original_path: Path | None,
    dimension: str,
    step: int,
    include_background: bool = False,
    terrain_cache_namespace: str | None = None,
    progress: Callable[[int, str], None] | None = None,
) -> BiomeLoadResult:
    started = time.perf_counter()
    dimension = normalize_dimension(dimension)
    requested_step = step
    step = BIOME_EDIT_STEP
    namespace = stable_world_namespace(world_path, original_path, "balanced")
    background_namespace = terrain_cache_namespace or namespace
    snapshot_started = time.perf_counter()
    chunks = _load_snapshot_chunks()
    _record_biome_stage("biome_snapshot_reuse_time", snapshot_started)
    if not chunks:
        raise RuntimeError("没有可读取的 session snapshot。请先打开存档，或重新加载区块地图以生成 snapshot。")
    supported: dict[tuple[int, int], bytes] = {}
    editable: set[tuple[int, int]] = set()
    data3d_chunks: set[tuple[int, int]] = set()
    unsupported: set[tuple[int, int]] = set()
    legacy2d_chunks = 0
    both_format_chunks = 0
    digest = hashlib.blake2b(digest_size=16)
    coords = sorted(chunks)
    decode_started = time.perf_counter()
    for index, (cx, cz) in enumerate(coords, 1):
        records = chunks[(cx, cz)]
        cells3d = _read_3d_biome_cells(records, dimension)
        cells2d = _read_legacy_2d_biome_cells(records)
        cells = cells3d if cells3d is not None else cells2d
        source = "data3d" if cells3d is not None else "legacy2d"
        if cells2d is not None:
            legacy2d_chunks += 1
        if cells2d is not None and cells3d is not None:
            both_format_chunks += 1
        digest.update(f"{cx},{cz}:".encode("ascii"))
        if cells is None:
            unsupported.add((cx, cz))
            digest.update(b"unsupported")
        else:
            supported[(cx, cz)] = cells
            editable.add((cx, cz))
            if source == "data3d":
                data3d_chunks.add((cx, cz))
            digest.update(cells)
            digest.update(source.encode("ascii"))
        if progress and (index == 1 or index % 1000 == 0 or index == len(coords)):
            progress(int(index / max(1, len(coords)) * 35), f"正在读取生物群系 {index}/{len(coords)}")
    _record_biome_stage("biome_decode_time", decode_started)

    fingerprint = digest.hexdigest()
    if not supported:
        raise RuntimeError("当前存档没有可安全编辑的 2D 或 3D 生物群系记录；未知格式已跳过。")
    supported_coords = sorted(supported)
    min_cx = min(cx for cx, _ in supported_coords)
    min_cz = min(cz for _, cz in supported_coords)
    max_cx = max(cx for cx, _ in supported_coords)
    max_cz = max(cz for _, cz in supported_coords)
    bounds = (min_cx, min_cz, max_cx, max_cz)
    tile_started = time.perf_counter()
    image, original_pixels, preview_cache_hit = _load_or_build_preview_image(
        namespace,
        dimension,
        step,
        fingerprint,
        bounds,
        supported,
        progress,
    )
    _record_biome_stage("biome_tile_build_time", tile_started)
    current_pixels = array("H", original_pixels)
    draft_started = time.perf_counter()
    draft_loaded = _apply_saved_draft(namespace, dimension, step, fingerprint, current_pixels, image.width(), image.height())
    _record_biome_stage("biome_draft_load_time", draft_started)
    if draft_loaded:
        overlay_started = time.perf_counter()
        _paint_pixels_to_image(image, current_pixels)
        _record_biome_stage("biome_overlay_compose_time", overlay_started)
    background = None
    if include_background:
        background = _build_background_from_terrain_cache(
            world_path,
            background_namespace,
            dimension,
            step,
            bounds,
            set(supported),
            progress,
        )
    if progress:
        progress(100, "生物群系加载完成")
    try:
        from . import diagnostics

        diagnostics.log("=== 生物群系加载完成 ===")
        diagnostics.log(f"biome_namespace={namespace}")
        diagnostics.log(f"biome_background_namespace={background_namespace}")
        diagnostics.log("biome_mode=edit")
        diagnostics.log(f"biome_requested_step={requested_step}")
        diagnostics.log(f"biome_edit_step={step}")
        diagnostics.log(f"biome_fingerprint={fingerprint}")
        diagnostics.log(f"biome_cache_hit={preview_cache_hit}")
        diagnostics.log(f"biome_chunks_total={len(coords)}")
        diagnostics.log(f"biome_supported_chunks={len(supported)}")
        diagnostics.log(f"biome_editable_chunks={len(editable)}")
        diagnostics.log(f"biome_legacy2d_chunks={legacy2d_chunks}")
        diagnostics.log(f"biome_data3d_chunks={len(data3d_chunks)}")
        diagnostics.log(f"biome_both_format_chunks={both_format_chunks}")
        diagnostics.log("biome_data3d_write_enabled=True")
        diagnostics.log(f"biome_unsupported_chunks={len(unsupported)}")
        diagnostics.log(f"biome_draft_loaded={draft_loaded}")
        diagnostics.log(f"biome_load_elapsed={time.perf_counter() - started:.4f}s")
    except Exception:
        pass
    return BiomeLoadResult(
        bounds=bounds,
        step=step,
        namespace=namespace,
        dimension=dimension,
        fingerprint=fingerprint,
        image=image,
        background=background,
        original_pixels=original_pixels,
        current_pixels=current_pixels,
        cells_by_chunk=supported,
        supported_chunks=set(supported),
        editable_chunks=editable,
        readonly_chunks=set(),
        data3d_chunks=data3d_chunks,
        unsupported_chunks=unsupported,
        draft_loaded=draft_loaded,
        cache_hit=preview_cache_hit,
    )


def save_biome_draft(
    namespace: str,
    dimension: str,
    step: int,
    fingerprint: str,
    width: int,
    height: int,
    original_pixels: array,
    current_pixels: array,
) -> int:
    started = time.perf_counter()
    changes: dict[str, int] = {}
    for index, value in enumerate(current_pixels):
        if value != original_pixels[index]:
            changes[str(index)] = int(value)
    path = _draft_path(namespace, dimension, step)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": BIOME_CACHE_VERSION,
        "fingerprint": fingerprint,
        "width": width,
        "height": height,
        "changes": changes,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    _record_biome_stage("biome_draft_save_time", started)
    _log_biome_value("biome_pixels_written", len(changes))
    return len(changes)


def clear_biome_draft(namespace: str, dimension: str, step: int) -> None:
    _draft_path(namespace, dimension, step).unlink(missing_ok=True)


def apply_biome_changes(
    world_path: Path,
    dimension: str,
    result: BiomeLoadResult,
    progress: Callable[[int, str], None] | None = None,
) -> tuple[int, int, set[tuple[int, int]]]:
    operation_id = None
    started = time.perf_counter()
    try:
        from . import diagnostics

        operation_id = diagnostics.log_operation_start(
            "biome_edit_save",
            {"world_path": world_path, "dimension": dimension, "step": result.step},
            "biome",
        )
    except Exception:
        pass
    changed_chunks = _changed_chunk_cells(result)
    _log_biome_value("dirty_biome_chunks", len(changed_chunks))
    if not changed_chunks:
        _record_biome_stage("biome_dirty_chunk_write_time", started)
        return 0, 0, set()
    written: dict[tuple[int, int], list[tuple[bytes, bytes]]] = {}
    skipped = 0
    written_legacy2d = 0
    written_data3d = 0
    failed_data3d = 0
    total = len(changed_chunks)
    for index, ((cx, cz), cells) in enumerate(changed_chunks.items(), 1):
        records = load_snapshot_chunk(cx, cz)
        new_records: list[tuple[bytes, bytes]] = []
        changed = False
        for suffix, value in records:
            if suffix == b"-" and len(value) >= 768:
                new_records.append((suffix, value[:512] + bytes(cells) + value[768:]))
                changed = True
                written_legacy2d += 1
            elif suffix == b"+" and len(value) > 512:
                encoded = _write_3d_biome_cells(value, bytes(cells), dimension)
                if encoded is None:
                    new_records.append((suffix, value))
                    failed_data3d += 1
                else:
                    new_records.append((suffix, encoded))
                    changed = True
                    written_data3d += 1
            else:
                new_records.append((suffix, value))
        if changed:
            written[(cx, cz)] = new_records
        else:
            skipped += 1
        if progress and (index == 1 or index % 50 == 0 or index == total):
            progress(int(index / max(1, total) * 90), f"正在写入生物群系 {index}/{total}")
    write_many_chunk_records(world_path, dimension, written)
    for (cx, cz), records in written.items():
        save_snapshot_chunk(cx, cz, records)
    result.original_pixels = array("H", result.current_pixels)
    result.cells_by_chunk.update({coords: bytes(cells) for coords, cells in changed_chunks.items() if coords in written})
    clear_biome_draft(result.namespace, result.dimension, result.step)
    if progress:
        progress(100, "生物群系写入完成")
    _record_biome_stage("biome_dirty_chunk_write_time", started)
    _log_biome_value("biome_chunks_written", len(written))
    _log_biome_value("biome_chunks_skipped", skipped)
    _log_biome_value("biome_legacy2d_records_written", written_legacy2d)
    _log_biome_value("biome_data3d_records_written", written_data3d)
    _log_biome_value("biome_data3d_records_failed", failed_data3d)
    try:
        from . import diagnostics

        if operation_id:
            diagnostics.log_operation_summary(
                operation_id,
                True,
                time.perf_counter() - started,
                {
                    "dirty_biome_chunks": len(changed_chunks),
                    "biome_chunks_written": len(written),
                    "biome_chunks_skipped": skipped,
                    "biome_legacy2d_records_written": written_legacy2d,
                    "biome_data3d_records_written": written_data3d,
                    "biome_data3d_records_failed": failed_data3d,
                },
                module="biome",
            )
    except Exception:
        pass
    return len(written), skipped, set(written)


def _load_snapshot_chunks() -> dict[tuple[int, int], list[tuple[bytes, bytes]]]:
    chunks: dict[tuple[int, int], list[tuple[bytes, bytes]]] = {}
    for path in SNAPSHOT_DIR.glob("*.pkl"):
        if path.name == "metadata.json":
            continue
        try:
            with path.open("rb") as handle:
                shard = pickle.load(handle)
        except Exception:
            continue
        if isinstance(shard, dict):
            chunks.update(shard)
    return chunks


def _read_legacy_2d_biome_cells(records: list[tuple[bytes, bytes]]) -> bytes | None:
    for suffix, value in records:
        if suffix == b"-" and len(value) >= 768:
            return bytes(value[512:768])
    return None


def _read_3d_biome_cells(records: list[tuple[bytes, bytes]], dimension: str) -> bytes | None:
    data = None
    for suffix, value in records:
        if suffix == b"+" and len(value) > 512:
            data = value
            break
    if data is None:
        return None
    try:
        heightmap, sections, _raw_sections, _section_count = _decode_3d_biomes(data, _floor_cy_for_dimension(dimension))
    except Exception:
        return None
    if not sections:
        return None
    section_keys = sorted(sections)
    cells = bytearray(256)
    for z in range(16):
        for x in range(16):
            height = heightmap[x * 16 + z]
            target_cy = height // 16
            cy = _nearest_section(section_keys, target_cy)
            if cy is None:
                return None
            local_y = max(0, min(3, (height - cy * 16) // 4))
            x4 = min(3, x // 4)
            z4 = min(3, z // 4)
            cells[z * 16 + x] = sections[cy][(x4 * 4 + local_y) * 4 + z4] & 0xFF
    return bytes(cells)


def _write_3d_biome_cells(data: bytes, cells: bytes, dimension: str) -> bytes | None:
    try:
        floor_cy = _floor_cy_for_dimension(dimension)
        heightmap, sections, raw_sections, section_count = _decode_3d_biomes(data, floor_cy)
    except Exception:
        return None
    if len(cells) < 256:
        return None
    for cy in range(floor_cy, floor_cy + max(1, section_count)):
        if cy not in sections:
            sections[cy] = [0] * 64
    section_keys = sorted(sections)
    changed_cys: set[int] = set()
    for z in range(16):
        for x in range(16):
            biome_id = int(cells[z * 16 + x]) & 0xFF
            x4 = min(3, x // 4)
            z4 = min(3, z // 4)
            for cy, section in sections.items():
                for local_y in range(4):
                    section_index = (x4 * 4 + local_y) * 4 + z4
                    if section[section_index] != biome_id:
                        section[section_index] = biome_id
                        changed_cys.add(cy)
    if not changed_cys:
        return data
    try:
        return _encode_3d_biomes(heightmap, sections, floor_cy, section_count, raw_sections, changed_cys)
    except Exception:
        return None


def _floor_cy_for_dimension(dimension: str) -> int:
    return -4 if normalize_dimension(dimension) == "minecraft:overworld" else 0


def _nearest_section(section_keys: list[int], target_cy: int) -> int | None:
    if not section_keys:
        return None
    if target_cy in section_keys:
        return target_cy
    lower = [cy for cy in section_keys if cy <= target_cy]
    if lower:
        return lower[-1]
    return section_keys[0]


def _decode_3d_biomes(data: bytes, floor_cy: int) -> tuple[list[int], dict[int, list[int]], dict[int, bytes], int]:
    if len(data) < 512:
        raise ValueError("3D biome record is too short")
    heightmap = list(struct.unpack_from("<256h", data, 0))
    offset = 512
    cy = floor_cy
    sections: dict[int, list[int]] = {}
    raw_sections: dict[int, bytes] = {}
    section_count = 0
    while offset < len(data):
        section_start = offset
        offset, bits_per_value, indices = _decode_packed_array_sampled_4(data, offset)
        section_count += 1
        if bits_per_value == 0:
            if offset + 4 > len(data):
                break
            value = struct.unpack_from("<I", data, offset)[0]
            offset += 4
            sections[cy] = [int(value)] * 64
        elif bits_per_value > 0:
            if indices is None or offset + 4 > len(data):
                break
            palette_len = struct.unpack_from("<I", data, offset)[0]
            offset += 4
            palette_bytes = palette_len * 4
            if palette_len <= 0 or offset + palette_bytes > len(data):
                break
            palette = struct.unpack_from(f"<{palette_len}i", data, offset)
            offset += palette_bytes
            section: list[int] = []
            for index in indices:
                section.append(int(palette[index]) if 0 <= index < palette_len else 0)
            sections[cy] = section
        raw_sections[cy] = data[section_start:offset]
        cy += 1
    return heightmap, sections, raw_sections, max(section_count, 25)


def _encode_3d_biomes(
    heightmap: list[int],
    sections: dict[int, list[int]],
    floor_cy: int,
    section_count: int,
    raw_sections: dict[int, bytes] | None = None,
    changed_cys: set[int] | None = None,
) -> bytes:
    encoded = bytearray(struct.pack("<256h", *[max(-32768, min(32767, int(value))) for value in heightmap[:256]]))
    for cy in range(floor_cy, floor_cy + max(1, section_count)):
        if changed_cys is not None and cy not in changed_cys and raw_sections and cy in raw_sections:
            encoded.extend(raw_sections[cy])
            continue
        section = sections.get(cy)
        if not section:
            encoded.extend(b"\xff")
            continue
        palette = sorted(set(int(value) for value in section))
        if len(palette) == 1:
            encoded.extend(b"\x01")
            encoded.extend(struct.pack("<I", palette[0] & 0xFFFFFFFF))
            continue
        palette_index = {value: index for index, value in enumerate(palette)}
        encoded.extend(_encode_packed_biome_section(section, palette_index))
        encoded.extend(struct.pack("<I", len(palette)))
        for value in palette:
            encoded.extend(struct.pack("<i", int(value)))
    return bytes(encoded)


def _encode_packed_biome_section(section: list[int], palette_index: dict[int, int]) -> bytes:
    max_index = max(palette_index.values()) if palette_index else 0
    bits_per_value = max(int(max_index).bit_length(), 1)
    if bits_per_value == 7:
        bits_per_value = 8
    elif 9 <= bits_per_value <= 15:
        bits_per_value = 16
    values_per_word = 32 // bits_per_value
    word_count = -(-4096 // values_per_word)
    words = [0] * word_count
    mask = (1 << bits_per_value) - 1
    for x in range(16):
        for y in range(16):
            for z in range(16):
                section_index = ((x // 4) * 4 + (y // 4)) * 4 + (z // 4)
                value = palette_index.get(int(section[section_index]), 0) & mask
                flat_index = (x * 16 + z) * 16 + y
                word_index = flat_index // values_per_word
                bit_index = (flat_index % values_per_word) * bits_per_value
                words[word_index] |= value << bit_index
    return bytes([bits_per_value << 1]) + struct.pack(f"<{word_count}I", *words)


def _decode_packed_array_sampled_4(data: bytes, offset: int) -> tuple[int, int, list[int] | None]:
    if offset >= len(data):
        raise ValueError("packed array header missing")
    header = data[offset]
    if header >= 128:
        header -= 256
    bits_per_value = header >> 1
    offset += 1
    if bits_per_value <= 0:
        return offset, bits_per_value, None
    values_per_word = 32 // bits_per_value
    if values_per_word <= 0:
        raise ValueError("invalid packed array bit width")
    word_count = -(-4096 // values_per_word)
    byte_count = word_count * 4
    if offset + byte_count > len(data):
        raise ValueError("packed array data truncated")
    words = struct.unpack_from(f"<{word_count}I", data, offset)
    offset += byte_count
    mask = (1 << bits_per_value) - 1
    sampled: list[int] = []
    for x in range(0, 16, 4):
        for y in range(0, 16, 4):
            for z in range(0, 16, 4):
                flat_index = (x * 16 + z) * 16 + y
                word = words[flat_index // values_per_word]
                bit_index = (flat_index % values_per_word) * bits_per_value
                sampled.append((word >> bit_index) & mask)
    return offset, bits_per_value, sampled


def _load_or_build_preview_image(
    namespace: str,
    dimension: str,
    step: int,
    fingerprint: str,
    bounds: tuple[int, int, int, int],
    supported: dict[tuple[int, int], bytes],
    progress: Callable[[int, str], None] | None = None,
) -> tuple[QImage, array, bool]:
    cache_path = _preview_path(namespace, dimension, step, fingerprint)
    meta_path = cache_path.with_suffix(".json")
    pixels_path = cache_path.with_suffix(".pixels")
    chunk_pixels = max(1, 16 // step)
    min_cx, min_cz, max_cx, max_cz = bounds
    width = (max_cx - min_cx + 1) * chunk_pixels
    height = (max_cz - min_cz + 1) * chunk_pixels
    if width * height > 80_000_000:
        raise RuntimeError(
            f"生物群系预览范围过大：{width}x{height} 像素。请先选择更低精度，例如 8x8 或 16x16 方块/像素。"
        )
    cached = _load_cached_preview(cache_path, meta_path, pixels_path, width, height)
    if cached is not None:
        image, original_pixels = cached
        _log_biome_value("biome_preview_cache_hit", True)
        return image, original_pixels, True
    _log_biome_value("biome_preview_cache_hit", False)
    original_pixels = array("H", [NO_BIOME]) * (width * height)
    for index, ((cx, cz), cells) in enumerate(sorted(supported.items()), 1):
        ox = (cx - min_cx) * chunk_pixels
        oz = (cz - min_cz) * chunk_pixels
        for pz in range(chunk_pixels):
            for px in range(chunk_pixels):
                original_pixels[(oz + pz) * width + ox + px] = _sample_cells(cells, px * step, pz * step, step)
        if progress and (index == 1 or index % 1000 == 0 or index == len(supported)):
            progress(35 + int(index / max(1, len(supported)) * 35), f"正在生成生物群系预览 {index}/{len(supported)}")
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    _paint_pixels_to_image(image, original_pixels)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(cache_path), "PNG")
    pixels_path.write_bytes(original_pixels.tobytes())
    meta_path.write_text(
        json.dumps(
            {
                "version": BIOME_CACHE_VERSION,
                "width": width,
                "height": height,
                "pixel_format": "uint16-native",
                "pixel_bytes": len(original_pixels) * original_pixels.itemsize,
                "created": time.time(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return image, original_pixels, False


def _load_cached_preview(cache_path: Path, meta_path: Path, pixels_path: Path, width: int, height: int) -> tuple[QImage, array] | None:
    if not (cache_path.exists() and meta_path.exists() and pixels_path.exists()):
        _log_biome_value("biome_preview_cache_miss_reason", "missing_file")
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("version") != BIOME_CACHE_VERSION:
            _log_biome_value("biome_preview_cache_miss_reason", "version_mismatch")
            return None
        if meta.get("width") != width or meta.get("height") != height:
            _log_biome_value("biome_preview_cache_miss_reason", "size_mismatch")
            return None
        expected_bytes = width * height * array("H").itemsize
        if int(meta.get("pixel_bytes", 0)) != expected_bytes:
            _log_biome_value("biome_preview_cache_miss_reason", "pixel_meta_mismatch")
            return None
        raw_pixels = pixels_path.read_bytes()
        if len(raw_pixels) != expected_bytes:
            _log_biome_value("biome_preview_cache_miss_reason", "pixel_size_mismatch")
            return None
        image = QImage(str(cache_path))
        if image.isNull() or image.width() != width or image.height() != height:
            _log_biome_value("biome_preview_cache_miss_reason", "image_invalid")
            return None
        original_pixels = array("H")
        original_pixels.frombytes(raw_pixels)
        touch_cache_file(cache_path)
        touch_cache_file(meta_path)
        touch_cache_file(pixels_path)
        _log_biome_value("biome_preview_cache_miss_reason", "none")
        return image.convertToFormat(QImage.Format.Format_RGBA8888), original_pixels
    except Exception as exc:
        _log_biome_value("biome_preview_cache_miss_reason", f"error:{type(exc).__name__}")
        return None


def _paint_pixels_to_image(image: QImage, pixels: array) -> None:
    image.fill(QColor(0, 0, 0, 0))
    for y in range(image.height()):
        for x in range(image.width()):
            biome_id = pixels[y * image.width() + x]
            if biome_id == NO_BIOME:
                image.setPixelColor(x, y, UNSUPPORTED_BIOME_COLOR)
                continue
            image.setPixelColor(x, y, biome_color(biome_id))


def _sample_cells(cells: bytes, start_x: int, start_z: int, step: int) -> int:
    values = []
    for z in range(start_z, min(16, start_z + step)):
        for x in range(start_x, min(16, start_x + step)):
            values.append(cells[z * 16 + x])
    if not values:
        return NO_BIOME
    return Counter(values).most_common(1)[0][0]


def _changed_chunk_cells(result: BiomeLoadResult) -> dict[tuple[int, int], bytearray]:
    min_cx, min_cz, max_cx, max_cz = result.bounds
    chunk_pixels = max(1, 16 // result.step)
    width = result.image.width()
    dirty_candidates: set[tuple[int, int]] = set()
    for index, biome_id in enumerate(result.current_pixels):
        if biome_id == result.original_pixels[index] or biome_id == NO_BIOME:
            continue
        px = index % width
        py = index // width
        cx = min_cx + px // chunk_pixels
        cz = min_cz + py // chunk_pixels
        if (cx, cz) in result.editable_chunks and (cx, cz) in result.cells_by_chunk:
            dirty_candidates.add((cx, cz))
    _log_biome_value("dirty_biome_tiles", len({(cx // 16, cz // 16) for cx, cz in dirty_candidates}))
    changed: dict[tuple[int, int], bytearray] = {}
    for cx, cz in sorted(dirty_candidates):
        cells = bytearray(result.cells_by_chunk[(cx, cz)])
        dirty = False
        ox = (cx - min_cx) * chunk_pixels
        oz = (cz - min_cz) * chunk_pixels
        for pz in range(chunk_pixels):
            for px in range(chunk_pixels):
                index = (oz + pz) * width + ox + px
                biome_id = result.current_pixels[index]
                original_id = result.original_pixels[index]
                if biome_id == NO_BIOME or biome_id == original_id:
                    continue
                for z in range(pz * result.step, min(16, (pz + 1) * result.step)):
                    for x in range(px * result.step, min(16, (px + 1) * result.step)):
                        if (cx, cz) in result.data3d_chunks:
                            gx = (x // 4) * 4
                            gz = (z // 4) * 4
                            for unit_z in range(gz, min(16, gz + 4)):
                                for unit_x in range(gx, min(16, gx + 4)):
                                    cells[unit_z * 16 + unit_x] = int(biome_id) & 0xFF
                        else:
                            cells[z * 16 + x] = int(biome_id) & 0xFF
                        dirty = True
        if dirty:
            changed[(cx, cz)] = cells
    return changed


def _build_background_from_terrain_cache(
    world_path: Path,
    namespace: str,
    dimension: str,
    step: int,
    bounds: tuple[int, int, int, int],
    supported_chunks: set[tuple[int, int]],
    progress: Callable[[int, str], None] | None = None,
) -> QImage:
    started = time.perf_counter()
    min_cx, min_cz, max_cx, max_cz = bounds
    chunk_pixels = max(1, 16 // step)
    image = QImage((max_cx - min_cx + 1) * chunk_pixels, (max_cz - min_cz + 1) * chunk_pixels, QImage.Format.Format_RGBA8888)
    image.fill(QColor(0, 0, 0, 0))
    dimension_key = normalize_dimension(dimension).replace("minecraft:", "").replace(":", "_")
    source_steps = _terrain_cache_steps(namespace, dimension_key)
    cache_hits = 0
    cache_misses = 0
    generated_regions = 0
    incomplete_regions = 0
    generate_started = time.perf_counter()
    renderer: RawBedrockRenderer | None = None
    painter = QPainter(image)
    try:
        region_coords = {
            (cx // POSITION_REGION_CHUNKS, cz // POSITION_REGION_CHUNKS)
            for cx in range(min_cx, max_cx + 1)
            for cz in range(min_cz, max_cz + 1)
        }
        total = len(region_coords)
        for index, (rx, rz) in enumerate(sorted(region_coords), 1):
            region_image = None
            region_step = None
            region_image, region_step = _load_cached_terrain_region(namespace, dimension_key, source_steps, rx, rz)
            if region_image is not None and region_step is not None:
                if _terrain_region_has_missing_supported_chunks(region_image, rx, rz, region_step, supported_chunks):
                    incomplete_regions += 1
                    cache_misses += 1
                    preferred_step = region_step
                    if renderer is None:
                        renderer = RawBedrockRenderer.from_world_path(
                            world_path,
                            dimension,
                            cache_write_enabled=True,
                            cache_namespace=namespace,
                        )
                    _generate_terrain_region(renderer, rx, rz, preferred_step)
                    renderer._flush_position_region_cache()
                    region_image, region_step = _load_cached_terrain_region(namespace, dimension_key, source_steps, rx, rz)
                    if region_image is not None and region_step is not None:
                        generated_regions += 1
                else:
                    cache_hits += 1
            else:
                cache_misses += 1
                preferred_step = source_steps[0] if source_steps else step
                if renderer is None:
                    renderer = RawBedrockRenderer.from_world_path(
                        world_path,
                        dimension,
                        cache_write_enabled=True,
                        cache_namespace=namespace,
                    )
                _generate_terrain_region(renderer, rx, rz, preferred_step)
                renderer._flush_position_region_cache()
                region_image, region_step = _load_cached_terrain_region(namespace, dimension_key, source_steps, rx, rz)
                if region_image is not None and region_step is not None:
                    generated_regions += 1
            if region_image is None or region_step is None:
                continue
            source_chunk_pixels = max(1, 16 // region_step)
            src_min_cx = rx * POSITION_REGION_CHUNKS
            src_min_cz = rz * POSITION_REGION_CHUNKS
            src_max_cx = src_min_cx + POSITION_REGION_CHUNKS - 1
            src_max_cz = src_min_cz + POSITION_REGION_CHUNKS - 1
            clip_min_cx = max(min_cx, src_min_cx)
            clip_min_cz = max(min_cz, src_min_cz)
            clip_max_cx = min(max_cx, src_max_cx)
            clip_max_cz = min(max_cz, src_max_cz)
            if clip_min_cx > clip_max_cx or clip_min_cz > clip_max_cz:
                continue
            source_x = (clip_min_cx - src_min_cx) * source_chunk_pixels
            source_y = (clip_min_cz - src_min_cz) * source_chunk_pixels
            source_w = (clip_max_cx - clip_min_cx + 1) * source_chunk_pixels
            source_h = (clip_max_cz - clip_min_cz + 1) * source_chunk_pixels
            target_x = (clip_min_cx - min_cx) * chunk_pixels
            target_y = (clip_min_cz - min_cz) * chunk_pixels
            target_w = (clip_max_cx - clip_min_cx + 1) * chunk_pixels
            target_h = (clip_max_cz - clip_min_cz + 1) * chunk_pixels
            painter.drawImage(
                target_x,
                target_y,
                region_image.copy(source_x, source_y, source_w, source_h).scaled(target_w, target_h),
            )
            if progress and (index == 1 or index % 20 == 0 or index == total):
                progress(70 + int(index / max(1, total) * 20), f"正在加载区块背景 {index}/{total}")
    finally:
        painter.end()
        if renderer is not None:
            renderer.close()
    elapsed = time.perf_counter() - started
    _record_biome_stage("biome_background_cache_load_time", started)
    _log_biome_value("background_load_from_terrain_cache_time", f"{elapsed:.4f}s")
    _log_biome_value("background_generate_visible_tiles_time", f"{time.perf_counter() - generate_started:.4f}s")
    _log_biome_value("background_tiles_cache_hit", cache_hits)
    _log_biome_value("background_tiles_cache_miss", cache_misses)
    _log_biome_value("background_tiles_generated", generated_regions)
    _log_biome_value("background_tiles_incomplete", incomplete_regions)
    return image


def _load_cached_terrain_region(
    namespace: str,
    dimension_key: str,
    source_steps: list[int],
    rx: int,
    rz: int,
) -> tuple[QImage | None, int | None]:
    for candidate_step in source_steps:
        path = _terrain_region_cache_path(namespace, dimension_key, candidate_step, rx, rz)
        if not path.exists():
            continue
        candidate = QImage(str(path))
        tile_size = max(1, 16 // candidate_step)
        expected = POSITION_REGION_CHUNKS * tile_size
        if candidate.isNull() or candidate.width() != expected or candidate.height() != expected:
            continue
        touch_cache_file(path)
        return candidate.convertToFormat(QImage.Format.Format_RGBA8888), candidate_step
    return None, None


def _generate_terrain_region(renderer: RawBedrockRenderer, rx: int, rz: int, step: int) -> None:
    origin_cx = rx * POSITION_REGION_CHUNKS
    origin_cz = rz * POSITION_REGION_CHUNKS
    for cz in range(origin_cz, origin_cz + POSITION_REGION_CHUNKS):
        for cx in range(origin_cx, origin_cx + POSITION_REGION_CHUNKS):
            renderer.render_chunk_top_first(cx, cz, step)


def _terrain_region_has_missing_supported_chunks(
    image: QImage,
    rx: int,
    rz: int,
    step: int,
    supported_chunks: set[tuple[int, int]],
) -> bool:
    if image.isNull() or not supported_chunks:
        return False
    chunk_pixels = max(1, 16 // step)
    origin_cx = rx * POSITION_REGION_CHUNKS
    origin_cz = rz * POSITION_REGION_CHUNKS
    for cx, cz in supported_chunks:
        if not (origin_cx <= cx < origin_cx + POSITION_REGION_CHUNKS and origin_cz <= cz < origin_cz + POSITION_REGION_CHUNKS):
            continue
        start_x = (cx - origin_cx) * chunk_pixels
        start_y = (cz - origin_cz) * chunk_pixels
        has_color = False
        for py in range(start_y, min(start_y + chunk_pixels, image.height())):
            for px in range(start_x, min(start_x + chunk_pixels, image.width())):
                if image.pixelColor(px, py).alpha() > 0:
                    has_color = True
                    break
            if has_color:
                break
        if not has_color:
            return True
    return False


def _terrain_cache_steps(namespace: str, dimension_key: str) -> list[int]:
    preferred = [1, 2, 4, 8, 16]
    base = MAP_CACHE / "position_regions" / namespace / dimension_key / f"v{POSITION_REGION_CACHE_VERSION}"
    existing = [step for step in preferred if (base / f"step_{step}").exists()]
    return existing or preferred


def _terrain_region_cache_path(namespace: str, dimension_key: str, step: int, rx: int, rz: int) -> Path:
    return (
        MAP_CACHE
        / "position_regions"
        / namespace
        / dimension_key
        / f"v{POSITION_REGION_CACHE_VERSION}"
        / f"step_{step}"
        / f"{rx}_{rz}.png"
    )


def _record_biome_stage(name: str, started: float) -> None:
    try:
        from . import diagnostics

        diagnostics.record_stage(name, time.perf_counter() - started)
    except Exception:
        pass


def _log_biome_value(name: str, value: object) -> None:
    try:
        from . import diagnostics

        diagnostics.log(f"{name}={value}")
    except Exception:
        pass


def _preview_path(namespace: str, dimension: str, step: int, fingerprint: str) -> Path:
    dimension_key = normalize_dimension(dimension).replace("minecraft:", "").replace(":", "_")
    return BIOME_CACHE / "previews" / namespace / dimension_key / f"step_{step}" / f"{fingerprint}.png"


def _draft_path(namespace: str, dimension: str, step: int) -> Path:
    dimension_key = normalize_dimension(dimension).replace("minecraft:", "").replace(":", "_")
    return BIOME_CACHE / "drafts" / namespace / dimension_key / f"step_{step}.json"


def _apply_saved_draft(namespace: str, dimension: str, step: int, fingerprint: str, pixels: array, width: int, height: int) -> bool:
    path = _draft_path(namespace, dimension, step)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != BIOME_CACHE_VERSION:
            return False
        if data.get("fingerprint") != fingerprint or int(data.get("width", 0)) != width or int(data.get("height", 0)) != height:
            return False
        changes = data.get("changes", {})
        if not isinstance(changes, dict):
            return False
        for key, value in changes.items():
            index = int(key)
            if 0 <= index < len(pixels):
                pixels[index] = int(value)
        return bool(changes)
    except Exception:
        return False


def _directory_size(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for file_path in path.rglob("*"):
        if file_path.is_file():
            try:
                total += file_path.stat().st_size
            except OSError:
                pass
    return total
