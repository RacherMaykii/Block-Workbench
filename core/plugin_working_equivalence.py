"""Fail-closed semantic comparison for a safe session working copy."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import shutil
from typing import Any, Callable
import uuid

from core.leveldb_backend import open_leveldb


Manifest = list[dict[str, Any]]
ManifestReader = Callable[[Path], Manifest]


@dataclass(frozen=True)
class WorkingEquivalence:
    matches: bool
    mode: str
    reason: str
    working_record_count: int = 0
    baseline_record_count: int = 0
    working_digest: str = ""
    baseline_digest: str = ""
    working_manifest_before: str = ""
    working_manifest_after: str = ""
    baseline_manifest_before: str = ""
    baseline_manifest_after: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_working_equivalence(
    working: Path,
    baseline_world: Path,
    expected_source_manifest: Manifest,
    expected_baseline_manifest: Manifest,
    scratch_root: Path,
    manifest_reader: ManifestReader,
) -> WorkingEquivalence:
    """Accept physical churn only after stable-copy logical equality is proven.

    Both databases are opened solely through disposable copies.  Any source
    instability, non-database change, malformed layout, or read failure is a
    mismatch rather than an exception-based success path.
    """
    try:
        working = Path(working).resolve()
        baseline_world = Path(baseline_world).resolve()
        scratch_root = Path(scratch_root).resolve()
        if _link_like(scratch_root) or not scratch_root.is_dir():
            return _reject("scratch-invalid", "semantic comparison scratch directory is unavailable")

        working_before = manifest_reader(working)
        working_before_digest = _manifest_digest(working_before)
        if working_before == expected_source_manifest:
            return WorkingEquivalence(
                True, "physical-exact", "physical manifest matches the frozen source",
                working_manifest_before=working_before_digest,
            )
        if _non_database(working_before) != _non_database(expected_source_manifest):
            return _reject(
                "non-db-changed", "working copy has non-database changes",
                working_manifest_before=working_before_digest,
            )

        baseline_before = manifest_reader(baseline_world)
        baseline_before_digest = _manifest_digest(baseline_before)
        if baseline_before != expected_baseline_manifest:
            return _reject(
                "baseline-changed", "frozen baseline no longer matches its manifest",
                working_manifest_before=working_before_digest,
                baseline_manifest_before=baseline_before_digest,
            )

        temporary = scratch_root / f".working-equivalence-{uuid.uuid4().hex}"
        if temporary.exists() or _link_like(temporary) or temporary.resolve(strict=False).parent != scratch_root:
            return _reject("scratch-invalid", "semantic comparison temporary path is unsafe")
        temporary.mkdir()
        if _link_like(temporary) or temporary.resolve().parent != scratch_root:
            _remove_temporary(temporary, scratch_root)
            return _reject("scratch-invalid", "semantic comparison temporary path changed after creation")
        try:
            working_copy = temporary / "working"
            baseline_copy = temporary / "baseline"
            shutil.copytree(working, working_copy, ignore=_ignore_lock)
            if manifest_reader(working_copy) != working_before:
                return _reject(
                    "working-snapshot-mismatch", "working snapshot differs from its source manifest",
                    working_manifest_before=working_before_digest,
                    baseline_manifest_before=baseline_before_digest,
                )
            working_after = manifest_reader(working)
            working_after_digest = _manifest_digest(working_after)
            if working_after != working_before:
                return _reject(
                    "working-copy-unstable", "working copy changed while creating its snapshot",
                    working_manifest_before=working_before_digest,
                    working_manifest_after=working_after_digest,
                    baseline_manifest_before=baseline_before_digest,
                )
            shutil.copytree(baseline_world, baseline_copy, ignore=_ignore_lock)
            if manifest_reader(baseline_copy) != baseline_before:
                return _reject(
                    "baseline-snapshot-mismatch", "baseline snapshot differs from its source manifest",
                    working_manifest_before=working_before_digest,
                    working_manifest_after=working_after_digest,
                    baseline_manifest_before=baseline_before_digest,
                )
            baseline_after = manifest_reader(baseline_world)
            baseline_after_digest = _manifest_digest(baseline_after)
            if baseline_after != baseline_before:
                return _reject(
                    "baseline-copy-unstable", "frozen baseline changed while creating its snapshot",
                    working_manifest_before=working_before_digest,
                    working_manifest_after=working_after_digest,
                    baseline_manifest_before=baseline_before_digest,
                    baseline_manifest_after=baseline_after_digest,
                )

            working_digest, working_count = _logical_digest(working_copy)
            baseline_digest, baseline_count = _logical_digest(baseline_copy)
            working_final = manifest_reader(working)
            baseline_final = manifest_reader(baseline_world)
            working_final_digest = _manifest_digest(working_final)
            baseline_final_digest = _manifest_digest(baseline_final)
            if working_final != working_before:
                return _reject(
                    "working-digest-unstable", "working copy changed during logical comparison",
                    working_manifest_before=working_before_digest,
                    working_manifest_after=working_final_digest,
                    baseline_manifest_before=baseline_before_digest,
                    baseline_manifest_after=baseline_final_digest,
                )
            if baseline_final != baseline_before:
                return _reject(
                    "baseline-digest-unstable", "frozen baseline changed during logical comparison",
                    working_manifest_before=working_before_digest,
                    working_manifest_after=working_final_digest,
                    baseline_manifest_before=baseline_before_digest,
                    baseline_manifest_after=baseline_final_digest,
                )
            matches = working_count == baseline_count and working_digest == baseline_digest
            return WorkingEquivalence(
                matches,
                "logical-equal" if matches else "logical-changed",
                "LevelDB records are identical" if matches else "LevelDB records differ from the frozen baseline",
                working_count,
                baseline_count,
                working_digest,
                baseline_digest,
                working_before_digest,
                working_final_digest,
                baseline_before_digest,
                baseline_final_digest,
            )
        finally:
            _remove_temporary(temporary, scratch_root)
    except Exception as exc:
        return _reject("comparison-failed", f"semantic comparison failed: {type(exc).__name__}: {exc}")


def _logical_digest(world: Path) -> tuple[str, int]:
    db = open_leveldb(world / "db", create_if_missing=False)
    try:
        records = sorted(db.iterate(), key=lambda item: item[0])
        digest = hashlib.sha256()
        for key, value in records:
            digest.update(len(key).to_bytes(8, "little"))
            digest.update(key)
            digest.update(len(value).to_bytes(8, "little"))
            digest.update(value)
        return digest.hexdigest(), len(records)
    finally:
        db.close()


def _non_database(manifest: Manifest) -> Manifest:
    return [row for row in manifest if not str(row.get("path", "")).startswith("db/")]


def _manifest_digest(manifest: Manifest) -> str:
    payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _ignore_lock(directory: str, names: list[str]) -> set[str]:
    return {"LOCK"} if Path(directory).name == "db" and "LOCK" in names else set()


def _link_like(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _remove_temporary(path: Path, allowed_parent: Path) -> None:
    try:
        parent = allowed_parent.resolve()
        if _link_like(path) or path.resolve(strict=False).parent != parent:
            return
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        return


def _reject(mode: str, reason: str, **evidence: str) -> WorkingEquivalence:
    return WorkingEquivalence(False, mode, reason, **evidence)
