"""Decode occupied columns independently from Bedrock's stored Data3D surface."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.plugin_connection_rules import SOLID_CONNECTION_BLOCKS
from core.plugin_connection_states import WALL_BLOCKS, connection_state_error
from core.plugin_fixture_states import PLANTS, SOILS
from core.plugin_world_export import PluginWorldExportError


@dataclass
class ChunkColumns:
    occupied: list[dict[int, dict]] = field(default_factory=lambda: [{} for _ in range(256)])
    air_tags: list[Any] = field(default_factory=list)
    flags: set[int] = field(default_factory=set)

    def add(self, subchunk, state_reader):
        storage = subchunk.storages[0]
        self.flags.add(storage.runtime_flag)
        used = set(storage.indices)
        if len(storage.indices) != 4096 or min(used) < 0 or max(used) >= len(storage.palette):
            raise ValueError("invalid palette indices")
        states = {}
        for index, tag in enumerate(storage.palette):
            # A stale unused custom entry is neither occupancy nor an air sample.
            # Unused vanilla air is valid evidence even in an entirely solid layer.
            if index not in used and tag.compound.get_string("name").py_str != "minecraft:air":
                continue
            state = state_reader(tag)
            if state["name"] == "minecraft:air":
                if state["states"]:
                    raise ValueError("invalid air states")
                self.air_tags.append(tag)
            else:
                states[index] = state
        for index, slot in enumerate(storage.indices):
            if slot in states:
                column = (index // 16 % 16) * 16 + index // 256
                self.occupied[column][subchunk.cy * 16 + index % 16] = states[slot]

    def check(self, data, cx, cz, code):
        surfaces = []
        for i, blocks in enumerate(self.occupied):
            surface = int.from_bytes(data[2 * i:2 * i + 2], "little") - 65
            top = max(blocks, default=-65)
            if surface != top and not _verified_cover(blocks, surface, top):
                x, z = cx * 16 + i % 16, cz * 16 + i // 16
                raise PluginWorldExportError(
                    code, f"列 X={x}, Z={z} 的 Data3D 高度 Y={surface} 与实测最高 Y={top} 不符，无法核实覆盖物。",
                )
            surfaces.append(surface)
        return surfaces


def _verified_cover(blocks, surface, top):
    """Accept continuous known cover only. Never discount a gap or arbitrary solid."""
    if surface not in blocks or not 1 <= top - surface <= 3:
        return False
    base = blocks[surface]["name"]
    cover = [blocks.get(y) for y in range(surface + 1, top + 1)]
    if None in cover:
        return False
    name = cover[0]["name"]
    if any(item["name"] != name for item in cover):
        return False
    if base in SOILS:
        if name in PLANTS:
            return len(cover) == 1 and not cover[0]["states"]
        if name == "minecraft:tall_grass":
            return [item["states"] for item in cover] == [{"upper_block_bit": 0}, {"upper_block_bit": 1}]
    if base not in SOLID_CONNECTION_BLOCKS:
        return False
    if name == "minecraft:iron_bars":
        return all(not item["states"] for item in cover)
    return name in WALL_BLOCKS and all(connection_state_error(item) is None for item in cover)
