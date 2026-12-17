"""The writer owns primary blocks only. Keep every extra storage byte intact."""
from core.bedrock_nbt import CompoundTag, IntTag, StringTag
from core.block_editor import _encode_storage, _parse_storage, encode_subchunk


def air_layer(layer):
    if len(layer.indices) != 4096:
        return False
    for slot in set(layer.indices):
        if not 0 <= slot < len(layer.palette):
            return False
        root = layer.palette[slot].compound
        if (type(root.get("name")) is not StringTag or root["name"].py_str != "minecraft:air"
                or type(root.get("states")) is not CompoundTag or root["states"]
                or type(root.get("version")) is not IntTag or root["version"].py_int < 0):
            return False
    return True


def writable_storage(subchunk, cy):
    return (subchunk.version == 9 and subchunk.cy == cy and bool(subchunk.storages)
            and all(air_layer(extra) for extra in subchunk.storages[1:]))


def _tail(raw):
    # v9's three-byte header includes the number of storage layers. Preserve
    # even non-minimal bit widths, unused tags and padding in secondary layers.
    return _parse_storage(raw[3:])[1]


def encode_primary(subchunk, original):
    if len(subchunk.storages) == 1:
        return encode_subchunk(subchunk)
    if original is None or not writable_storage(subchunk, subchunk.cy):
        raise ValueError("不能改写附加存储层。")
    return original[:3] + _encode_storage(subchunk.storages[0]) + _tail(original)


def unchanged_storage(before, after, old, new):
    return (before[:3] == after[:3]
            and old.storages[0].runtime_flag == new.storages[0].runtime_flag
            and (len(old.storages) == 1 or _tail(before) == _tail(after)))
