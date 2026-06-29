from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtGui import QColor

from .texture_utils import average_texture_color, find_texture_file
from .constants import VANILLA_ASSETS

TERRAIN_TEXTURE_JSON = VANILLA_ASSETS / "terrain_texture.json"


_terrain_data: dict | None = None
_texture_color_cache: dict[str, QColor | None] = {}

WOOD_TYPES = {"oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry", "bamboo", "warped", "crimson", "pale_oak"}

TEXTURE_ALIASES = {
    "stone_brick": "stonebrick",
    "stone_bricks": "stonebrick",
    "mossy_stone_brick": "mossy_stone_bricks",
    "mossy_stone_bricks": "mossy_stone_brick",
    "end_stone_brick": "end_bricks",
    "end_stone_bricks": "end_bricks",
    "quartz": "quartz_block_top",
    "quartz_block": "quartz_block_top",
    "normal_stone": "stone",
    "red_sandstone": "redsandstone_top",
    "prismarine_rough": "prismarine",
    "prismarine_brick": "prismarine_bricks",
    "prismarine_dark": "dark_prismarine",
    "basalt": "basalt_side",
    "polished_basalt": "polished_basalt_side",
    "chain": "chain1",
    "iron_chain": "chain1",
    "fern": "fern",
    "large_fern": "large_fern_top",
    "moss_carpet": "moss_block",
    "dropper": "dropper_side",
    "dispenser": "dispenser_side",
    "torch": "torch_on",
    "campfire": "campfire_log_lit",
    "soul_campfire": "soul_campfire_log_lit",
    "jigsaw": "jigsaw_side",
    "undyed_shulker_box": "undyed_shulker_box_top",
    "cauldron": "cauldron_top",
    "bell": "bell_side",
    "hay_block": "hay_block_side",
    "glow_frame": "glow_item_frame",
    "frame": "item_frame",
    "player_head": "skull",
    "skeleton_skull": "skull",
    "standing_banner": "wool_colored_white",
    "wall_banner": "wool_colored_white",
}


def texture_color_for_block(key: str, color_name: str | None = None, lit: bool | None = None) -> QColor | None:
    for candidate in _candidate_texture_keys(key, color_name, lit):
        color = _terrain_key_color(candidate)
        if color is not None:
            return color
    return None


def _load_terrain_data() -> dict:
    global _terrain_data
    if _terrain_data is not None:
        return _terrain_data
    if not TERRAIN_TEXTURE_JSON.exists():
        _terrain_data = {}
        return _terrain_data
    text = "\n".join(line for line in TERRAIN_TEXTURE_JSON.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("//"))
    _terrain_data = json.loads(text).get("texture_data", {})
    return _terrain_data


def _candidate_texture_keys(key: str, color_name: str | None, lit: bool | None) -> list[str]:
    color = _terrain_color_name(color_name)
    candidates = [key]
    if key in TEXTURE_ALIASES:
        candidates.append(TEXTURE_ALIASES[key])
    candidates.extend(_normalized_block_candidates(key))
    if key in WOOD_TYPES:
        candidates.append(f"{key}_planks")
    wood = _wood_prefix(key)
    if wood:
        candidates.extend([f"{wood}_planks", f"planks_{wood}", "oak_planks"])
    if key.endswith("_log"):
        stem = key.removesuffix("_log")
        candidates.extend([f"{stem}_log_side", f"{stem}_log_top", "log_side", "log_top"])
    if key.endswith("_stem"):
        stem = key.removesuffix("_stem")
        candidates.extend([f"{stem}_stem_side", f"{stem}_stem_top"])
    if key.endswith("_hyphae"):
        stem = key.removesuffix("_hyphae")
        candidates.extend([f"{stem}_stem_side", f"{stem}_stem_top"])
    if key.endswith("_fence"):
        stem = key.removesuffix("_fence")
        candidates.extend([f"{stem}_planks", f"planks_{stem}", "oak_planks"])
    if key.endswith("_button"):
        stem = key.removesuffix("_button")
        candidates.extend([stem, f"{stem}_planks", f"planks_{stem}", "stone"])
    if key.endswith("_pressure_plate"):
        stem = key.removesuffix("_pressure_plate")
        candidates.extend([stem, f"{stem}_planks", f"planks_{stem}", "stone"])
    if key in {"grass", "grass_block"}:
        candidates.insert(0, "grass_top")
    if key in {"leaves", "leaves2"}:
        candidates.extend(["leaves_oak", "leaves_birch"])
    if key == "redstone_lamp":
        candidates.insert(0, "redstone_lamp_on" if lit else "redstone_lamp_off")
    if key.endswith("_stairs"):
        raw_stem = key.removesuffix("_stairs")
        stem = _strip_block_prefixes(raw_stem)
        waxless_stem = raw_stem.removeprefix("waxed_")
        candidates.extend([waxless_stem, f"{waxless_stem}_top", f"{waxless_stem}_side", stem, f"{stem}_top", f"{stem}_side"])
        if stem in WOOD_TYPES:
            candidates.append(f"{stem}_planks")
        if stem in TEXTURE_ALIASES:
            candidates.append(TEXTURE_ALIASES[stem])
    if key.endswith("_slab"):
        raw_stem = key.removesuffix("_slab")
        stem = _strip_block_prefixes(raw_stem)
        waxless_stem = raw_stem.removeprefix("waxed_")
        candidates.extend([f"{key}_top", f"{key}_side", f"{waxless_stem}_slab", waxless_stem, f"{stem}_slab", stem])
        if stem in WOOD_TYPES:
            candidates.append(f"{stem}_planks")
        if stem in TEXTURE_ALIASES:
            candidates.append(TEXTURE_ALIASES[stem])
    if key.endswith("_double_slab"):
        stem = key.removesuffix("_double_slab")
        candidates.extend([f"{stem}_slab", stem])
        if stem in WOOD_TYPES:
            candidates.append(f"{stem}_planks")
        if stem in TEXTURE_ALIASES:
            candidates.append(TEXTURE_ALIASES[stem])
    if key.endswith("_button"):
        candidates.append(key.removesuffix("_button"))
    if key.endswith("_pane"):
        candidates.extend([f"{key}_top", key.removesuffix("_pane")])
    if key.endswith("_fence_gate"):
        wood = key.removesuffix("_fence_gate")
        candidates.extend([f"{wood}_planks", f"planks_{wood}", "oak_planks", "planks"])
    if key == "fence_gate":
        candidates.extend(["oak_planks", "planks"])
    if key.endswith("_wall_sign") or key.endswith("_standing_sign"):
        stem = key.removesuffix("_wall_sign").removesuffix("_standing_sign")
        if stem == "darkoak":
            stem = "dark_oak"
        candidates.extend([f"{stem}_planks", f"planks_{stem}", "oak_planks"])
    if key == "rail":
        candidates.append("rail_normal")
    if key == "quartz_pillar":
        candidates.extend(["quartz_pillar_side", "quartz_pillar_top"])
    if key == "reinforced_deepslate":
        candidates.extend(["reinforced_deepslate_side", "reinforced_deepslate_top"])
    if key in {"hardened_clay", "terracotta"}:
        candidates.append("hardened_clay")
    if key.endswith("_froglight"):
        candidates.extend([f"{key}_side", f"{key}_top"])
    if key.endswith("_copper"):
        stem = _strip_block_prefixes(key)
        candidates.extend([stem, f"{stem}_block"])
    if "copper" in key:
        stripped = _strip_block_prefixes(key)
        candidates.extend([stripped, stripped.replace("waxed_", "")])
    if key in {"rose_bush", "peony", "lilac", "sunflower"}:
        candidates.extend([f"{key}_top", f"{key}_bottom"])
    if key == "big_dripleaf":
        candidates.extend(["big_dripleaf_top", "big_dripleaf_side1", "big_dripleaf_side2"])
    if key == "composter":
        candidates.extend(["composter_side", "composter_top", "composter_bottom"])
    if key in {"piston", "sticky_piston"}:
        candidates.extend(["piston_top_normal", "piston_side"])
    if key == "hopper":
        candidates.extend(["hopper_top", "hopper_outside"])
    if key == "chest":
        candidates.extend(["chest_front", "chest_side", "chest_top"])
    if key == "anvil":
        candidates.extend(["anvil_top_damaged_0", "anvil_base"])
    if key == "carved_pumpkin":
        candidates.extend(["pumpkin_face_off", "pumpkin_side"])
    if color:
        candidates.extend(
            [
                f"{color}_terracotta",
                f"{color}_concrete",
                f"{color}_concrete_powder",
                f"{color}_stained_glass",
                f"{color}_stained_glass_pane_top",
                f"wool_colored_{color}",
            ]
        )
        if key in {"stained_hardened_clay", "stained_clay"}:
            candidates.insert(0, f"{color}_terracotta")
        if key == "wool" or key.endswith("_wool"):
            candidates.insert(0, f"wool_colored_{color}")
        if key == "concrete":
            candidates.insert(0, f"{color}_concrete")
        if key in {"concretepowder", "concrete_powder"}:
            candidates.insert(0, f"{color}_concrete_powder")
        if key == "stained_glass":
            candidates.insert(0, f"{color}_stained_glass")
        if key == "stained_glass_pane":
            candidates.insert(0, f"{color}_stained_glass_pane_top")
    for modern_color in _color_names():
        if key == f"{modern_color}_wool":
            candidates.insert(0, f"wool_colored_{modern_color}")
        if key == f"{modern_color}_stained_glass_pane":
            candidates.insert(0, f"{modern_color}_stained_glass_pane_top")
    return list(dict.fromkeys(candidates))


def _strip_block_prefixes(key: str) -> str:
    result = key
    for prefix in (
        "waxed_",
        "exposed_",
        "weathered_",
        "oxidized_",
        "cut_",
    ):
        result = result.removeprefix(prefix)
    if key.startswith("waxed_exposed_"):
        result = key.removeprefix("waxed_")
    if key.startswith("waxed_weathered_"):
        result = key.removeprefix("waxed_")
    if key.startswith("waxed_oxidized_"):
        result = key.removeprefix("waxed_")
    return result


def _normalized_block_candidates(key: str) -> list[str]:
    result = []
    stripped = _strip_block_prefixes(key)
    if stripped != key:
        result.append(stripped)
    replacements = {
        "darkoak": "dark_oak",
        "concretepowder": "concrete_powder",
        "wooden": "oak",
    }
    for old, new in replacements.items():
        if old in key:
            result.append(key.replace(old, new))
    if key.startswith("waxed_"):
        result.append(key.removeprefix("waxed_"))
    return result


def _wood_prefix(key: str) -> str | None:
    normalized = key.replace("darkoak", "dark_oak")
    for wood in WOOD_TYPES:
        if normalized.startswith(f"{wood}_"):
            return wood
    return None


def _terrain_color_name(color_name: str | None) -> str | None:
    if color_name is None:
        return None
    return {"light_gray": "silver", "silver": "silver"}.get(color_name, color_name)


def _color_names() -> tuple[str, ...]:
    return (
        "white",
        "orange",
        "magenta",
        "light_blue",
        "yellow",
        "lime",
        "pink",
        "gray",
        "silver",
        "light_gray",
        "cyan",
        "purple",
        "blue",
        "brown",
        "green",
        "red",
        "black",
    )


def _terrain_key_color(key: str) -> QColor | None:
    data = _load_terrain_data()
    texture = data.get(key, {}).get("textures") if data else None
    paths = texture if isinstance(texture, list) else ([texture] if texture else [])
    for entry in paths:
        if isinstance(entry, dict):
            entry = entry.get("path") or entry.get("textures")
        if not entry:
            continue
        color = _texture_average_color(str(entry))
        if color is not None:
            return color
    for suffix in ("", "_top", "_side", "_front", "_bottom", "_normal", "_on", "_off"):
        color = _texture_average_color(f"textures/blocks/{key}{suffix}")
        if color is not None:
            return color
    return None


def _texture_average_color(texture_path: str) -> QColor | None:
    if texture_path in _texture_color_cache:
        return _texture_color_cache[texture_path]
    path = find_texture_file(VANILLA_ASSETS / texture_path)
    if path is None:
        _texture_color_cache[texture_path] = None
        return None
    color = average_texture_color(path)
    _texture_color_cache[texture_path] = color
    return color
