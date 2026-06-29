from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ListTag, LongTag, NamedTag, StringTag, load, tag_display_value

from .leveldb_backend import open_leveldb


DEFAULT_SCOREBOARD_KEY = b"scoreboard"


@dataclass
class ScoreboardData:
    key: bytes
    named_tag: NamedTag
    raw_value: bytes

    @property
    def root(self) -> CompoundTag:
        return self.named_tag.compound


@dataclass(frozen=True)
class ScoreboardScoreEntry:
    score_index: int
    scoreboard_id: int | None
    score: int | None
    kind: str
    name: str
    player_id: str
    entity_id: str
    fake_player_name: str


def load_scoreboard(world_path: Path, key: bytes = DEFAULT_SCOREBOARD_KEY) -> ScoreboardData:
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        try:
            value = db.get(key)
        except Exception:
            tag = _empty_scoreboard()
            buffer = BytesIO()
            tag.save_to(buffer, compressed=False, little_endian=True)
            value = buffer.getvalue()
            return ScoreboardData(key, tag, value)
    finally:
        db.close()
    return ScoreboardData(key, load(value, compressed=False, little_endian=True), value)


def save_scoreboard(world_path: Path, data: ScoreboardData, key: bytes, original_key: bytes | None = None) -> None:
    buffer = BytesIO()
    data.named_tag.save_to(buffer, compressed=False, little_endian=True)
    payload = buffer.getvalue()
    db = open_leveldb(world_path / "db", create_if_missing=False)
    try:
        db.put(key, payload)
        if original_key and original_key != key:
            try:
                db.delete(original_key)
            except Exception:
                pass
    finally:
        db.close()
    data.key = key
    data.raw_value = payload


def scoreboard_key_text(key: bytes) -> str:
    try:
        return key.decode("utf-8")
    except UnicodeDecodeError:
        return "0x" + key.hex()


def parse_scoreboard_key(text: str) -> bytes:
    stripped = text.strip()
    if stripped.startswith("0x"):
        return bytes.fromhex(stripped[2:])
    return stripped.encode("utf-8")


def entries_list(root: CompoundTag) -> ListTag:
    return _ensure_compound_list(root, "Entries")


def criteria_list(root: CompoundTag) -> ListTag:
    return _ensure_compound_list(root, "Criteria")


def objectives_list(root: CompoundTag) -> ListTag:
    return _ensure_compound_list(root, "Objectives")


def display_objectives_list(root: CompoundTag) -> ListTag:
    return _ensure_compound_list(root, "DisplayObjectives")


def subject_kind(entry: CompoundTag) -> str:
    identity_type = _tag_int(entry.get("IdentityType"), _tag_int(entry.get("identityType"), -1))
    if "FakePlayerName" in entry or "PlayerName" in entry:
        return "假名/虚拟玩家"
    if "PlayerId" in entry or identity_type == 1:
        return "玩家"
    if "EntityId" in entry or "ActorUniqueID" in entry or identity_type in {2, 3}:
        return "实体/盔甲架等"
    return "未知主体"


def subject_name(entry: CompoundTag) -> str:
    for key in ("FakePlayerName", "PlayerName", "Name", "playerName"):
        value = entry.get(key)
        if hasattr(value, "py_str") and value.py_str:
            return value.py_str
    for key in ("PlayerId", "EntityId", "ActorUniqueID", "ScoreboardId"):
        value = entry.get(key)
        if hasattr(value, "py_int"):
            return str(value.py_int)
    return ""


def subjects_by_scoreboard_id(root: CompoundTag) -> dict[int, CompoundTag]:
    subjects: dict[int, CompoundTag] = {}
    for entry in entries_list(root):
        if not isinstance(entry, CompoundTag):
            continue
        scoreboard_id = _tag_int(entry.get("ScoreboardId"), None)
        if scoreboard_id is not None:
            subjects[scoreboard_id] = entry
    return subjects


def objective_score_entries(root: CompoundTag, objective: CompoundTag) -> list[ScoreboardScoreEntry]:
    scores = objective.get("Scores")
    if not isinstance(scores, ListTag):
        return []
    subjects = subjects_by_scoreboard_id(root)
    rows: list[ScoreboardScoreEntry] = []
    for score_index, score in enumerate(scores):
        if not isinstance(score, CompoundTag):
            continue
        scoreboard_id = _tag_int(score.get("ScoreboardId"), None)
        value = _tag_int(score.get("Score"), None)
        subject = subjects.get(scoreboard_id) if scoreboard_id is not None else None
        if isinstance(subject, CompoundTag):
            rows.append(
                ScoreboardScoreEntry(
                    score_index=score_index,
                    scoreboard_id=scoreboard_id,
                    score=value,
                    kind=subject_kind(subject),
                    name=subject_name(subject),
                    player_id=tag_to_text(subject.get("PlayerId")),
                    entity_id=tag_to_text(subject.get("EntityId") or subject.get("ActorUniqueID")),
                    fake_player_name=tag_to_text(subject.get("FakePlayerName") or subject.get("PlayerName")),
                )
            )
        else:
            rows.append(
                ScoreboardScoreEntry(
                    score_index=score_index,
                    scoreboard_id=scoreboard_id,
                    score=value,
                    kind="未找到主体",
                    name="",
                    player_id="",
                    entity_id="",
                    fake_player_name="",
                )
            )
    return rows


def remove_objective_score_indexes(objective: CompoundTag, indexes: list[int]) -> None:
    scores = objective.get("Scores")
    if not isinstance(scores, ListTag):
        return
    remove_list_indexes(scores, indexes)


def referenced_scoreboard_ids(root: CompoundTag) -> set[int]:
    referenced: set[int] = set()
    for objective in objectives_list(root):
        if not isinstance(objective, CompoundTag):
            continue
        scores = objective.get("Scores")
        if not isinstance(scores, ListTag):
            continue
        for score in scores:
            if not isinstance(score, CompoundTag):
                continue
            scoreboard_id = _tag_int(score.get("ScoreboardId"), None)
            if scoreboard_id is not None:
                referenced.add(scoreboard_id)
    return referenced


def orphan_subject_indexes(root: CompoundTag) -> list[int]:
    referenced = referenced_scoreboard_ids(root)
    indexes: list[int] = []
    for index, entry in enumerate(entries_list(root)):
        if not isinstance(entry, CompoundTag):
            continue
        scoreboard_id = _tag_int(entry.get("ScoreboardId"), None)
        if scoreboard_id is not None and scoreboard_id not in referenced:
            indexes.append(index)
    return indexes


def remove_subject_indexes_and_scores(root: CompoundTag, indexes: list[int]) -> tuple[int, int]:
    ids: set[int] = set()
    entries = entries_list(root)
    for index in indexes:
        if 0 <= index < len(entries) and isinstance(entries[index], CompoundTag):
            scoreboard_id = _tag_int(entries[index].get("ScoreboardId"), None)
            if scoreboard_id is not None:
                ids.add(scoreboard_id)
    removed_scores = remove_scores_by_scoreboard_ids(root, ids)
    remove_list_indexes(entries, indexes)
    return len(set(indexes)), removed_scores


def remove_subjects_and_scores_by_ids(root: CompoundTag, scoreboard_ids: set[int]) -> tuple[int, int]:
    entries = entries_list(root)
    indexes: list[int] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, CompoundTag):
            continue
        scoreboard_id = _tag_int(entry.get("ScoreboardId"), None)
        if scoreboard_id in scoreboard_ids:
            indexes.append(index)
    removed_scores = remove_scores_by_scoreboard_ids(root, scoreboard_ids)
    remove_list_indexes(entries, indexes)
    return len(indexes), removed_scores


def remove_scores_by_scoreboard_ids(root: CompoundTag, scoreboard_ids: set[int]) -> int:
    if not scoreboard_ids:
        return 0
    removed = 0
    for objective in objectives_list(root):
        if not isinstance(objective, CompoundTag):
            continue
        scores = objective.get("Scores")
        if not isinstance(scores, ListTag):
            continue
        for index in range(len(scores) - 1, -1, -1):
            score = scores[index]
            if not isinstance(score, CompoundTag):
                continue
            scoreboard_id = _tag_int(score.get("ScoreboardId"), None)
            if scoreboard_id in scoreboard_ids:
                del scores[index]
                removed += 1
    return removed


def tag_to_text(tag: Any) -> str:
    return tag_display_value(tag) if tag is not None else ""


def set_compound_value(compound: CompoundTag, key: str, text: str) -> None:
    old = compound.get(key)
    if old is None:
        compound[key] = _guess_tag(text)
        return
    if isinstance(old, ByteTag):
        compound[key] = ByteTag(int(text or "0"))
    elif isinstance(old, IntTag):
        compound[key] = IntTag(int(text or "0"))
    elif isinstance(old, LongTag):
        compound[key] = LongTag(int(text or "0"))
    elif isinstance(old, StringTag):
        compound[key] = StringTag(text)


def add_subject(root: CompoundTag, kind: str, value: str) -> CompoundTag:
    entries = entries_list(root)
    scoreboard_id = _next_scoreboard_id(entries)
    if kind == "玩家":
        entry = CompoundTag({"IdentityType": ByteTag(1), "PlayerId": LongTag(int(value)), "ScoreboardId": LongTag(scoreboard_id)})
    elif kind == "实体/盔甲架等":
        entry = CompoundTag({"IdentityType": ByteTag(2), "EntityId": LongTag(int(value)), "ScoreboardId": LongTag(scoreboard_id)})
    else:
        entry = CompoundTag({"IdentityType": ByteTag(3), "FakePlayerName": StringTag(value), "ScoreboardId": LongTag(scoreboard_id)})
    entries.append(entry)
    return entry


def add_rule(root: CompoundTag, list_name: str, name: str) -> CompoundTag:
    if list_name == "DisplayObjectives":
        item = CompoundTag({"DisplaySlot": StringTag("sidebar"), "ObjectiveName": StringTag(name), "SortOrder": IntTag(0)})
        display_objectives_list(root).append(item)
        return item
    if list_name == "Objectives":
        item = CompoundTag({"Name": StringTag(name), "DisplayName": StringTag(name), "Criteria": StringTag("dummy"), "Scores": ListTag(element_type=10)})
        objectives_list(root).append(item)
        return item
    item = CompoundTag({"Name": StringTag(name), "DisplayName": StringTag(name), "CriteriaName": StringTag("dummy")})
    criteria_list(root).append(item)
    return item


def remove_list_indexes(items: ListTag, indexes: list[int]) -> None:
    for index in sorted(set(indexes), reverse=True):
        if 0 <= index < len(items):
            del items[index]


def clear_entries_by_kind(root: CompoundTag, clear_players: bool, clear_non_players: bool) -> int:
    entries = entries_list(root)
    removed = 0
    for index in range(len(entries) - 1, -1, -1):
        kind = subject_kind(entries[index]) if isinstance(entries[index], CompoundTag) else "未知主体"
        is_player = kind == "玩家"
        if (is_player and clear_players) or ((not is_player) and clear_non_players):
            del entries[index]
            removed += 1
    return removed


def clear_entries_for_scoreboard_id(root: CompoundTag, scoreboard_id: int, clear_players: bool, clear_non_players: bool) -> int:
    entries = entries_list(root)
    removed = 0
    for index in range(len(entries) - 1, -1, -1):
        entry = entries[index]
        if not isinstance(entry, CompoundTag):
            continue
        current_id = _tag_int(entry.get("ScoreboardId"), None)
        if current_id != scoreboard_id:
            continue
        is_player = subject_kind(entry) == "玩家"
        if (is_player and clear_players) or ((not is_player) and clear_non_players):
            del entries[index]
            removed += 1
    return removed


def clear_objective_scores_by_kind(root: CompoundTag, objective: CompoundTag, clear_players: bool, clear_non_players: bool) -> int:
    scores = objective.get("Scores")
    if not isinstance(scores, ListTag):
        return 0
    subjects: dict[int, str] = {}
    for entry in entries_list(root):
        if not isinstance(entry, CompoundTag):
            continue
        scoreboard_id = _tag_int(entry.get("ScoreboardId"), None)
        if scoreboard_id is not None:
            subjects[scoreboard_id] = subject_kind(entry)
    removed = 0
    for index in range(len(scores) - 1, -1, -1):
        score = scores[index]
        if not isinstance(score, CompoundTag):
            continue
        scoreboard_id = _tag_int(score.get("ScoreboardId"), None)
        kind = subjects.get(scoreboard_id, "未知主体")
        is_player = kind == "玩家"
        if (is_player and clear_players) or ((not is_player) and clear_non_players):
            del scores[index]
            removed += 1
    return removed


def _empty_scoreboard() -> NamedTag:
    return NamedTag(CompoundTag({"Criteria": ListTag(element_type=10), "DisplayObjectives": ListTag(element_type=10), "Entries": ListTag(element_type=10), "Objectives": ListTag(element_type=10)}))


def _ensure_compound_list(root: CompoundTag, key: str) -> ListTag:
    value = root.get(key)
    if isinstance(value, ListTag):
        return value
    value = ListTag(element_type=10)
    root[key] = value
    return value


def _tag_int(tag: Any, default: int | None = 0) -> int | None:
    return int(tag.py_int) if tag is not None and hasattr(tag, "py_int") else default


def _guess_tag(text: str):
    try:
        return LongTag(int(text))
    except ValueError:
        return StringTag(text)


def _next_scoreboard_id(entries: ListTag) -> int:
    values = []
    for entry in entries:
        if isinstance(entry, CompoundTag):
            value = _tag_int(entry.get("ScoreboardId"), None)
            if value is not None:
                values.append(value)
    return (max(values) + 1) if values else 1
