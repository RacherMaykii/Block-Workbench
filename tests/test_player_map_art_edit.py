from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog

from core import map_art as map_art_mod
from core.bedrock_nbt import ByteArrayTag, ByteTag, CompoundTag, IntTag, ListTag, LongTag, NamedTag, ShortTag, StringTag, load
from core.leveldb_backend import detect_backend, open_leveldb
from core.player_data import InventoryItem, PlayerEntry, map_key_candidates

import ui.player_dialog as player_dialog


RED = bytes((255, 0, 0, 255)) * (128 * 128)
BLUE = bytes((0, 0, 255, 255)) * (128 * 128)
GREEN = bytes((0, 255, 0, 255)) * (128 * 128)

_APPLICATION: QApplication | None = None


def _ensure_application() -> QApplication:
    global _APPLICATION
    _APPLICATION = QApplication.instance() or QApplication([])
    return _APPLICATION


def _backend_available() -> bool:
    try:
        return detect_backend()["backend_available"] == "true"
    except Exception:
        return False


def _write_map_record(world: Path, map_id: int, rgba: bytes) -> None:
    root = CompoundTag(
        {
            "colors": ByteArrayTag(bytearray(rgba)),
            "decorations": ListTag(),
            "dimension": ByteTag(0),
            "fullyExplored": ByteTag(0),
            "height": ShortTag(128),
            "mapId": LongTag(map_id),
            "mapLocked": ByteTag(0),
            "parentMapId": LongTag(-1),
            "scale": ByteTag(4),
            "unlimitedTracking": ByteTag(0),
            "width": ShortTag(128),
            "xCenter": IntTag(0),
            "zCenter": IntTag(0),
        }
    )
    buffer = BytesIO()
    NamedTag(root).save_to(buffer, compressed=False, little_endian=True)
    db = open_leveldb(world / "db", create_if_missing=True)
    try:
        db.put(f"map_{map_id}".encode("utf-8"), buffer.getvalue())
    finally:
        db.close()


def _read_colors(world: Path, map_id: int) -> bytes:
    db = open_leveldb(world / "db", create_if_missing=False)
    try:
        raw = db.get(f"map_{map_id}".encode("utf-8"))
    finally:
        db.close()
    offset, length = map_art_mod._find_colors(raw)
    return raw[offset : offset + length]


def _read_lock(world: Path, map_id: int) -> int:
    db = open_leveldb(world / "db", create_if_missing=False)
    try:
        raw = db.get(f"map_{map_id}".encode("utf-8"))
    finally:
        db.close()
    return load(raw, compressed=False, little_endian=True).compound["mapLocked"].py_int


def _filled_map_item(map_uuid: int, name_index: int | None = None, damage: int = 0) -> InventoryItem:
    # Real Bedrock records order map_name_index before map_uuid, which used to
    # make the old resolver open map_<name_index> instead of the real record.
    tag = CompoundTag()
    if name_index is not None:
        tag["map_name_index"] = IntTag(name_index)
    tag["map_uuid"] = LongTag(map_uuid)
    raw = CompoundTag(
        {
            "Count": ByteTag(1),
            "Damage": ShortTag(damage),
            "Name": StringTag("minecraft:filled_map"),
            "Slot": ByteTag(0),
            "WasPickedUp": ByteTag(0),
            "tag": tag,
        }
    )
    return InventoryItem("Inventory", 0, "minecraft:filled_map", 1, damage, raw)


class _StubMapArtDialog:
    colors: bytes = GREEN
    result = QDialog.DialogCode.Accepted
    lock_map = True
    locator_map = False

    def __init__(self, key_text: str, image, parent=None, item=None) -> None:
        self.key_text = key_text
        self.replacement_image = image
        self.replacement_colors = self.colors

    def exec(self):
        return self.result


class MapKeyCandidateTests(unittest.TestCase):
    def test_uuid_is_used_before_map_name_index(self) -> None:
        candidates = map_key_candidates(_filled_map_item(5001, name_index=1))
        self.assertEqual(candidates[0], b"map_5001")
        self.assertNotIn(b"map_1", candidates)

    def test_damage_is_a_legacy_fallback(self) -> None:
        item = InventoryItem("Inventory", 0, "minecraft:filled_map", 1, 7, CompoundTag())
        self.assertEqual(map_key_candidates(item), [b"map_7"])

    def test_empty_map_is_not_treated_as_map_art(self) -> None:
        raw = CompoundTag({"Count": ByteTag(1), "Name": StringTag("minecraft:empty_map"), "Slot": ByteTag(0)})
        item = InventoryItem("Inventory", 0, "minecraft:empty_map", 1, 0, raw)
        self.assertFalse(item.is_map)
        self.assertEqual(map_key_candidates(item), [])


@unittest.skipUnless(_backend_available(), "LevelDB backend is not available")
class InventoryMapEditTests(unittest.TestCase):
    def setUp(self) -> None:
        _ensure_application()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.world = Path(self.temporary.name) / "world"
        (self.world / "db").mkdir(parents=True)
        _write_map_record(self.world, 1, RED)
        _write_map_record(self.world, 5001, BLUE)

    def _run(self, item: InventoryItem, stub) -> None:
        player = PlayerEntry(
            key=b"~local_player",
            key_text="~local_player",
            is_local=True,
            parsed=True,
            root=CompoundTag({"Inventory": ListTag()}),
            named_tag=None,
            raw_value=b"",
            inventory=[item],
        )
        dialog = player_dialog.PlayerDialog(self.world, player)
        self.addCleanup(dialog.deleteLater)
        with patch.object(player_dialog, "MapArtDialog", stub), patch.object(
            player_dialog.QMessageBox, "information"
        ), patch.object(player_dialog.QMessageBox, "critical"):
            dialog.open_inventory_map(item)

    def test_accepting_dialog_writes_the_replacement(self) -> None:
        self._run(_filled_map_item(5001, name_index=1), _StubMapArtDialog)
        self.assertEqual(_read_colors(self.world, 5001), GREEN)
        self.assertEqual(_read_colors(self.world, 1), RED)
        self.assertEqual(_read_lock(self.world, 5001), 1)

    def test_locator_option_sets_the_item_flag(self) -> None:
        class _Locator(_StubMapArtDialog):
            locator_map = True

        item = _filled_map_item(5001, name_index=1)
        self._run(item, _Locator)
        self.assertEqual(item.raw["tag"]["map_display_players"].py_int, 1)
        self.assertEqual(_read_colors(self.world, 5001), GREEN)

    def test_non_locator_option_clears_the_item_flag(self) -> None:
        item = _filled_map_item(5001, name_index=1)
        item.raw["tag"]["map_display_players"] = ByteTag(1)
        self._run(item, _StubMapArtDialog)
        self.assertEqual(item.raw["tag"]["map_display_players"].py_int, 0)

    def test_cancelled_dialog_keeps_the_original(self) -> None:
        class _Cancelled(_StubMapArtDialog):
            result = QDialog.DialogCode.Rejected

        self._run(_filled_map_item(5001, name_index=1), _Cancelled)
        self.assertEqual(_read_colors(self.world, 5001), BLUE)
        self.assertEqual(_read_colors(self.world, 1), RED)
        self.assertEqual(_read_lock(self.world, 5001), 0)


if __name__ == "__main__":
    unittest.main()
