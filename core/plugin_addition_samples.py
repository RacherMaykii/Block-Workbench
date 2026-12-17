"""Unambiguous palette samples for a frozen export."""
from __future__ import annotations

from typing import Any, Mapping, Callable
from core.bedrock_db import parse_chunk_key
from core.plugin_storage import writable_storage
from core.block_editor import parse_subchunk
from core.bedrock_nbt import ShortTag
from core.plugin_cube_states import CUBE_BLOCKS, cube_raw_state_error
from core.plugin_world_export import _tag_bytes

StateReader = Callable[[Any], dict[str, Any]]
StateKey = Callable[[dict[str, Any]], str]


def _matches_cube_template(tag, template):
    # The caller matched the complete JSON state. Check the original types too.
    # Only a redundant ShortTag(0) may differ. Never rewrite the sampled entry.
    if tag.name != template.name:
        return False
    root = tag.compound
    if "val" in root:
        if type(root["val"]) is not ShortTag or root["val"].py_int != 0:
            return False
        root = {k: v for k, v in root.items() if k != "val"}
    return cube_raw_state_error(root) is None


def _sample_after_tags(
    records: Mapping[bytes, bytes], state_reader: StateReader, state_key: StateKey,
    template_tags: Mapping[str, Any], requested_names: set[str],
) -> tuple[dict[str, Any], set[str]]:
    found: dict[str, tuple[Any, bytes]] = {}
    ambiguous: set[str] = set()
    for key, raw in records.items():
        parsed = parse_chunk_key(key)
        if parsed is None or parsed.dimension_id is not None or parsed.subchunk_y is None:
            continue
        try:
            subchunk = parse_subchunk(raw, parsed.subchunk_y)
        except Exception:
            continue
        if not writable_storage(subchunk, parsed.subchunk_y):
            continue
        storage = subchunk.storages[0]
        for index in set(storage.indices):
            try:
                tag = storage.palette[index]
                name = tag.compound.get_string("name").py_str
                if name not in requested_names:
                    continue
                canonical = state_key(state_reader(tag))
                template = template_tags.get(canonical)
                if name in CUBE_BLOCKS and template is not None and _matches_cube_template(tag, template):
                    tag = template
                raw_tag = _tag_bytes(tag)
            except Exception:
                continue
            old = found.get(canonical)
            if old is None:
                found[canonical] = (tag, raw_tag)
            elif old[1] != raw_tag:
                ambiguous.add(canonical)
    return {key: value[0] for key, value in found.items() if key not in ambiguous}, ambiguous
