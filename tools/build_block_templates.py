"""Convert a pinned Cloudburst big-endian block palette to typed JSON templates."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import struct
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.plugin_addition_export import ADDITION_BLOCKS
from core.plugin_block_templates import excluded_templates
from core.plugin_cube_states import CUBE_BLOCKS, cube_state_error
from core.plugin_gate_states import GATE_BLOCKS
from core.plugin_shape_transforms import is_supported_shape, shape_state_error


TAG_NAMES = {
    0: "EndTag", 1: "ByteTag", 2: "ShortTag", 3: "IntTag", 4: "LongTag",
    5: "FloatTag", 6: "DoubleTag", 7: "ByteArrayTag", 8: "StringTag",
    9: "ListTag", 10: "CompoundTag", 11: "IntArrayTag", 12: "LongArrayTag",
}
SCALAR_TAGS = frozenset({1, 2, 3, 4, 5, 6, 8})
PINNED_SOURCE_COMMIT = "a8996250ec2b7512072a6b68470a75e9235be955"
DEFAULT_SOURCE_URL = (
    "https://raw.githubusercontent.com/CloudburstMC/Data/"
    f"{PINNED_SOURCE_COMMIT}/block_palette.nbt"
)
DEFAULT_PROFILE_ID = "bedrock-1.21.90"
DEFAULT_GAME_VERSION = "1.21.90"


class PaletteError(ValueError):
    pass


class Reader:
    def __init__(self, data: bytes):
        self.data, self.offset = data, 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.offset + size > len(self.data):
            raise PaletteError(f"truncated NBT at offset {self.offset}, requested {size}")
        value = self.data[self.offset:self.offset + size]
        self.offset += size
        return value

    def unpack(self, fmt: str):
        return struct.unpack(">" + fmt, self.take(struct.calcsize(">" + fmt)))[0]

    def string(self) -> str:
        size = self.unpack("H")
        if size > 1_048_576:
            raise PaletteError(f"unreasonable string length {size}")
        return self.take(size).decode("utf-8", errors="strict")

    def payload(self, tag_id: int, depth: int = 0):
        if depth > 32:
            raise PaletteError("NBT nesting exceeds 32 levels")
        if tag_id == 1:
            return self.unpack("b")
        if tag_id == 2:
            return self.unpack("h")
        if tag_id == 3:
            return self.unpack("i")
        if tag_id == 4:
            return self.unpack("q")
        if tag_id == 5:
            return self.unpack("f")
        if tag_id == 6:
            return self.unpack("d")
        if tag_id == 7:
            size = self.unpack("i")
            return self.take(_length(size, "byte array"))
        if tag_id == 8:
            return self.string()
        if tag_id == 9:
            element_type, size = self.unpack("B"), self.unpack("i")
            size = _length(size, "list")
            if element_type not in TAG_NAMES or element_type == 0 and size:
                raise PaletteError(f"invalid list element type {element_type}")
            return element_type, [self.payload(element_type, depth + 1) for _ in range(size)]
        if tag_id == 10:
            result = {}
            while True:
                child_type = self.unpack("B")
                if child_type == 0:
                    return result
                if child_type not in TAG_NAMES:
                    raise PaletteError(f"unknown tag type {child_type}")
                name = self.string()
                if name in result:
                    raise PaletteError(f"duplicate compound key {name!r}")
                result[name] = (child_type, self.payload(child_type, depth + 1))
        if tag_id in (11, 12):
            size = _length(self.unpack("i"), "array")
            fmt = "i" if tag_id == 11 else "q"
            return [self.unpack(fmt) for _ in range(size)]
        raise PaletteError(f"unsupported tag type {tag_id}")


def _length(value: int, label: str) -> int:
    if not 0 <= value <= 2_000_000:
        raise PaletteError(f"unreasonable {label} length {value}")
    return value


def parse_palette(path: Path):
    compressed = path.read_bytes()
    try:
        data = gzip.decompress(compressed)
    except gzip.BadGzipFile as exc:
        raise PaletteError("palette must be gzip-compressed NBT") from exc
    reader = Reader(data)
    root_type, root_name = reader.unpack("B"), reader.string()
    if root_type != 10:
        raise PaletteError(f"root must be CompoundTag, got {root_type}")
    root = reader.payload(root_type)
    if reader.offset != len(data):
        raise PaletteError(f"unparsed trailing bytes: {len(data) - reader.offset}")
    return compressed, data, root_name, root


def _scalar(node, expected: int | None = None):
    tag_id, value = node
    if tag_id not in SCALAR_TAGS or expected is not None and tag_id != expected:
        raise PaletteError(f"expected scalar tag {expected}, got {tag_id}")
    return value


def _state_entry(name: str, version_node, states_node):
    version_type, version = version_node
    states_type, states = states_node
    if version_type != 3 or states_type != 10:
        raise PaletteError(f"{name}: version/states must be IntTag/CompoundTag")
    typed_states, plain_states = {}, {}
    for key in sorted(states):
        tag_id, value = states[key]
        if tag_id not in SCALAR_TAGS:
            raise PaletteError(f"{name}.{key}: non-scalar state tag {tag_id}")
        typed_states[key] = {"nbt_type": TAG_NAMES[tag_id], "value": value}
        plain_states[key] = value
    state = {"name": name, "states": plain_states, "version": version}
    template = {
        "name": name,
        "version": {"nbt_type": "IntTag", "value": version},
        "states": typed_states,
        "val": {"present": False},
    }
    canonical = json.dumps(template, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    template["template_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    return state, template


def _write_status(state: dict[str, Any]):
    if state["name"] not in ADDITION_BLOCKS | CUBE_BLOCKS:
        return "OUTSIDE_CURRENT_WRITE_SET", "block is outside the current explicit write set"
    if state["name"] in CUBE_BLOCKS:
        return cube_state_error(state)
    if is_supported_shape(state):
        error = shape_state_error(state)
        if error is not None:
            return error
        if state["name"] in GATE_BLOCKS and state["states"].get("in_wall_bit") != 0:
            return "GATE_IN_WALL_UNSUPPORTED", "in-wall gate remains preview-only"
    return None


def build(
    input_path: Path,
    output_path: Path,
    report_path: Path,
    license_path: Path | None,
    *,
    source_url: str = DEFAULT_SOURCE_URL,
    source_commit: str = PINNED_SOURCE_COMMIT,
    profile_id: str = DEFAULT_PROFILE_ID,
    source_game_version: str = DEFAULT_GAME_VERSION,
    license_url: str | None = None,
    license_note: str | None = None,
):
    if source_commit not in source_url:
        raise PaletteError("source URL must contain the immutable source commit")
    compressed, data, root_name, root = parse_palette(input_path)
    blocks_node = root.get("blocks")
    if blocks_node is None or blocks_node[0] != 9 or blocks_node[1][0] != 10:
        raise PaletteError("root.blocks must be ListTag<CompoundTag>")
    entries = blocks_node[1][1]
    templates: dict[str, dict[str, dict[str, Any]]] = {}
    rejected: dict[str, dict[str, Any]] = {}
    version_counts: dict[int, int] = {}
    root_fields: set[str] = set()
    for number, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise PaletteError(f"blocks[{number}] is not a compound")
        root_fields.update(entry)
        try:
            name = _scalar(entry["name"], 8)
            state, template = _state_entry(name, entry["version"], entry["states"])
        except (KeyError, PaletteError) as exc:
            raise PaletteError(f"blocks[{number}] malformed: {exc}") from exc
        version = state["version"]
        version_counts[version] = version_counts.get(version, 0) + 1
        status = _write_status(state)
        if name in excluded_templates(profile_id):
            status = "PROFILE_EXCLUDED", "Experimental or other-version identifier"
        if status is not None:
            if name in ADDITION_BLOCKS | CUBE_BLOCKS:
                item = rejected.setdefault(name, {"count": 0, "codes": {}, "examples": []})
                item["count"] += 1
                item["codes"][status[0]] = item["codes"].get(status[0], 0) + 1
                if len(item["examples"]) < 3:
                    item["examples"].append({"states": state["states"], "code": status[0]})
            continue
        canonical = json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        by_state = templates.setdefault(name, {})
        if canonical in by_state and by_state[canonical] != template:
            raise PaletteError(f"conflicting typed templates for {canonical}")
        by_state[canonical] = template
    allowed_blocks = ADDITION_BLOCKS | CUBE_BLOCKS
    missing = sorted(set(allowed_blocks) - set(templates))
    output = {
        "schema": "block-workbench/typed-block-templates/v1",
        "profile_id": profile_id,
        "source_game_version": source_game_version,
        "source": {
            "url": source_url,
            "commit": source_commit,
            "compressed_sha256": hashlib.sha256(compressed).hexdigest(),
            "decompressed_sha256": hashlib.sha256(data).hexdigest(),
            "license_file": license_path.name if license_path else None,
            "license_url": license_url,
            "license_note": license_note,
            "root_name": root_name,
            "root_fields": sorted(root),
        },
        "templates": {
            name: [items[key] for key in sorted(items)]
            for name, items in sorted(templates.items())
        },
    }
    report = {
        "schema": "block-workbench/block-template-build-report/v1",
        "source": output["source"],
        "palette_entries": len(entries),
        "palette_entry_fields": sorted(root_fields),
        "palette_version_counts": {str(key): value for key, value in sorted(version_counts.items())},
        "current_write_blocks": len(allowed_blocks),
        "covered_write_blocks": len(templates),
        "accepted_templates": sum(len(items) for items in templates.values()),
        "accepted_by_block": {name: len(items) for name, items in sorted(templates.items())},
        "missing_write_blocks": missing,
        "rejected_by_policy": rejected,
        "compatibility_gate": {
            "game_version_required": True,
            "palette_contains_game_version_metadata": any(
                key.lower() in {"game_version", "minecraft_version", "protocol_version"} for key in root
            ),
            "decision": "do not publish templates until palette release is pinned to the target level.dat game version",
        },
    }
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--license", type=Path)
    parser.add_argument("--source-url", default=DEFAULT_SOURCE_URL)
    parser.add_argument("--source-commit", default=PINNED_SOURCE_COMMIT)
    parser.add_argument("--profile-id", default=DEFAULT_PROFILE_ID)
    parser.add_argument("--source-game-version", default=DEFAULT_GAME_VERSION)
    parser.add_argument("--license-url")
    parser.add_argument("--license-note")
    args = parser.parse_args()
    report = build(
        args.input.resolve(), args.output.resolve(), args.report.resolve(),
        args.license.resolve() if args.license else None,
        source_url=args.source_url,
        source_commit=args.source_commit,
        profile_id=args.profile_id,
        source_game_version=args.source_game_version,
        license_url=args.license_url,
        license_note=args.license_note,
    )
    print(json.dumps({"output": str(args.output.resolve()), "report": str(args.report.resolve()),
                      "palette_entries": report["palette_entries"],
                      "accepted_templates": report["accepted_templates"],
                      "missing": report["missing_write_blocks"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
