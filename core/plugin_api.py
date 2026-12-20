"""Frozen-world validation and isolated exports for trusted plugins."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from core.bedrock_db import DIMENSION_IDS
from core.constants import normalize_dimension
from core.plugin_host.services import bind_services
from core.plugin_baseline_files import (
    MAX_BASELINE_BYTES, _copy_ignore, _directory_size, _exclusive_existing_lock,
    _file_manifest, _is_link_like, _level_dat_metadata, _manifest_fingerprint,
    _optional_context, _reject_symlinks, _write_json_atomically, probe_existing_db_lock,
)
from core.plugin_contract import (
    PluginHostAPIError, _canonical_state, _is_int, _parse_region, _region_json,
    _state_from_palette, _validate_state,
)
from core.plugin_patch_validation import validate_patch as validate_frozen_patch
from core.plugin_world_export import PluginWorldExportError, non_database_manifest
from core.plugin_writeback import write_patch_to_original as _write_patch_to_original
from core.plugin_entity_override import parse_override
from core.plugin_export_capabilities import apply_supported_patch, assess_supported_patch, export_capabilities
from core.plugin_limits import MAX_REGION_AXIS, MAX_REGION_BLOCKS, MAX_PATCH_CHANGES
from core.plugin_materials import BlockMaterialResolver, material_capabilities
from core.plugin_scene_response import scene_response
from core.plugin_baseline_status import BaselineStatus
from core import plugin_block_samples
from core.plugin_region_reader import PluginRegionReadError, RegionReadResult, read_region_copy


API_VERSION = 1
BASELINE_SCHEMA_VERSION = 1
_PROJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


@dataclass(frozen=True)
class _Baseline:
    baseline_id: str
    project_id: str
    dimension: str
    root: Path
    world_path: Path
    metadata: dict[str, Any]


class PluginHostAPI:
    """Version-one host API supplied to a trusted plugin instance.

    ``session_provider`` must return the application's current ``WorldSession``
    (or ``None``).  It is intentionally a provider instead of a stored
    session, so a plugin cannot retain a stale session after the user changes
    worlds.  ``selection_provider`` returns JSON-compatible selection data.
    """

    api_version = API_VERSION

    def __init__(
        self,
        data_root: Path,
        session_provider: Callable[[], Any | None] | None = None,
        selection_provider: Callable[[], dict[str, Any]] | None = None,
        region_selection_requester: Callable[[], None] | None = None,
        on_world_saved: Callable | None = None,
        map_preview_provider: Callable[[], dict[str, Any]] | None = None,
        map_tiles_provider: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.data_root = Path(data_root).expanduser().resolve()
        self._session_provider = session_provider or (lambda: None)
        self._selection_provider = selection_provider or (lambda: {})
        self._region_selection_requester = region_selection_requester
        self._status = BaselineStatus()
        self.on_world_saved = on_world_saved
        self._map_preview_provider = map_preview_provider
        self._map_tiles_provider = map_tiles_provider
        self._material_resolver = BlockMaterialResolver(self.data_root)
        bind_services(self)

    def check_baseline_status(self, baseline_id):
        return self._status.check(self, baseline_id)

    def get_session_info(self) -> dict[str, Any]:
        session = self._session_provider()
        info = getattr(session, "info", None) if session is not None else None
        if info is None:
            return {"open": False, "safe_operation_mode": False, "dimension": None, "session_id": None}
        dimension = normalize_dimension(getattr(info, "dimension", None))
        return {
            "open": True,
            "safe_operation_mode": bool(getattr(info, "safe_operation_mode", False)),
            "dimension": dimension,
            "session_id": self._session_id(info),
        }

    def get_selection(self) -> dict[str, Any]:
        """Return the current chunk selection in deterministic JSON form."""
        supplied = self._selection_provider()
        if not isinstance(supplied, Mapping):
            raise PluginHostAPIError("INVALID_SELECTION", "宿主返回的选区不是对象。")
        session_info = self.get_session_info()
        dimension = normalize_dimension(supplied.get("dimension") or session_info.get("dimension"))
        chunks_value = supplied.get("chunks", [])
        if not isinstance(chunks_value, (list, tuple, set)):
            raise PluginHostAPIError("INVALID_SELECTION", "选区 chunks 必须是坐标列表。")
        chunks: set[tuple[int, int]] = set()
        for item in chunks_value:
            if not isinstance(item, (list, tuple)) or len(item) != 2 or not all(_is_int(value) for value in item):
                raise PluginHostAPIError("INVALID_SELECTION", "选区中的区块坐标必须是两个整数。")
            chunks.add((int(item[0]), int(item[1])))
        result = {"dimension": dimension, "chunks": [[x, z] for x, z in sorted(chunks)]}
        if "map_loaded" not in supplied and "loaded_map_bounds" not in supplied:
            return result
        map_loaded = supplied.get("map_loaded")
        if not isinstance(map_loaded, bool):
            raise PluginHostAPIError("INVALID_SELECTION", "选区 map_loaded 必须是布尔值。")
        bounds_value = supplied.get("loaded_map_bounds")
        bounds: list[int] | None = None
        if map_loaded:
            if (
                not isinstance(bounds_value, (list, tuple))
                or len(bounds_value) != 4
                or not all(_is_int(value) for value in bounds_value)
            ):
                raise PluginHostAPIError("INVALID_SELECTION", "已加载地图必须提供四个整数的区块边界。")
            bounds = [int(value) for value in bounds_value]
            if bounds[0] > bounds[2] or bounds[1] > bounds[3]:
                raise PluginHostAPIError("INVALID_SELECTION", "已加载地图的区块边界顺序无效。")
        elif bounds_value is not None:
            raise PluginHostAPIError("INVALID_SELECTION", "未加载地图时 loaded_map_bounds 必须为空。")
        invalid_chunks = [] if bounds is None else [
            [x, z] for x, z in sorted(chunks)
            if not (bounds[0] <= x <= bounds[2] and bounds[1] <= z <= bounds[3])
        ]
        result.update({
            "map_loaded": map_loaded,
            "loaded_map_bounds": bounds,
            "invalid_chunks": invalid_chunks,
            "selection_valid": bool(map_loaded and chunks and not invalid_chunks),
        })
        return result

    def request_region_selection(self) -> dict[str, Any]:
        """Open the host's existing chunk-selection view.

        This is a navigation request only.  The plugin reads the resulting
        selection later with :meth:`get_selection`; the host does not expose
        its map widget or retain a plugin callback.
        """
        session = self.get_session_info()
        if not session["open"]:
            raise PluginHostAPIError("NO_SESSION", "请先以安全操作模式打开一个测试存档，再选择建筑区域。")
        if not session["safe_operation_mode"]:
            raise PluginHostAPIError("UNSAFE_SESSION", "建筑区域只能从安全操作模式的存档副本中选择。")
        if self._region_selection_requester is None:
            raise PluginHostAPIError("SELECTION_UI_UNAVAILABLE", "当前宿主没有提供区块选区界面。")
        try:
            self._region_selection_requester()
        except PluginHostAPIError:
            raise
        except Exception as exc:
            raise PluginHostAPIError("SELECTION_UI_FAILED", "无法打开宿主的区块选区界面。") from exc
        return {"opened": True, "selection": self.get_selection()}

    def get_map_preview(self, *, tiled=False) -> dict[str, Any]:
        """Read the rendered map, never the underlying world or widget."""
        provider = self._map_tiles_provider if tiled else self._map_preview_provider
        if provider is None:
            raise PluginHostAPIError("MAP_UNAVAILABLE", "当前宿主没有地图预览接口。")
        session = self.get_session_info()
        if not session["open"]:
            raise PluginHostAPIError("NO_SESSION", "请先打开存档并加载区块地图。")
        preview = provider()
        if session != self.get_session_info() or preview["dimension"] != session["dimension"]:
            raise PluginHostAPIError("SESSION_CHANGED", "存档或维度已变化，请重新加载地图。")
        return preview

    def get_sample_context(self):
        return plugin_block_samples.context(self)

    def read_block_samples(self, positions, expected):
        return plugin_block_samples.sample(self, positions, expected)

    def read_block_slice(self, origin, size, expected):
        return plugin_block_samples.block_slice(self, origin, size, expected)

    def capabilities(self) -> dict[str, Any]:
        return {
            "api_version": self.api_version,
            "host_version": self.host_version,
            "services": [name for name in ("world", "chunks", "blocks", "selection", "players",
                         "map_art", "scoreboard", "biomes", "events", "map", "tasks", "ui",
                         "settings", "storage", "data", "mcp") if hasattr(self, name)],
            "block_slice": {"supported": True, "max_size": list(plugin_block_samples.MAX_SLICE_SIZE),
                            "requires_safe_session_copy": True},
            "block_samples": {"supported": True, "max_positions": plugin_block_samples.LIMIT,
                              "requires_safe_session_copy": True},
            "map_preview": {"supported": self._map_preview_provider is not None, "format": "png_base64",
                            "tiled": self._map_tiles_provider is not None},
            "region_selection": {
                "supported": self._region_selection_requester is not None,
                "coordinates": "chunk_x_z",
                "result": "read with get_selection after returning to the plugin",
            },
            "baseline": {
                "supported": True,
                "requires_safe_session_copy": True,
                "max_world_bytes": MAX_BASELINE_BYTES,
                "source_database_opened_during_freeze": False,
            },
            "read_region": {
                "supported": True,
                "dimensions": sorted(DIMENSION_IDS),
                "max_axis": MAX_REGION_AXIS,
                "max_blocks": MAX_REGION_BLOCKS,
                "storage_layers": "primary_only; extra storage layers are refused",
                "missing_subchunk_or_chunk": "refused",
            },
            "read_region_preview": {
                "supported": True,
                "dimensions": ["minecraft:overworld"],
                "max_axis": MAX_REGION_AXIS,
                "max_blocks": MAX_REGION_BLOCKS,
                "omitted_modern_subchunk": "creatable_air only after independent local proof; other placeholders remain in excluded_regions",
                "missing_chunk": "refused",
                "write_preflight": "advisory/v1",
            },
            "validate_patch": {
                "override_positions": True,
                "supported": True,
                "max_changes": MAX_PATCH_CHANGES,
                "requires_full_before_after_state": True,
                "after_state_policy": "exact sample, derived shape or host versioned template",
                "block_entities": "protected by position when verified, otherwise locked",
                "entity_protection": "verified block entities and neighbours, paired beds/chests, protected sources and lock reasons",
                "extra_storage_layers": "primary edits only, verified air-only extras preserved byte-for-byte",
            },
            **material_capabilities(),
            **export_capabilities(),
            "china_edition": {"supported": False, "reason": "Deferred; standard international Bedrock saves only."},
        }

    def get_block_material(self, state: dict[str, Any]) -> dict[str, Any]:
        """Resolve bundled vanilla textures without requiring an open world."""
        return self._material_resolver.get(_validate_state(state, "state"))

    def create_baseline(self, project_id: str) -> dict[str, Any]:
        """Freeze the current safe session copy without opening its database."""
        project_id = self._validate_project_id(project_id)
        session = self._require_safe_session()
        info = session.info
        assert info is not None
        source = Path(info.world_path).resolve()
        original = Path(info.original_path).resolve()
        if source == original:
            raise PluginHostAPIError("UNSAFE_SESSION", "只能从安全操作模式创建冻结基线。")
        self._validate_world_layout(source)
        _reject_symlinks(source)
        source_bytes = _directory_size(source)
        if source_bytes > MAX_BASELINE_BYTES:
            raise PluginHostAPIError("BASELINE_TOO_LARGE", f"首版基线仅支持不超过 {MAX_BASELINE_BYTES} 字节的小型测试世界。")

        project_root = self._project_root(project_id)
        baselines_root = project_root / "baselines"
        baseline_id = f"b-{uuid.uuid4().hex}"
        target = baselines_root / baseline_id
        temporary = baselines_root / f".{baseline_id}.creating"
        source_marker = self._session_marker(info)
        lock = getattr(session, "lock", None)
        metadata: _Baseline | None = None

        try:
            baselines_root.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(baselines_root).free < source_bytes:
                raise PluginHostAPIError("INSUFFICIENT_DISK_SPACE", "没有足够空间创建完整冻结基线。")
            with _optional_context(lock):
                with _exclusive_existing_lock(source / "db" / "LOCK"):
                    self._ensure_same_safe_session(session, source_marker)
                    self._status.remember(self, baseline_id, info)
                    source_files_before = _file_manifest(source)
                    self._create_baseline_copy(source, temporary, info, source_files_before)
                    self._ensure_same_safe_session(session, source_marker)
                    if source_files_before != _file_manifest(source):
                        raise PluginHostAPIError("SOURCE_CHANGED", "创建冻结基线期间安全副本发生变化，已取消。")
            self._validate_baseline_directory(temporary, baseline_id, project_id, require_integrity=True)
            temporary.replace(target)
            metadata = self._load_baseline(baseline_id, require_integrity=True)
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            raise

        assert metadata is not None
        return {
            "baseline_id": baseline_id,
            "project_id": project_id,
            "dimension": metadata.dimension,
            "world_format": "bedrock-leveldb-unverified",
            "bytes": source_bytes,
            "files": len(metadata.metadata["files"]),
            "session_id": metadata.metadata["source"]["session_id"],
            "source_fingerprint": metadata.metadata["source"]["fingerprint"],
        }

    def read_region(self, baseline_id: str, region: dict[str, Any]) -> dict[str, Any]:
        baseline = self._load_baseline(baseline_id, require_integrity=True)
        box = _parse_region(region)
        result = self._read_blocks_result(baseline, box, allow_omitted_layers=False)
        return scene_response(baseline, _region_json(box), result.blocks, _canonical_state,
                              protection=result.entity_protection)

    def read_region_preview(self, baseline_id: str, region: dict[str, Any]) -> dict[str, Any]:
        """Read a full preview volume while labelling proven modern omitted layers."""
        baseline = self._load_baseline(baseline_id, require_integrity=True)
        box = _parse_region(region)
        result = self._read_blocks_result(baseline, box, allow_omitted_layers=True, preflight=True)
        return scene_response(baseline, _region_json(box), result.blocks, _canonical_state,
                              result.diagnostics, result.excluded_regions, result.entity_protection, result.preflight)

    def validate_patch(
        self,
        baseline_id: str,
        region: dict[str, Any],
        changes: list[dict[str, Any]],
        protection: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate a declarative patch; this method never writes a save."""
        return validate_frozen_patch(self, baseline_id, region, changes, protection)

    def validate_export_patch(
        self,
        baseline_id: str,
        region: dict[str, Any],
        changes: list[dict[str, Any]],
        protection: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Report eligibility under the substitution or experimental addition policy."""
        validation = self.validate_patch(baseline_id, region, changes, protection)
        if not validation["valid"]:
            return {"eligible": False, "code": "PATCH_INVALID", "validation": validation,
                    "errors": validation["errors"], "affected_subchunks": [], "change_count": validation["changes_count"]}
        baseline = self._load_baseline(baseline_id, require_integrity=True)
        try:
            with self._isolated_read_copy(baseline) as world_copy:
                result = assess_supported_patch(
                    world_copy, baseline.dimension, changes, _state_from_palette, _canonical_state, _parse_region(region), parse_override(protection),
                )
        except PluginWorldExportError as exc:
            raise PluginHostAPIError(exc.code, str(exc)) from exc
        result["validation"] = validation
        result["baseline_id"] = baseline_id
        return result

    def export_world_copy(
        self,
        baseline_id: str,
        destination: Path | str | None = None,
        region: dict[str, Any] | None = None,
        changes: list[dict[str, Any] | Any] | None = None,
        protection: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Export a new isolated world copy and independently verify all declared writes."""
        if destination is None or region is None or changes is None:
            raise PluginHostAPIError("INVALID_EXPORT_REQUEST", "导出必须提供新目标路径、区域和完整变更列表。")
        eligibility = self.validate_export_patch(baseline_id, region, changes, protection)
        if not eligibility["eligible"]:
            return {"ok": False, "supported": True, "code": eligibility["code"],
                    "baseline_id": baseline_id, "eligibility": eligibility}
        baseline = self._load_baseline(baseline_id, require_integrity=True)
        session = self._require_safe_session()
        info = session.info
        if baseline.metadata["source"]["session_id"] != self._session_id(info):
            raise PluginHostAPIError("BASELINE_SESSION_MISMATCH", "冻结基线不属于当前安全世界会话，已拒绝导出。")
        session_paths = (Path(info.original_path).resolve(), Path(info.world_path).resolve())
        target = self._export_destination(destination, baseline, session_paths)
        stage = target.parent / f".{target.name}.{uuid.uuid4().hex}.staging"
        source_size = _directory_size(baseline.world_path)
        if shutil.disk_usage(target.parent).free < source_size * 2:
            raise PluginHostAPIError("INSUFFICIENT_DISK_SPACE", "没有足够空间创建并验证导出副本。")
        try:
            shutil.copytree(baseline.world_path, stage, ignore=_copy_ignore)
            if _file_manifest(stage) != baseline.metadata["files"]:
                raise PluginHostAPIError("EXPORT_COPY_MISMATCH", "导出暂存副本与冻结基线不一致。")
            non_db_before = non_database_manifest(stage)
            evidence = apply_supported_patch(
                stage, baseline.dimension, changes, _state_from_palette, _canonical_state, _parse_region(region), parse_override(protection),
            )
            if non_database_manifest(stage) != non_db_before:
                raise PluginHostAPIError("EXPORT_READBACK_FAILED", "导出写入改变了数据库以外的世界文件。")
            self._load_baseline(baseline_id, require_integrity=True)
            stage.replace(target)
        except PluginHostAPIError:
            raise
        except PluginWorldExportError as exc:
            raise PluginHostAPIError(exc.code, str(exc)) from exc
        except Exception as exc:
            raise PluginHostAPIError("EXPORT_FAILED", "无法创建并验证世界副本。") from exc
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
        return {"ok": True, "supported": True, "code": "EXPORTED", "baseline_id": baseline_id,
                "world_copy": str(target), "eligibility": eligibility, "readback": evidence}

    def write_patch_to_original(self, baseline_id, region, changes, protection=None):
        """Write a GUI-confirmed patch back through the current safe session."""
        try:
            return _write_patch_to_original(self, baseline_id, region, changes, protection, _state_from_palette, _canonical_state)
        except PluginWorldExportError as exc:
            raise PluginHostAPIError(exc.code, str(exc)) from exc

    def _export_destination(
        self,
        destination: Path | str,
        baseline: _Baseline,
        session_paths: tuple[Path, Path],
    ) -> Path:
        if not isinstance(destination, (str, Path)) or not str(destination).strip():
            raise PluginHostAPIError("INVALID_DESTINATION", "导出目标路径无效。")
        raw = Path(destination).expanduser()
        if raw.exists() or _is_link_like(raw):
            raise PluginHostAPIError("DESTINATION_EXISTS", "导出目标必须是尚不存在的新目录。")
        unresolved = raw.absolute()
        cursor = Path(unresolved.anchor)
        for part in unresolved.parts[1:-1]:
            cursor /= part
            if _is_link_like(cursor):
                raise PluginHostAPIError("INVALID_DESTINATION", "导出目标路径不能经过符号链接或目录联接。")
        parent = raw.parent.resolve()
        if not parent.is_dir() or _is_link_like(raw.parent):
            raise PluginHostAPIError("INVALID_DESTINATION", "导出目标的父目录无效、为符号链接或目录联接。")
        target = parent / raw.name
        for protected in (self.data_root, baseline.root, baseline.world_path, *session_paths):
            protected = protected.resolve()
            if target == protected or target.is_relative_to(protected) or protected.is_relative_to(target):
                raise PluginHostAPIError("UNSAFE_DESTINATION", "导出目标不能位于插件数据、项目或冻结基线路径内。")
        return target

    def _read_blocks_preview(
        self,
        baseline: _Baseline,
        box: tuple[tuple[int, int, int], tuple[int, int, int]],
    ) -> RegionReadResult:
        return self._read_blocks_result(baseline, box, allow_omitted_layers=True)

    def _read_blocks_result(
        self,
        baseline: _Baseline,
        box: tuple[tuple[int, int, int], tuple[int, int, int]],
        *,
        allow_omitted_layers: bool,
        preflight: bool = False,
    ) -> RegionReadResult:
        if baseline.dimension not in DIMENSION_IDS:
            raise PluginHostAPIError("UNSUPPORTED_DIMENSION", f"维度 {baseline.dimension!r} 暂不支持。")
        try:
            with self._isolated_read_copy(baseline) as world_copy:
                return read_region_copy(
                    world_copy,
                    baseline.dimension,
                    box,
                    _state_from_palette,
                    allow_omitted_layers=allow_omitted_layers, preflight=preflight,
                )
        except PluginRegionReadError as exc:
            raise PluginHostAPIError(exc.code, str(exc)) from exc

    @contextmanager
    def _isolated_read_copy(self, baseline: _Baseline) -> Iterator[Path]:
        reads_root = self._project_root(baseline.project_id) / "read_sessions"
        temporary = reads_root / f".read-{uuid.uuid4().hex}"
        try:
            reads_root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(baseline.world_path, temporary / "world", ignore=_copy_ignore)
            yield temporary / "world"
        except (PluginHostAPIError, PluginRegionReadError):
            raise
        except Exception as exc:
            raise PluginHostAPIError("BASELINE_READ_COPY_FAILED", "无法创建冻结基线的隔离读取副本。") from exc
        finally:
            shutil.rmtree(temporary, ignore_errors=True)

    def _create_baseline_copy(self, source: Path, temporary: Path, info: Any, source_files: list[dict[str, Any]]) -> None:
        if temporary.exists():
            shutil.rmtree(temporary, ignore_errors=True)
        try:
            shutil.copytree(source, temporary / "world", ignore=_copy_ignore)
            files = _file_manifest(temporary / "world")
            metadata = {
                "schema_version": BASELINE_SCHEMA_VERSION,
                "baseline_id": temporary.name.removeprefix(".").removesuffix(".creating"),
                "project_id": temporary.parent.parent.name,
                "dimension": normalize_dimension(self.get_session_info().get("dimension")),
                "world_format": "bedrock-leveldb-unverified",
                "files": files,
                "source": {
                    "session_id": self._session_id(info),
                    "fingerprint": _manifest_fingerprint(source_files),
                    "files": source_files,
                    "level_dat": _level_dat_metadata(source / "level.dat"),
                },
            }
            _write_json_atomically(temporary / "baseline.json", metadata)
        except PluginHostAPIError:
            raise
        except Exception as exc:
            raise PluginHostAPIError("BASELINE_COPY_FAILED", "无法安全复制当前会话副本。") from exc

    def _load_baseline(self, baseline_id: str, *, require_integrity: bool) -> _Baseline:
        if not isinstance(baseline_id, str) or not re.fullmatch(r"b-[0-9a-f]{32}", baseline_id):
            raise PluginHostAPIError("INVALID_BASELINE_ID", "baseline_id 格式无效。")
        root = self.data_root / "build_projects"
        try:
            candidates = list(root.glob(f"*/baselines/{baseline_id}")) if root.is_dir() else []
        except OSError as exc:
            raise PluginHostAPIError("BASELINE_NOT_FOUND", "找不到冻结基线。") from exc
        if len(candidates) != 1:
            raise PluginHostAPIError("BASELINE_NOT_FOUND", "找不到冻结基线。")
        path = candidates[0]
        return self._validate_baseline_directory(path, baseline_id, path.parent.parent.name, require_integrity=require_integrity)

    def _validate_baseline_directory(self, path: Path, baseline_id: str, expected_project_id: str, *, require_integrity: bool) -> _Baseline:
        if path.is_symlink() or not path.is_dir() or path.name not in {baseline_id, f".{baseline_id}.creating"} or not _PROJECT_ID.fullmatch(expected_project_id):
            raise PluginHostAPIError("BASELINE_METADATA_INVALID", "冻结基线路径无效。")
        metadata_path = path / "baseline.json"
        if metadata_path.is_symlink():
            raise PluginHostAPIError("BASELINE_METADATA_INVALID", "冻结基线元数据路径无效。")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise PluginHostAPIError("BASELINE_METADATA_INVALID", "冻结基线元数据无法读取。") from exc
        if not isinstance(metadata, dict) or metadata.get("schema_version") != BASELINE_SCHEMA_VERSION:
            raise PluginHostAPIError("BASELINE_METADATA_INVALID", "冻结基线版本不受支持。")
        project_id = metadata.get("project_id")
        dimension = metadata.get("dimension")
        if metadata.get("baseline_id") != baseline_id or project_id != expected_project_id or not isinstance(dimension, str):
            raise PluginHostAPIError("BASELINE_METADATA_INVALID", "冻结基线元数据不完整。")
        world_path = path / "world"
        self._validate_world_layout(world_path)
        _reject_symlinks(world_path)
        source = metadata.get("source")
        if not isinstance(source, Mapping) or not isinstance(source.get("session_id"), str) or not isinstance(source.get("fingerprint"), str) or not isinstance(source.get("level_dat"), Mapping):
            raise PluginHostAPIError("BASELINE_METADATA_INVALID", "冻结基线缺少来源指纹。")
        if require_integrity:
            files = metadata.get("files")
            if not isinstance(files, list) or _file_manifest(world_path) != files:
                raise PluginHostAPIError("BASELINE_CHANGED", "冻结基线文件已变化，已拒绝继续操作。")
        return _Baseline(baseline_id, project_id, normalize_dimension(dimension), path, world_path, metadata)

    def _require_safe_session(self) -> Any:
        session = self._session_provider()
        info = getattr(session, "info", None) if session is not None else None
        if info is None:
            raise PluginHostAPIError("NO_SESSION", "请先以安全操作模式打开一个小型测试世界。")
        if not bool(getattr(info, "safe_operation_mode", False)):
            raise PluginHostAPIError("UNSAFE_SESSION", "当前为直接打开模式，不能创建冻结基线。")
        return session

    def _project_root(self, project_id: str) -> Path:
        return self.data_root / "build_projects" / project_id

    @staticmethod
    def _validate_project_id(project_id: str) -> str:
        if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
            raise PluginHostAPIError("INVALID_PROJECT_ID", "project_id 只能包含字母、数字、下划线和连字符，且长度不超过 64。")
        return project_id

    @staticmethod
    def _validate_world_layout(world: Path) -> None:
        if not world.is_dir() or not (world / "db").is_dir() or not (world / "level.dat").is_file():
            raise PluginHostAPIError("UNSUPPORTED_WORLD", "当前世界不是受支持的国际版 Bedrock 存档目录。")

    @staticmethod
    def _session_marker(info: Any) -> tuple[str, str, float, bool]:
        return (
            str(Path(info.world_path).resolve()),
            str(Path(info.original_path).resolve()),
            float(getattr(info, "opened_at", 0.0)),
            bool(getattr(info, "safe_operation_mode", False)),
        )

    def _ensure_same_safe_session(self, session: Any, marker: tuple[str, str, float, bool]) -> None:
        info = getattr(session, "info", None)
        if info is None or self._session_marker(info) != marker or not marker[-1]:
            raise PluginHostAPIError("SESSION_CHANGED", "创建基线期间当前会话已变化，已取消。")

    @staticmethod
    def _session_id(info: Any) -> str:
        return hashlib.sha256("\0".join(map(str, PluginHostAPI._session_marker(info))).encode("utf-8")).hexdigest()[:24]
