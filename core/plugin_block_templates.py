"""Load immutable, version-pinned canonical block-state templates."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping

from core.bedrock_nbt import (
    ByteTag,
    CompoundTag,
    DoubleTag,
    FloatTag,
    IntTag,
    LongTag,
    NamedTag,
    ShortTag,
    StringTag,
)
from core.plugin_fixture_states import FIXTURES, fixture_raw_error
from core.level_dat import _read_level_dat_plain
from core.resource_path import get_resource_path


# These six walls appear in protocol 975 even without the Chaos Cubed toggle.
EXPERIMENTAL_975 = frozenset(
    f"minecraft:{prefix}{material}{suffix}_wall"
    for material in ("cinnabar", "sulfur")
    for prefix, suffix in (("", ""), ("polished_", ""), ("", "_brick"))
)


def excluded_templates(profile_id):
    if profile_id in {"bedrock-1.21.130", "bedrock-1.26.21.1"}:
        return EXPERIMENTAL_975 | {"minecraft:chain"}
    if profile_id == "bedrock-1.21.90":
        return {"minecraft:iron_chain"}
    return set()


TEMPLATE_RESOURCE_ROOT = get_resource_path("resources/block_templates")
_MANIFEST_SCHEMA = "block-workbench/block-template-profiles/v1"
_PROFILE_SCHEMA = "block-workbench/typed-block-templates/v1"
_TAG_TYPES = {
    "ByteTag": ByteTag,
    "ShortTag": ShortTag,
    "IntTag": IntTag,
    "LongTag": LongTag,
    "FloatTag": FloatTag,
    "DoubleTag": DoubleTag,
    "StringTag": StringTag,
}
_INTEGER_RANGES = {
    "ByteTag": (-128, 127),
    "ShortTag": (-32768, 32767),
    "IntTag": (-2147483648, 2147483647),
    "LongTag": (-9223372036854775808, 9223372036854775807),
}


@dataclass
class TemplateCatalog:
    states: list[dict[str, Any]]
    tags: dict[str, NamedTag]
    info: dict[str, Any]


@dataclass(frozen=True)
class _LoadedProfile:
    states: tuple[dict[str, Any], ...]
    tags: dict[str, NamedTag]
    block_count: int


class TemplateResourceError(ValueError):
    pass


def load_template_catalog(world: Path) -> TemplateCatalog:
    """Return fresh template objects for the world's exact Bedrock game version."""
    version, reason = _world_game_version(Path(world))
    if version is None:
        return _empty(reason)
    try:
        root = Path(TEMPLATE_RESOURCE_ROOT)
        manifest_bytes = (root / "profiles.json").read_bytes()
        manifest = _json(manifest_bytes)
        profile = _select_profile(manifest, version)
        if profile is None:
            return _empty("PROFILE_NOT_AVAILABLE", world_version=list(version))
        template_file = _safe_child(root, profile["template_file"])
        loaded = _load_profile_cached(
            str(template_file), profile["template_sha256"], profile["id"],
            profile["source_game_version"], profile["palette_sha256"],
        )
    except (OSError, KeyError, TypeError, ValueError, TemplateResourceError) as exc:
        return _empty("TEMPLATE_RESOURCE_INVALID", world_version=list(version), detail=str(exc))
    allowed_blocks = _write_policy()[0]
    covered_blocks = {state["name"] for state in loaded.states}
    info = {
        "mode": "versioned_canonical_templates",
        "profile_id": profile["id"],
        "protocol_version": profile.get("protocol_version"),
        "source_game_version": profile["source_game_version"],
        "world_game_version": list(version),
        "palette_sha256": profile["palette_sha256"],
        "reason": "PROFILE_MATCH",
        "supported": True,
        "state_count": len(loaded.states),
        "block_count": loaded.block_count,
        "covered_block_count": len(covered_blocks),
        "allowed_block_count": len(allowed_blocks),
        "unavailable_blocks": sorted(set(allowed_blocks) - covered_blocks),
        "requires_region_sample": False,
        "requires_region_sample_scope": "advertised template_states only",
    }
    return TemplateCatalog(
        states=copy.deepcopy(list(loaded.states)),
        tags={key: copy.deepcopy(tag) for key, tag in loaded.tags.items()},
        info=info,
    )


def _empty(reason: str, **details: Any) -> TemplateCatalog:
    info = {
        "mode": "sampled_only",
        "profile_id": None,
        "source_game_version": None,
        "palette_sha256": None,
        "reason": reason,
        "supported": False,
        "state_count": 0,
        "block_count": 0,
        "requires_region_sample": True,
    }
    info.update(details)
    return TemplateCatalog([], {}, info)


def _world_game_version(world: Path) -> tuple[tuple[int, ...] | None, str]:
    try:
        value = _read_level_dat_plain(world).root.get("lastOpenedWithVersion")
    except Exception:
        return None, "LEVEL_DAT_UNREADABLE"
    if not isinstance(value, list) or len(value) != 5:
        return None, "LAST_OPENED_VERSION_MALFORMED"
    if any(type(item) is not IntTag for item in value):
        return None, "LAST_OPENED_VERSION_MALFORMED"
    version = tuple(item.py_int for item in value)
    if any(item < 0 for item in version):
        return None, "LAST_OPENED_VERSION_MALFORMED"
    return version, ""


def _select_profile(manifest: Any, version: tuple[int, ...]) -> Mapping[str, Any] | None:
    if not isinstance(manifest, dict) or manifest.get("schema") != _MANIFEST_SCHEMA:
        raise TemplateResourceError("invalid profile manifest schema")
    profiles = manifest.get("profiles")
    if not isinstance(profiles, list):
        raise TemplateResourceError("profile manifest must contain a list")
    matches = []
    seen: set[tuple[int, ...]] = set()
    for item in profiles:
        if not isinstance(item, dict):
            raise TemplateResourceError("profile entry must be an object")
        candidate = item.get("last_opened_with_version")
        if not isinstance(candidate, list) or len(candidate) != 5 or any(type(v) is not int for v in candidate):
            raise TemplateResourceError("profile game version is malformed")
        candidate_key = tuple(candidate)
        if candidate_key in seen:
            raise TemplateResourceError("duplicate exact game-version profile")
        seen.add(candidate_key)
        for key in ("id", "template_file", "template_sha256", "source_game_version", "palette_sha256"):
            if not isinstance(item.get(key), str) or not item[key]:
                raise TemplateResourceError(f"profile field {key} is malformed")
        if item["id"].startswith("bedrock-"):
            exact = tuple(int(v) for v in item["id"].removeprefix("bedrock-").split("."))
            if (not 3 <= len(exact) <= 5 or candidate_key != exact + (0,) * (5 - len(exact))
                    or item["id"] != "bedrock-" + item["source_game_version"]):
                raise TemplateResourceError("template game version does not match profile identity")
        if candidate_key == version:
            matches.append(item)
    return matches[0] if matches else None


def _safe_child(root: Path, filename: str) -> Path:
    if Path(filename).name != filename:
        raise TemplateResourceError("template filename must be a plain filename")
    resolved_root = root.resolve(strict=True)
    resolved = (root / filename).resolve(strict=True)
    if resolved.parent != resolved_root or resolved.is_symlink():
        raise TemplateResourceError("template resource escapes its fixed directory")
    return resolved


@lru_cache(maxsize=4)
def _load_profile_cached(
    filename: str, expected_sha256: str, profile_id: str,
    source_game_version: str, palette_sha256: str,
) -> _LoadedProfile:
    raw = Path(filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != _sha256(expected_sha256):
        raise TemplateResourceError("template file SHA-256 mismatch")
    data = _json(raw)
    if not isinstance(data, dict) or data.get("schema") != _PROFILE_SCHEMA:
        raise TemplateResourceError("invalid typed-template schema")
    if data.get("profile_id") != profile_id or data.get("source_game_version") != source_game_version:
        raise TemplateResourceError("typed-template profile identity mismatch")
    source = data.get("source")
    if not isinstance(source, dict) or source.get("compressed_sha256") != _sha256(palette_sha256):
        raise TemplateResourceError("typed-template palette identity mismatch")
    templates = data.get("templates")
    if not isinstance(templates, dict):
        raise TemplateResourceError("typed-template blocks must be an object")
    allowed, is_shape, state_error, gates, is_cube, cube_error, cube_raw_error = _write_policy()
    tags: dict[str, NamedTag] = {}
    states: dict[str, dict[str, Any]] = {}
    blocks: set[str] = set()
    for name, entries in templates.items():
        if name in excluded_templates(profile_id) or name not in allowed or not isinstance(entries, list):
            raise TemplateResourceError(f"unauthorized or malformed template block {name!r}")
        for entry in entries:
            state, tag = _decode_template(name, entry)
            if name in FIXTURES and fixture_raw_error(tag.compound, state):
                raise TemplateResourceError("invalid fixture NBT")
            if is_shape(state):
                error = state_error(state)
                if error is not None:
                    raise TemplateResourceError(f"unsupported shape state {name}: {error[0]}")
                if name in gates and state["states"].get("in_wall_bit") != 0:
                    raise TemplateResourceError("in-wall gate template is not writable")
            if is_cube(state):
                error = cube_error(state) or cube_raw_error(tag.compound)
                if error is not None:
                    raise TemplateResourceError(f"unsupported cube state {name}: {error[0]}")
            key = _canonical_state(state)
            if key in tags:
                raise TemplateResourceError(f"duplicate canonical template {key}")
            tags[key], states[key] = tag, state
            blocks.add(name)
    return _LoadedProfile(
        tuple(states[key] for key in sorted(states)), tags, len(blocks),
    )


def _write_policy():
    from core.plugin_addition_export import ADDITION_BLOCKS
    from core.plugin_cube_states import CUBE_BLOCKS, cube_raw_state_error, cube_state_error
    from core.plugin_gate_states import GATE_BLOCKS
    from core.plugin_shape_transforms import is_supported_shape, shape_state_error
    allowed = ADDITION_BLOCKS | CUBE_BLOCKS
    return (
        allowed, is_supported_shape, shape_state_error, GATE_BLOCKS,
        lambda state: state.get("name") in CUBE_BLOCKS, cube_state_error, cube_raw_state_error,
    )


def _decode_template(name: str, entry: Any) -> tuple[dict[str, Any], NamedTag]:
    if not isinstance(entry, dict) or set(entry) != {"name", "version", "states", "val", "template_sha256"}:
        raise TemplateResourceError("template fields are malformed")
    unsigned = {key: entry[key] for key in ("name", "version", "states", "val")}
    digest = hashlib.sha256(_canonical_json(unsigned).encode("utf-8")).hexdigest()
    if entry["template_sha256"] != digest or entry["name"] != name:
        raise TemplateResourceError("template identity hash mismatch")
    if entry["val"] != {"present": False}:
        raise TemplateResourceError("canonical templates may not invent legacy val tags")
    version = _tag(entry["version"], expected="IntTag")
    typed_states = entry["states"]
    if not isinstance(typed_states, dict) or any(not isinstance(key, str) for key in typed_states):
        raise TemplateResourceError("template states are malformed")
    state_tags = {key: _tag(value) for key, value in sorted(typed_states.items())}
    plain = {key: _plain(value) for key, value in state_tags.items()}
    state = {"name": name, "states": plain, "version": version.py_int}
    root = CompoundTag({"name": StringTag(name), "states": CompoundTag(state_tags), "version": version})
    return state, NamedTag(root)


def _tag(spec: Any, expected: str | None = None):
    if not isinstance(spec, dict) or set(spec) != {"nbt_type", "value"}:
        raise TemplateResourceError("typed scalar is malformed")
    kind, value = spec["nbt_type"], spec["value"]
    if kind not in _TAG_TYPES or expected is not None and kind != expected:
        raise TemplateResourceError(f"unsupported NBT scalar type {kind!r}")
    if kind in _INTEGER_RANGES:
        if type(value) is not int or not _INTEGER_RANGES[kind][0] <= value <= _INTEGER_RANGES[kind][1]:
            raise TemplateResourceError(f"invalid {kind} value")
    elif kind in {"FloatTag", "DoubleTag"}:
        if type(value) not in {int, float} or not math.isfinite(value):
            raise TemplateResourceError(f"invalid {kind} value")
    elif type(value) is not str:
        raise TemplateResourceError("invalid StringTag value")
    return _TAG_TYPES[kind](value)


def _plain(tag: Any) -> Any:
    if hasattr(tag, "py_str"):
        return tag.py_str
    if isinstance(tag, (FloatTag, DoubleTag)):
        return tag.py_float
    return tag.py_int


def _canonical_state(state: Mapping[str, Any]) -> str:
    return _canonical_json(dict(state))


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), parse_constant=lambda value: (_raise_json(value)))


def _raise_json(value: str):
    raise TemplateResourceError(f"non-finite JSON number {value}")


def _sha256(value: str) -> str:
    normalized = value.lower()
    if len(normalized) != 64 or any(character not in "0123456789abcdef" for character in normalized):
        raise TemplateResourceError("invalid SHA-256 field")
    return normalized
