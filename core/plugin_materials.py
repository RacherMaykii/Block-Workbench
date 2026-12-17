from __future__ import annotations

import hashlib
import json
import copy
from pathlib import Path
from threading import RLock
from typing import Any, Mapping

from core.constants import VANILLA_ASSETS
from core.plugin_slab_materials import slab_material
from core.plugin_stair_materials import stair_material
from core.plugin_trapdoor_states import trapdoor_material
from core.plugin_connection_rules import connection_solid
from core.plugin_connection_states import connection_material
from core.plugin_pane_states import GLASS_PANES, pane_material
from core.plugin_fixture_states import fixture_material
from core.plugin_gate_states import gate_material
from core.plugin_cube_states import cube_material
from core.texture_utils import find_texture_file, load_texture_image


FACES = ("up", "down", "north", "south", "east", "west")
_AIR = frozenset({"air", "cave_air", "void_air"})
_CUTOUT_BLOCKS = frozenset({"dark_oak_leaves"})
_BLEND_BLOCKS = frozenset({"glass", "light_blue_stained_glass"})
_GRASS_TINT = "#79c05a"
_LEAF_TINT = "#59ae30"
_SIMPLE_ALIASES = {
    "black_terracotta": "black_terracotta",
    "brick_slab": "brick_slab",
    "cracked_stone_bricks": "cracked_stone_bricks",
    "dark_oak_leaves": "leaves_big_oak",
    "diorite": "diorite",
    "grass": "grass_top",
    "hardened_clay": "hardened_clay",
    "light_blue_stained_glass": "light_blue_stained_glass",
    "light_gray_terracotta": "light_gray_terracotta",
    "mossy_stone_bricks": "mossy_stone_bricks",
    "polished_andesite": "polished_andesite",
    "smooth_stone_slab": "smooth_stone",
    "smooth_stone_double_slab": "smooth_stone",
    "stone_bricks": "stone_bricks",
    "white_wool": "wool_colored_white",
    "yellow_concrete": "yellow_concrete",
}
_SHAPE_APPROXIMATE = (
    "_button", "_door", "_fence", "_gate", "_pane", "_pressure_plate", "_rod", "_slab", "_stairs", "_trapdoor", "_wall"
)


class BlockMaterialResolver:
    """Resolve conservative vanilla cube-face materials for plugin previews."""

    def __init__(self, data_root: Path, assets_root: Path = VANILLA_ASSETS) -> None:
        self.data_root = Path(data_root).expanduser().resolve()
        self.assets_root = Path(assets_root).expanduser().resolve()
        self.cache_root = self.data_root / "material_cache"
        self._terrain = _read_terrain_index(self.assets_root / "terrain_texture.json")
        self._state_cache: dict[str, dict[str, Any]] = {}
        self._alpha_cache: dict[Path, bool] = {}
        self._lock = RLock()

    def get(self, state: Mapping[str, Any]) -> dict[str, Any]:
        canonical = json.dumps(dict(state), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self._lock:
            cached = self._state_cache.get(canonical)
            if cached is not None:
                return _copy_result(cached)
            result = self._resolve(state)
            self._state_cache[canonical] = result
            return _copy_result(result)

    def _resolve(self, state: Mapping[str, Any]) -> dict[str, Any]:
        block_name = str(state.get("name", ""))
        base = block_name.removeprefix("minecraft:")
        if base in _AIR:
            return _result(block_name, {}, True, False, False, "EMPTY", "empty")

        slab = (slab_material(base, state.get("states", {}))
                or stair_material(base, state.get("states", {}))
                or trapdoor_material(base, state.get("states", {}))
                or connection_material(base, state.get("states", {}))
                or pane_material(base, state.get("states", {}))
                or fixture_material(base, state.get("states", {}))
                or gate_material(base, state.get("states", {}))
                or cube_material(base, state.get("states", {})))
        if slab:
            face_keys, shape = slab
            approximate = shape is None or shape.get("kind") in {"door", "ladder", "lantern", "chain", "plant", "torch"}
        else:
            face_keys, approximate = self._face_keys(base, state.get("states", {}))
            shape = None
        faces: dict[str, dict[str, Any]] = {}
        has_alpha = False
        for face, (keys, rotation) in face_keys.items():
            resolved = self._resolve_candidates(keys)
            if resolved is None:
                return _result(block_name, {}, False, True, approximate, "TEXTURE_NOT_FOUND", "missing")
            source, source_key, tint, choice_approximate = resolved
            bake_tint = tint
            background = None
            if base in {"grass", "grass_block"}:
                bake_tint = tint or _GRASS_TINT
                if face not in {"up", "down"}:
                    background = self._safe_texture_path("textures/blocks/dirt")
            elif base.endswith("_leaves"):
                bake_tint = tint or _LEAF_TINT
            output, converted = self._usable_image(source, bake_tint, background)
            if output is None:
                return _result(block_name, {}, False, True, approximate, "TEXTURE_LOAD_FAILED", "missing")
            faces[face] = {"path": str(output), "rotation": rotation, "source": source_key}
            if bake_tint is not None:
                faces[face]["tint_baked"] = True
            approximate = approximate or choice_approximate or converted
            has_alpha = has_alpha or self._has_alpha(output)

        if base in {"grass", "grass_block"}:
            alpha_mode = "opaque"
        elif base in _BLEND_BLOCKS or base.endswith("_stained_glass") or block_name in GLASS_PANES:
            alpha_mode = "blend"
        elif base in _CUTOUT_BLOCKS or base.endswith("_leaves"):
            alpha_mode = "cutout"
        else:
            alpha_mode = "cutout" if has_alpha else "opaque"
        transparent = alpha_mode != "opaque"
        result = _result(block_name, faces, transparent, False, approximate, "OK", alpha_mode)
        result["connection_solid"] = connection_solid(state)
        if shape is not None:
            result["shape"] = shape
        return result

    def _face_keys(self, base: str, states: Any) -> tuple[dict[str, tuple[list[str], int]], bool]:
        state_map = states if isinstance(states, Mapping) else {}
        if base in {"grass", "grass_block"}:
            return _six_face_keys("grass_top", "grass_bottom", "grass_side"), True
        if base in {"oak_log", "stripped_oak_log"}:
            prefix = "oak_log" if base == "oak_log" else "stripped_oak_log"
            return _pillar_face_keys(prefix, str(state_map.get("pillar_axis", "y")))
        if base.startswith("stripped_") and base.endswith("_wood"):
            axis = str(state_map.get("pillar_axis", "y"))
            rotations = _pillar_rotations(axis)
            stem = base.removesuffix("_wood")
            return {face: ([base, f"{stem}_log_side"], rotations[face]) for face in FACES}, axis not in {"x", "y", "z"}
        key = _SIMPLE_ALIASES.get(base, base)
        approximate = base.endswith(_SHAPE_APPROXIMATE) or base in {"dark_oak_leaves"}
        return {face: ([key], 0) for face in FACES}, approximate

    def _resolve_candidates(self, keys: list[str]) -> tuple[Path, str, str | None, bool] | None:
        for key in keys:
            entry = self._terrain.get(key)
            choices = _texture_choices(entry)
            if not choices:
                choices = [(f"textures/blocks/{key}", None)]
            distinct = {path for path, _ in choices}
            for texture_path, tint in choices:
                source = self._safe_texture_path(texture_path)
                if source is not None:
                    return source, key, tint, len(distinct) > 1
        return None

    def _safe_texture_path(self, texture_path: str) -> Path | None:
        relative = Path(texture_path.replace("\\", "/"))
        if relative.is_absolute() or ".." in relative.parts:
            return None
        source = find_texture_file(self.assets_root / relative)
        if source is None:
            return None
        resolved = source.resolve()
        return resolved if resolved.is_relative_to(self.assets_root) else None

    def _usable_image(
        self, source: Path, tint: str | None = None, background: Path | None = None
    ) -> tuple[Path | None, bool]:
        image = load_texture_image(source)
        if image.isNull():
            return None, False
        needs_conversion = source.suffix.lower() != ".png" or image.width() != image.height() or tint is not None
        if not needs_conversion:
            return source, False
        stat = source.stat()
        transform = f"{tint}|{background or ''}"
        token = hashlib.sha256(f"{source}|{stat.st_size}|{stat.st_mtime_ns}|{transform}".encode()).hexdigest()[:24]
        target = self.cache_root / f"{token}.png"
        if target.exists():
            return target.resolve(), image.width() != image.height()
        tile = min(image.width(), image.height())
        if tile <= 0:
            return None, False
        output = image.copy(0, 0, tile, tile)
        if tint is not None:
            underlay = load_texture_image(background) if background is not None else None
            _bake_tint(output, tint, underlay)
        self.cache_root.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_root / f".{token}.tmp.png"
        if not output.save(str(temporary), "PNG"):
            temporary.unlink(missing_ok=True)
            return None, False
        temporary.replace(target)
        return target.resolve(), image.width() != image.height()

    def _has_alpha(self, path: Path) -> bool:
        cached = self._alpha_cache.get(path)
        if cached is not None:
            return cached
        image = load_texture_image(path)
        alpha = image.hasAlphaChannel() and any(
            image.pixelColor(x, y).alpha() < 255
            for y in range(image.height())
            for x in range(image.width())
        )
        self._alpha_cache[path] = alpha
        return alpha


def material_capabilities() -> dict[str, Any]:
    return {
        "block_materials": {
            "supported": True,
            "method": "get_block_material",
            "faces": list(FACES),
            "texture_format": "png; TGA and animation strips are cached as a PNG first frame",
            "unknown_blocks": "explicit missing result; no guessed material",
        }
    }


def _read_terrain_index(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    text = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.strip().startswith("//"))
    value = json.loads(text).get("texture_data", {})
    return value if isinstance(value, dict) else {}


def _texture_choices(entry: Any) -> list[tuple[str, str | None]]:
    texture = entry.get("textures") if isinstance(entry, Mapping) else None
    values = texture if isinstance(texture, list) else ([texture] if texture else [])
    result = []
    for value in values:
        if isinstance(value, str):
            result.append((value, None))
        elif isinstance(value, Mapping) and isinstance(value.get("path"), str):
            tint = value.get("overlay_color")
            result.append((value["path"], tint if isinstance(tint, str) else None))
    return result


def _six_face_keys(up: str, down: str, side: str) -> dict[str, tuple[list[str], int]]:
    return {face: ([up if face == "up" else down if face == "down" else side], 0) for face in FACES}


def _pillar_face_keys(prefix: str, axis: str) -> tuple[dict[str, tuple[list[str], int]], bool]:
    end_faces = {"x": {"east", "west"}, "y": {"up", "down"}, "z": {"north", "south"}}.get(axis, {"up", "down"})
    rotations = _pillar_rotations(axis)
    result = {}
    for face in FACES:
        keys = [f"{prefix}_top"] if face in end_faces else [f"{prefix}_side", prefix]
        result[face] = (keys, rotations[face])
    return result, axis not in {"x", "y", "z"}


def _pillar_rotations(axis: str) -> dict[str, int]:
    result = {face: 0 for face in FACES}
    if axis == "x":
        result.update({"up": 90, "down": 90, "north": 90, "south": 90})
    elif axis == "z":
        result.update({"east": 90, "west": 90})
    return result


def _bake_tint(image: Any, tint: str, underlay: Any | None) -> None:
    from PySide6.QtGui import QColor

    color = QColor(tint)
    if not color.isValid():
        return
    for y in range(image.height()):
        for x in range(image.width()):
            source = image.pixelColor(x, y)
            red = source.red() * color.red() // 255
            green = source.green() * color.green() // 255
            blue = source.blue() * color.blue() // 255
            alpha = source.alpha()
            if underlay is not None and not underlay.isNull():
                base = underlay.pixelColor(x % underlay.width(), y % underlay.height())
                inverse = 255 - alpha
                red = (red * alpha + base.red() * inverse) // 255
                green = (green * alpha + base.green() * inverse) // 255
                blue = (blue * alpha + base.blue() * inverse) // 255
                alpha = 255
            image.setPixelColor(x, y, QColor(red, green, blue, alpha))


def _result(
    block_name: str,
    faces: dict[str, dict[str, Any]],
    transparent: bool,
    missing: bool,
    approximate: bool,
    code: str,
    alpha_mode: str,
) -> dict[str, Any]:
    return {
        "block_name": block_name,
        "faces": faces,
        "transparent": transparent,
        "missing": missing,
        "approximate": approximate,
        "code": code,
        "alpha_mode": alpha_mode,
    }


def _copy_result(value: dict[str, Any]) -> dict[str, Any]:
    result = {**value, "faces": {face: dict(material) for face, material in value["faces"].items()}}
    if "shape" in value:
        result["shape"] = copy.deepcopy(value["shape"])
    return result
