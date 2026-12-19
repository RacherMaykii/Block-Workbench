"""Bedrock post-1.18 flat worlds. Layers in the editor are surface first."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace

from core.constants import APP_WORKSPACE

BOTTOM = -64
FLAT_BIOMES = frozenset({
    *range(50), *range(129, 135), 140, 149, 151, *range(155, 159),
    *range(160, 168), *range(182, 194),
}) - {8, 9}
BLOCKS = {
    "grass_block": ("草方块", "#77ab46"), "dirt": ("泥土", "#926644"),
    "stone": ("石头", "#898989"), "bedrock": ("基岩", "#464646"),
    "deepslate": ("深板岩", "#575860"), "cobblestone": ("圆石", "#706f6e"),
    "sand": ("沙子", "#e6dba9"), "sandstone": ("砂岩", "#d6c48a"),
    "water": ("水", "#397cca"), "gravel": ("沙砾", "#897f7e"),
    "snow": ("雪块", "#e8f5ff"), "ice": ("冰", "#93bcfc"),
    "packed_ice": ("浮冰", "#85abed"), "clay": ("黏土块", "#a1a6b6"),
    "glass": ("玻璃", "#bce1e5"), "quartz_block": ("石英块", "#ede9e2"),
    "iron_block": ("铁块", "#d8d8d8"), "gold_block": ("金块", "#fad347"),
    "obsidian": ("黑曜石", "#352847"), "redstone_block": ("红石块", "#ba2926"),
    "emerald_block": ("绿宝石块", "#34c278"), "diamond_block": ("钻石块", "#50dacf"),
}


@dataclass(frozen=True)
class FlatLayers:
    biome: int
    layers: tuple[tuple[str, int], ...]

    @property
    def surface(self):
        return BOTTOM + sum(count for _, count in self.layers) - 1

    def validate(self):
        if type(self.biome) is not int or self.biome not in FLAT_BIOMES:
            raise ValueError("请选择主世界生物群系。")
        if not self.layers:
            raise ValueError("请至少保留一层方块。")
        for block, count in self.layers:
            if block not in BLOCKS or type(count) is not int or count < 1:
                raise ValueError("请检查方块和每层厚度。")
        if self.surface > 317:
            raise ValueError("地表不能高于 Y=317，请为出生点预留两格空间。")

    def adjust(self, index: int, target: int):
        layers = list(self.layers)
        block, count = layers[index]
        layers[index] = block, count + target - self.surface
        if layers[index][1] < 1:
            raise ValueError("选中层厚度不足，请改选更厚的地层或提高目标高度。")
        result = replace(self, layers=tuple(layers))
        result.validate()
        return result

    def encode(self):
        self.validate()
        return json.dumps({
            "biome_id": self.biome,
            "block_layers": [{"block_name": "minecraft:" + block, "count": count}
                             for block, count in reversed(self.layers)],
            "encoding_version": 6, "preset_id": None, "structure_options": None,
            "world_version": "version.post_1_18",
        }, separators=(",", ":")) + "\n"


_BASE = ("bedrock", 1)
CLASSIC = FlatLayers(1, (("grass_block", 1), ("dirt", 2), _BASE))
PRESETS = {
    "经典超平坦": CLASSIC,
    "深层平原": FlatLayers(1, (("grass_block", 1), ("dirt", 3), ("stone", 59), _BASE)),
    "城市建设": FlatLayers(1, (("grass_block", 1), ("dirt", 3), ("stone", 59), ("deepslate", 64), _BASE)),
    "红石实验": FlatLayers(1, (("quartz_block", 1), ("stone", 62), _BASE)),
    "沙漠": FlatLayers(2, (("sand", 4), ("sandstone", 59), _BASE)),
    "海洋": FlatLayers(0, (("water", 32), ("gravel", 3), ("stone", 92), _BASE)),
    "雪原": FlatLayers(12, (("snow", 1), ("dirt", 3), ("stone", 59), _BASE)),
}


def save_preset(name: str, flat: FlatLayers):
    from core.world_save_paths import validate_name
    validate_name(name)
    flat.validate()
    folder = APP_WORKSPACE / "world_presets"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / (name + ".json")).open("x", encoding="utf-8") as file:
        json.dump({"biome": flat.biome, "layers": flat.layers}, file)


def personal_presets():
    for path in sorted((APP_WORKSPACE / "world_presets").glob("*.json")):
        try:
            if path.stat().st_size > 32768:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            flat = FlatLayers(data["biome"], tuple((key, n) for key, n in data["layers"]))
            flat.validate()
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            continue
        yield path.stem, flat
