"""Batch sampling for trusted plugins. Never open a source or working DB directly."""
from pathlib import Path
import shutil
import struct
import tempfile

from core.bedrock_db import DIMENSION_IDS, make_chunk_key
from core.block_editor import AIR_BLOCKS, _decode_indices, _parse_storage, parse_subchunk
from core.leveldb_backend import open_leveldb
from core.plugin_baseline_files import (
    _copy_ignore, _directory_size, _exclusive_existing_lock, _optional_context, _reject_symlinks,
)
from core.plugin_contract import PluginHostAPIError, _parse_position, _state_from_palette
from core.plugin_storage import air_layer
from core.world_changes import exclusive_world, revision

LIMIT = 4096
MAX_SLICE_SIZE = (64, 16, 64)


def context(api):
    session = api._session_provider()
    info = getattr(session, "info", None)
    if not info or not getattr(info, "safe_operation_mode", False):
        raise PluginHostAPIError("UNSAFE_SESSION", "请以安全操作模式打开目标世界。")
    if Path(info.world_path).resolve() == Path(info.original_path).resolve():
        raise PluginHostAPIError("UNSAFE_SESSION", "只能检查独立的工作副本。")
    current = api.get_session_info()
    if current["session_id"] != api._session_id(info) or current["dimension"] not in DIMENSION_IDS:
        raise PluginHostAPIError("SESSION_CHANGED", "世界或维度发生变化，无法取样。")
    return {"session_id": current["session_id"], "dimension": current["dimension"],
            "revision": revision(info.world_path)}


def _raw_subchunk(db, dim, cx, cy, cz):
    key = make_chunk_key(cx, cz, dim, b"/" + struct.pack("b", cy))
    try:
        return db.get(key)
    except KeyError:
        return None


def _primary_storage(db, dim, cx, cy, cz):
    raw = _raw_subchunk(db, dim, cx, cy, cz)
    reason = "子区块缺失"
    storage = None
    if raw:
        try:
            chunk = parse_subchunk(raw, cy)
            if chunk.cy != cy or not chunk.storages:
                reason = "子区块坐标或层数异常"
            elif not all(air_layer(extra) for extra in chunk.storages[1:]):
                reason = "附加存储层存在非空气或未知状态"
            else:
                storage = chunk.storages[0]
        except Exception:
            reason = "子区块无法解析"
    return storage, reason


def _read(db, dim, positions):
    groups = {}
    for x, y, z in positions:
        groups.setdefault((x//16, y//16, z//16), []).append((x,y,z))
    output = {}
    for (cx, cy, cz), group in groups.items():
        storage, reason = _primary_storage(db, dim, cx, cy, cz)
        for x, y, z in group:
            row = {"pos": [x,y,z]}
            if storage is None:
                row["unknown"] = reason
            else:
                try:
                    slot = storage.indices[(x & 15)*256 + (z & 15)*16 + (y & 15)]
                    if not 0 <= slot < len(storage.palette):
                        raise ValueError("palette")
                    row["state"] = _state_from_palette(storage.palette[slot])
                except Exception:
                    row["unknown"] = "调色板状态无效"
            output[x,y,z] = row
    return [output[p] for p in positions]


def _in_bounds(x, y, z):
    return max(abs(x), abs(z)) <= 30000000 and -2048 <= y <= 2047


def sample(api, positions, expected):
    if not isinstance(positions, list) or not 1 <= len(positions) <= LIMIT:
        raise PluginHostAPIError("INVALID_SAMPLES", "单次取样需要 1 至 4096 个坐标。")
    coords = [_parse_position(p, "pos") for p in positions]
    if not all(_in_bounds(*pos) for pos in coords):
        raise PluginHostAPIError("INVALID_POSITION", "取样位置超出支持范围。")

    rows = _isolated_read(api, expected, lambda db, dim: _read(db, dim, coords))
    return {"context": expected, "blocks": rows}


def _isolated_read(api, expected, reader):
    def check():
        if context(api) != expected:
            raise PluginHostAPIError("SESSION_CHANGED", "取样期间工作副本或维度已变化，请重新检查。")

    session = api._require_safe_session()
    check()
    info = session.info
    world = Path(info.world_path).resolve()
    marker = api._session_marker(info)
    api._validate_world_layout(world)
    try:
        with tempfile.TemporaryDirectory(prefix="bw-sample-") as tmp:
            target = Path(tmp) / "db"
            with _optional_context(getattr(session, "lock", None)), exclusive_world(world):
                check()
                api._ensure_same_safe_session(session, marker)
                _reject_symlinks(world / "db")
                with _exclusive_existing_lock(world / "db" / "LOCK"):
                    if shutil.disk_usage(tmp).free < _directory_size(world / "db"):
                        raise PluginHostAPIError("INSUFFICIENT_DISK_SPACE", "临时目录空间不足，无法复制数据库。")
                    shutil.copytree(world / "db", target, ignore=_copy_ignore)
                check()
            db = open_leveldb(target, create_if_missing=False)
            try:
                result = reader(db, DIMENSION_IDS[expected["dimension"]])
            finally:
                db.close()
    except PluginHostAPIError:
        raise
    except Exception as exc:
        raise PluginHostAPIError("SAMPLE_FAILED", "无法读取隔离数据库，请检查可用空间、存档格式和占用情况。") from exc
    check()
    return result


def block_slice(api, origin, size, expected, *, reader=None):
    start = _parse_position(origin, "origin")
    shape = _parse_position(size, "size")
    if any(not 1 <= n <= limit for n, limit in zip(shape, MAX_SLICE_SIZE)):
        raise PluginHostAPIError("INVALID_SLICE_SIZE", "切片尺寸必须在 1×1×1 至 64×16×64 之间。")
    stop = tuple(a + n for a, n in zip(start, shape))
    last = tuple(end - 1 for end in stop)
    if not _in_bounds(*start) or not _in_bounds(*last):
        raise PluginHostAPIError("INVALID_POSITION", "切片超出支持范围。")

    def read(db, dim):
        names = {}
        width, height, depth = shape
        indices = [-1] * (width * height * depth)
        for cy, ys in _segments(start[1], stop[1]):
            for cz, zs in _segments(start[2], stop[2]):
                for cx, xs in _segments(start[0], stop[0]):
                    layers = _preview_layers(_raw_subchunk(db, dim, cx, cy, cz), cy)
                    if not layers:
                        continue
                    for y in ys:
                        for z in zs:
                            row = ((y - start[1]) * depth + z - start[2]) * width
                            offset = (z & 15) * 16 + (y & 15)
                            for x in xs:
                                cell = (x & 15) * 256 + offset
                                name = _visible_name(layers, cell)
                                if name is not None:
                                    indices[row + x - start[0]] = names.setdefault(name, len(names))
        return {"context": expected, "origin": list(start), "size": list(shape),
                "palette": list(names), "indices": indices}

    return reader(read) if reader is not None else _isolated_read(api, expected, read)


def _segments(start, stop):
    for chunk in range(start // 16, (stop - 1) // 16 + 1):
        yield chunk, range(max(start, chunk * 16), min(stop, chunk * 16 + 16))


def _preview_layers(raw, cy):
    if not raw:
        return []
    try:
        try:
            chunk = parse_subchunk(raw, cy)
            storages = chunk.storages if chunk.cy == cy else []
        except ValueError:
            storages = _recover_preview_layers(raw, cy)
        return [(storage, {}) for storage in storages]
    except Exception:
        return []


def _recover_preview_layers(raw, cy):
    """Keep malformed secondary slots local to preview. Never repair or write the data."""
    if raw[0] not in (8, 9) or raw[1] < 2:
        return []
    if raw[0] == 9 and raw[2] != (cy & 255):
        return []
    primary, payload = _parse_storage(raw[3 if raw[0] == 9 else 2:])
    layers = [primary]
    for _ in range(1, raw[1]):
        # The strict parser rejects a whole layer on one out-of-range slot.
        # Parse its palette separately and keep the original indices for per-cell checks.
        bits = payload[0] >> 1
        if bits not in (0, 1, 2, 3, 4, 5, 6, 8, 16):
            return []
        per_word = 32 // bits if bits else 0
        length = 4 * ((4095 // per_word) + 1) if bits else 0
        indices = _decode_indices(payload[1:1 + length], bits)
        storage, payload = _parse_storage(payload[:1] + bytes(length) + payload[1 + length:])
        storage.indices = indices
        layers.append(storage)
    return [] if payload else layers


def _visible_name(layers, cell):
    for storage, cache in layers:
        if cell >= len(storage.indices):
            return None
        slot = storage.indices[cell]
        if not 0 <= slot < len(storage.palette):
            return None
        if slot not in cache:
            try:
                cache[slot] = _state_from_palette(storage.palette[slot])["name"]
            except Exception:
                cache[slot] = None
        name = cache[slot]
        if name not in AIR_BLOCKS:
            return name
    return "minecraft:air"
