from __future__ import annotations

import json
from pathlib import Path

from .constants import APP_DIR, APP_WORKSPACE, ensure_app_dirs, VANILLA_ASSETS
from .texture_utils import find_texture_file, save_texture_as_png


ITEM_TEXTURE_JSON = VANILLA_ASSETS / "item_texture.json"
TERRAIN_TEXTURE_JSON = VANILLA_ASSETS / "terrain_texture.json"
ICON_CACHE = APP_WORKSPACE / "item_icons"

_texture_data: dict | None = None
_terrain_texture_data: dict | None = None


def icon_for_item(item_name: str, damage: int = 0) -> Path | None:
    ensure_app_dirs()
    ICON_CACHE.mkdir(parents=True, exist_ok=True)
    base = item_name.split(":", 1)[-1]
    candidates = _candidate_texture_keys(base)
    data = _load_texture_data()
    for key in candidates:
        texture = data.get(key, {}).get("textures") if data else None
        copied = _copy_texture_entry(texture, f"{base}_{damage}", damage)
        if copied:
            return copied
        copied = _copy_direct_item(key, f"{base}_{damage}")
        if copied:
            return copied
    terrain = _load_terrain_texture_data()
    for key in _candidate_terrain_keys(base):
        texture = terrain.get(key, {}).get("textures") if terrain else None
        copied = _copy_texture_entry(texture, f"{base}_{damage}", damage)
        if copied:
            return copied
        copied = _copy_direct_block(key, f"{base}_{damage}")
        if copied:
            return copied
    return None


def _load_texture_data() -> dict:
    global _texture_data
    if _texture_data is not None:
        return _texture_data
    if not ITEM_TEXTURE_JSON.exists():
        _texture_data = {}
        return _texture_data
    text = "\n".join(line for line in ITEM_TEXTURE_JSON.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("//"))
    _texture_data = json.loads(text).get("texture_data", {})
    return _texture_data


def _load_terrain_texture_data() -> dict:
    global _terrain_texture_data
    if _terrain_texture_data is not None:
        return _terrain_texture_data
    if not TERRAIN_TEXTURE_JSON.exists():
        _terrain_texture_data = {}
        return _terrain_texture_data
    text = "\n".join(line for line in TERRAIN_TEXTURE_JSON.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("//"))
    _terrain_texture_data = json.loads(text).get("texture_data", {})
    return _terrain_texture_data


def _candidate_texture_keys(base: str) -> list[str]:
    aliases = {
        "filled_map": ["map_filled", "map"],
        "empty_map": ["map_empty", "map"],
        "map": ["map_empty", "map"],
        "wooden_sword": ["wood_sword"],
        "wooden_pickaxe": ["wood_pickaxe"],
        "wooden_axe": ["wood_axe"],
        "wooden_shovel": ["wood_shovel"],
        "wooden_hoe": ["wood_hoe"],
        "golden_sword": ["gold_sword"],
        "golden_pickaxe": ["gold_pickaxe"],
        "golden_axe": ["gold_axe"],
        "golden_shovel": ["gold_shovel"],
        "golden_hoe": ["gold_hoe"],
        "experience_bottle": ["bottle_experience"],
        "firework_rocket": ["fireworks"],
        "firework_star": ["fireworks_charge"],
        "written_book": ["book_written", "book_normal"],
        "writable_book": ["book_writable", "book_normal"],
        "enchanted_book": ["book_enchanted"],
        "player_head": ["skull"],
        "skeleton_skull": ["skull_skeleton", "skull"],
        "zombie_head": ["skull_zombie", "skull"],
    }
    result = [base]
    result.extend(aliases.get(base, []))
    if base.endswith("_item"):
        result.append(base[:-5])
    if base.endswith("_spawn_egg"):
        result.extend(["spawn_egg", "egg"])
    if base.endswith("_bucket"):
        result.extend([base.replace("_bucket", "_bucket_item"), "bucket_empty"])
    if base.endswith("_horse_armor"):
        result.append(base.replace("_horse_armor", "_horsearmor"))
    return list(dict.fromkeys(result))


def _candidate_terrain_keys(base: str) -> list[str]:
    aliases = {
        "grass_block": ["grass_top", "grass_side"],
        "grass": ["grass_top"],
        "terracotta": ["hardened_clay"],
        "redstone_lamp": ["redstone_lamp_off", "redstone_lamp_on"],
        "basalt": ["basalt_side", "basalt_top"],
        "polished_basalt": ["polished_basalt_side", "polished_basalt_top"],
        "chain": ["chain1", "chain2"],
        "iron_chain": ["chain1", "chain2"],
        "fern": ["fern"],
        "large_fern": ["large_fern_top", "large_fern_bottom"],
        "moss_carpet": ["moss_block", "pale_moss_carpet_side_base"],
        "hay_block": ["hay_block_side", "hay_block_top"],
        "dropper": ["dropper_side", "dropper_front_horizontal"],
        "dispenser": ["dispenser_side", "dispenser_front_horizontal"],
        "torch": ["torch_on"],
        "campfire": ["campfire_log_lit", "campfire_log"],
        "soul_campfire": ["soul_campfire_log_lit"],
        "cauldron": ["cauldron_top", "cauldron_side"],
        "bell": ["bell_side", "bell_top"],
        "glow_frame": ["glow_item_frame"],
        "item_frame": ["glow_item_frame"],
        "undyed_shulker_box": ["undyed_shulker_box_top"],
        "jigsaw": ["jigsaw_side", "jigsaw_front"],
    }
    result = [base]
    result.extend(aliases.get(base, []))
    result.extend(_generic_block_candidates(base))
    colors = (
        "light_blue",
        "light_gray",
        "white",
        "orange",
        "magenta",
        "yellow",
        "lime",
        "pink",
        "gray",
        "cyan",
        "purple",
        "blue",
        "brown",
        "green",
        "red",
        "black",
    )
    for color in colors:
        if base == f"{color}_wool":
            result.append(f"wool_colored_{'silver' if color == 'light_gray' else color}")
        if base == f"{color}_terracotta":
            result.append(f"{color}_terracotta")
            result.append("stained_clay")
        if base == f"{color}_stained_glass":
            result.append(f"{color}_stained_glass")
        if base == f"{color}_stained_glass_pane":
            result.append(f"{color}_stained_glass_pane_top")
    if base.endswith("_powder"):
        result.append(base.replace("_powder", "_concrete_powder"))
    if base.endswith("_lamp"):
        result.append(f"{base}_off")
    if base.endswith("_stairs"):
        raw_stem = base.removesuffix("_stairs")
        stem = _strip_block_prefixes(raw_stem)
        waxless_stem = raw_stem.removeprefix("waxed_")
        result.extend([waxless_stem, f"{waxless_stem}_top", f"{waxless_stem}_side", stem, f"{stem}_top", f"{stem}_side"])
    if base.endswith("_slab"):
        raw_stem = base.removesuffix("_slab")
        stem = _strip_block_prefixes(raw_stem)
        waxless_stem = raw_stem.removeprefix("waxed_")
        result.extend([base, f"{base}_top", f"{base}_side", f"{waxless_stem}_slab", waxless_stem, f"{stem}_slab", stem])
    if base.endswith("_button"):
        result.append(base.removesuffix("_button"))
    if base.endswith("_pane"):
        result.extend([f"{base}_top", base.removesuffix("_pane")])
    if base.endswith("_fence_gate"):
        wood = base.removesuffix("_fence_gate")
        result.extend([f"{wood}_planks", f"planks_{wood}", "oak_planks", "planks"])
    if base == "fence_gate":
        result.extend(["oak_planks", "planks"])
    if base == "rail":
        result.append("rail_normal")
    if base == "quartz_pillar":
        result.extend(["quartz_pillar_side", "quartz_pillar_top"])
    if base == "reinforced_deepslate":
        result.extend(["reinforced_deepslate_side", "reinforced_deepslate_top"])
    return list(dict.fromkeys(result))


def _strip_block_prefixes(base: str) -> str:
    result = base
    for prefix in ("waxed_", "exposed_", "weathered_", "oxidized_", "cut_"):
        result = result.removeprefix(prefix)
    if base.startswith("waxed_exposed_") or base.startswith("waxed_weathered_") or base.startswith("waxed_oxidized_"):
        result = base.removeprefix("waxed_")
    return result


def _generic_block_candidates(base: str) -> list[str]:
    result = []
    stripped = _strip_block_prefixes(base)
    if stripped != base:
        result.append(stripped)
    wood_types = ("oak", "spruce", "birch", "jungle", "acacia", "dark_oak", "mangrove", "cherry", "bamboo", "warped", "crimson", "pale_oak")
    normalized = base.replace("darkoak", "dark_oak")
    for wood in wood_types:
        if normalized.startswith(f"{wood}_"):
            result.extend([f"{wood}_planks", f"planks_{wood}"])
    if base.endswith("_log"):
        stem = base.removesuffix("_log")
        result.extend([f"{stem}_log_side", f"{stem}_log_top"])
    if base.endswith("_stem"):
        stem = base.removesuffix("_stem")
        result.extend([f"{stem}_stem_side", f"{stem}_stem_top"])
    if base.endswith("_hyphae"):
        stem = base.removesuffix("_hyphae")
        result.extend([f"{stem}_stem_side", f"{stem}_stem_top"])
    if base.endswith("_fence") or base.endswith("_button") or base.endswith("_pressure_plate"):
        stem = base.removesuffix("_fence").removesuffix("_button").removesuffix("_pressure_plate")
        result.extend([stem, f"{stem}_planks", f"planks_{stem}", "oak_planks"])
    if base.endswith("_froglight"):
        result.extend([f"{base}_side", f"{base}_top"])
    if "copper" in base:
        stripped = _strip_block_prefixes(base)
        result.extend([stripped, stripped.replace("waxed_", "")])
    return result


def _copy_texture_entry(texture, cache_name: str, damage: int) -> Path | None:
    paths = texture if isinstance(texture, list) else ([texture] if texture else [])
    if not paths:
        return None
    selected = paths[max(0, min(len(paths) - 1, damage))]
    if isinstance(selected, dict):
        selected = selected.get("path") or selected.get("textures")
    return _copy_texture_path(str(selected), cache_name) if selected else None


def _copy_texture_path(texture_path: str, cache_name: str) -> Path | None:
    path = find_texture_file(VANILLA_ASSETS / texture_path)
    if path is None:
        return None
    target = ICON_CACHE / f"{_safe_name(cache_name)}.png"
    return _write_icon_cache(path, target)


def _copy_direct_item(base: str, cache_name: str) -> Path | None:
    path = _direct_texture_file(VANILLA_ASSETS / "textures" / "items", base)
    if path is None:
        return None
    target = ICON_CACHE / f"{_safe_name(cache_name)}.png"
    return _write_icon_cache(path, target)


def _copy_direct_block(base: str, cache_name: str) -> Path | None:
    path = _direct_texture_file(VANILLA_ASSETS / "textures" / "blocks", base)
    if path is None:
        return None
    target = ICON_CACHE / f"{_safe_name(cache_name)}.png"
    return _write_icon_cache(path, target)


def _direct_texture_file(folder: Path, base: str) -> Path | None:
    return find_texture_file(folder / base)


def _write_icon_cache(source: Path, target: Path) -> Path | None:
    if target.exists():
        return target
    return target if save_texture_as_png(source, target) else None


def _safe_name(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)
