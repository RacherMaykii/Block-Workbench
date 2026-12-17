from __future__ import annotations

import struct
from dataclasses import dataclass
from io import BytesIO
from typing import Any, Iterable


TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12


class NBTError(ValueError):
    pass


class Tag:
    tag_id = -1

    def payload_bytes(self) -> bytes:
        raise NotImplementedError

    def save_to(self, buffer, compressed: bool = False, little_endian: bool = True) -> None:
        buffer.write(self.payload_bytes())


class NumericTag(Tag):
    fmt = ""

    def __init__(self, value: int | float = 0):
        self.value = value

    @property
    def py_int(self) -> int:
        return int(self.value)

    @property
    def py_float(self) -> float:
        return float(self.value)

    def payload_bytes(self) -> bytes:
        return struct.pack("<" + self.fmt, self.value)

    def __int__(self) -> int:
        return int(self.value)

    def __float__(self) -> float:
        return float(self.value)

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.value!r})"


class ByteTag(NumericTag):
    tag_id = TAG_BYTE
    fmt = "b"


class ShortTag(NumericTag):
    tag_id = TAG_SHORT
    fmt = "h"


class IntTag(NumericTag):
    tag_id = TAG_INT
    fmt = "i"


class LongTag(NumericTag):
    tag_id = TAG_LONG
    fmt = "q"


class FloatTag(NumericTag):
    tag_id = TAG_FLOAT
    fmt = "f"


class DoubleTag(NumericTag):
    tag_id = TAG_DOUBLE
    fmt = "d"


class StringTag(Tag):
    tag_id = TAG_STRING

    def __init__(self, value: str = ""):
        self.value = str(value)

    @property
    def py_str(self) -> str:
        return self.value

    def payload_bytes(self) -> bytes:
        raw = self.value.encode("utf-8", errors="surrogateescape")
        return struct.pack("<H", len(raw)) + raw

    def __str__(self) -> str:
        return self.value

    def __repr__(self) -> str:
        return f"StringTag({self.value!r})"


class ByteArrayTag(Tag):
    tag_id = TAG_BYTE_ARRAY

    def __init__(self, value: bytes | bytearray | Iterable[int] = b""):
        self.value = bytes(value)

    @property
    def py_data(self) -> bytes:
        return self.value

    def payload_bytes(self) -> bytes:
        return struct.pack("<i", len(self.value)) + self.value

    def __bytes__(self) -> bytes:
        return self.value

    def __len__(self) -> int:
        return len(self.value)

    def __iter__(self):
        return iter(self.value)


class IntArrayTag(Tag):
    tag_id = TAG_INT_ARRAY

    def __init__(self, value: Iterable[int] = ()):
        self.value = [int(item) for item in value]

    def payload_bytes(self) -> bytes:
        return struct.pack("<i", len(self.value)) + b"".join(struct.pack("<i", item) for item in self.value)

    def __iter__(self):
        return iter(self.value)

    def __len__(self) -> int:
        return len(self.value)


class LongArrayTag(Tag):
    tag_id = TAG_LONG_ARRAY

    def __init__(self, value: Iterable[int] = ()):
        self.value = [int(item) for item in value]

    def payload_bytes(self) -> bytes:
        return struct.pack("<i", len(self.value)) + b"".join(struct.pack("<q", item) for item in self.value)

    def __iter__(self):
        return iter(self.value)

    def __len__(self) -> int:
        return len(self.value)


class ListTag(list, Tag):
    tag_id = TAG_LIST

    def __init__(self, value: Iterable[Any] = (), element_type: int | None = None):
        super().__init__(value)
        self.element_type = element_type

    def payload_bytes(self) -> bytes:
        element_type = self.element_type
        if element_type is None:
            element_type = self[0].tag_id if self else TAG_END
        return bytes([element_type]) + struct.pack("<i", len(self)) + b"".join(_payload_bytes(item) for item in self)


class CompoundTag(dict, Tag):
    tag_id = TAG_COMPOUND

    @property
    def py_dict(self) -> dict[str, Any]:
        return dict(self)

    def payload_bytes(self) -> bytes:
        out = bytearray()
        for key, value in self.items():
            out.append(_tag_id(value))
            out.extend(_write_string(str(key)))
            out.extend(_payload_bytes(value))
        out.append(TAG_END)
        return bytes(out)

    def get_string(self, key: str, default: str = "") -> StringTag:
        value = self.get(key)
        return value if isinstance(value, StringTag) else StringTag(default)

    def get_short(self, key: str, default: int = 0) -> ShortTag:
        value = self.get(key)
        return value if isinstance(value, ShortTag) else ShortTag(default)

    def get_compound(self, key: str, default: Any | None = None) -> "CompoundTag":
        value = self.get(key)
        if isinstance(value, CompoundTag):
            return value
        return default if default is not None else CompoundTag()


@dataclass
class NamedTag:
    compound: CompoundTag
    name: str = ""

    def save_to(self, buffer, compressed: bool = False, little_endian: bool = True) -> None:
        buffer.write(bytes([TAG_COMPOUND]))
        buffer.write(_write_string(self.name))
        buffer.write(self.compound.payload_bytes())


class ReadContext:
    def __init__(self) -> None:
        self.offset = 0


def load(data: bytes, compressed: bool = False, little_endian: bool = True, string_decoder=None) -> NamedTag:
    reader = _Reader(data)
    tag_id = reader.u8()
    if tag_id != TAG_COMPOUND:
        raise NBTError(f"Root tag must be compound, got {tag_id}.")
    name = reader.string()
    compound = reader.compound()
    return NamedTag(compound, name)


def load_many(
    data: bytes,
    compressed: bool = False,
    count: int | None = None,
    little_endian: bool = True,
    read_context: ReadContext | None = None,
):
    reader = _Reader(data)
    tags = []
    limit = count if count is not None else 2**31
    for _ in range(limit):
        if reader.offset >= len(data):
            break
        tag_id = reader.u8()
        name = reader.string()
        value = reader.payload(tag_id)
        if tag_id == TAG_COMPOUND:
            tags.append(NamedTag(value, name))
        else:
            tags.append(value)
    if read_context is not None:
        read_context.offset = reader.offset
    return tags


def tag_display_value(tag: Any, *, count_bytes: bool = True) -> str:
    """Summarise NBT. Legacy editors count arrays as entries, the raw viewer uses bytes."""
    if hasattr(tag, "py_str"):
        return str(tag.py_str)
    if hasattr(tag, "py_int"):
        return str(tag.py_int)
    if hasattr(tag, "py_float"):
        return str(tag.py_float)
    if count_bytes and isinstance(tag, ByteArrayTag):
        return f"{len(tag)} bytes"
    scalar_types = (str, bytes, bytearray) if count_bytes else (str, bytes)
    if hasattr(tag, "__len__") and not isinstance(tag, scalar_types):
        try:
            return f"{len(tag)} entries"
        except Exception:
            pass
    return str(tag)


utf8_decoder = lambda data: data.decode("utf-8")
utf8_escape_decoder = lambda data: data.decode("utf-8", errors="surrogateescape")


def _write_string(value: str) -> bytes:
    raw = value.encode("utf-8", errors="surrogateescape")
    return struct.pack("<H", len(raw)) + raw


def _tag_id(value: Any) -> int:
    if isinstance(value, Tag):
        return value.tag_id
    raise TypeError(f"Unsupported NBT value {type(value)!r}")


def _payload_bytes(value: Any) -> bytes:
    if isinstance(value, Tag):
        return value.payload_bytes()
    raise TypeError(f"Unsupported NBT value {type(value)!r}")


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0

    def take(self, size: int) -> bytes:
        end = self.offset + size
        if end > len(self.data):
            raise NBTError(f"NBT stream too short. Asked for {size} bytes.")
        chunk = self.data[self.offset : end]
        self.offset = end
        return chunk

    def u8(self) -> int:
        return self.take(1)[0]

    def string(self) -> str:
        size = struct.unpack("<H", self.take(2))[0]
        return self.take(size).decode("utf-8", errors="surrogateescape")

    def payload(self, tag_id: int):
        if tag_id == TAG_BYTE:
            return ByteTag(struct.unpack("<b", self.take(1))[0])
        if tag_id == TAG_SHORT:
            return ShortTag(struct.unpack("<h", self.take(2))[0])
        if tag_id == TAG_INT:
            return IntTag(struct.unpack("<i", self.take(4))[0])
        if tag_id == TAG_LONG:
            return LongTag(struct.unpack("<q", self.take(8))[0])
        if tag_id == TAG_FLOAT:
            return FloatTag(struct.unpack("<f", self.take(4))[0])
        if tag_id == TAG_DOUBLE:
            return DoubleTag(struct.unpack("<d", self.take(8))[0])
        if tag_id == TAG_BYTE_ARRAY:
            size = struct.unpack("<i", self.take(4))[0]
            return ByteArrayTag(self.take(max(0, size)))
        if tag_id == TAG_STRING:
            return StringTag(self.string())
        if tag_id == TAG_LIST:
            element_type = self.u8()
            size = struct.unpack("<i", self.take(4))[0]
            return ListTag([self.payload(element_type) for _ in range(max(0, size))], element_type)
        if tag_id == TAG_COMPOUND:
            return self.compound()
        if tag_id == TAG_INT_ARRAY:
            size = struct.unpack("<i", self.take(4))[0]
            return IntArrayTag(struct.unpack("<" + "i" * max(0, size), self.take(max(0, size) * 4)) if size else [])
        if tag_id == TAG_LONG_ARRAY:
            size = struct.unpack("<i", self.take(4))[0]
            return LongArrayTag(struct.unpack("<" + "q" * max(0, size), self.take(max(0, size) * 8)) if size else [])
        raise NBTError(f"Unsupported tag type {tag_id}.")

    def compound(self) -> CompoundTag:
        value = CompoundTag()
        while True:
            tag_id = self.u8()
            if tag_id == TAG_END:
                return value
            name = self.string()
            value[name] = self.payload(tag_id)

