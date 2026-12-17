from __future__ import annotations

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from core import map_art as map_art_mod
from core.bedrock_nbt import (
    ByteArrayTag,
    ByteTag,
    CompoundTag,
    IntTag,
    ListTag,
    LongTag,
    NamedTag,
    ShortTag,
    StringTag,
    load,
)
from core.leveldb_backend import detect_backend, open_leveldb
from core.map_art_flags import apply_map_lock, item_locator_enabled, set_item_locator
from core.player_data import InventoryItem
from ui.map_art_dialog import MapArtDialog


ORIGINAL = bytes((255, 0, 0, 255)) * (128 * 128)
REPLACEMENT = bytes((0, 255, 0, 255)) * (128 * 128)


def _serialize(root: CompoundTag) -> bytes:
    buffer = BytesIO()
    NamedTag(root).save_to(buffer, compressed=False, little_endian=True)
    return buffer.getvalue()


def _parse(record: bytes) -> CompoundTag:
    return load(record, compressed=False, little_endian=True).compound


def _map_root(locked: bool | None = False, map_id: int = 5) -> CompoundTag:
    root = CompoundTag(
        {
            "colors": ByteArrayTag(bytearray(ORIGINAL)),
            "decorations": ListTag(),
            "dimension": ByteTag(0),
            "fullyExplored": ByteTag(0),
            "height": ShortTag(128),
            "mapId": LongTag(map_id),
            "parentMapId": LongTag(-1),
            "scale": ByteTag(4),
            "unlimitedTracking": ByteTag(0),
            "width": ShortTag(128),
            "xCenter": IntTag(0),
            "zCenter": IntTag(0),
        }
    )
    if locked is not None:
        root["mapLocked"] = ByteTag(1 if locked else 0)
    return root


def _filled_item(locator: bool | None = None) -> InventoryItem:
    tag = CompoundTag({"map_uuid": LongTag(5)})
    if locator is not None:
        tag["map_display_players"] = ByteTag(1 if locator else 0)
    raw = CompoundTag(
        {
            "Count": ByteTag(1),
            "Damage": ShortTag(0),
            "Name": StringTag("minecraft:filled_map"),
            "Slot": ByteTag(0),
            "tag": tag,
        }
    )
    return InventoryItem("Inventory", 0, "minecraft:filled_map", 1, 0, raw)


def _backend_available() -> bool:
    try:
        return detect_backend()["backend_available"] == "true"
    except Exception:
        return False


class ApplyMapLockTests(unittest.TestCase):
    def test_sets_and_clears_the_byte(self) -> None:
        record = _serialize(_map_root(locked=False))
        locked = _parse(apply_map_lock(record, True))
        unlocked = _parse(apply_map_lock(record, False))
        self.assertEqual(locked["mapLocked"].py_int, 1)
        self.assertEqual(unlocked["mapLocked"].py_int, 0)
        self.assertEqual(bytes(locked["colors"].value), ORIGINAL)

    def test_none_leaves_the_record_untouched(self) -> None:
        record = _serialize(_map_root(locked=True))
        self.assertEqual(apply_map_lock(record, None), record)

    def test_inserts_the_tag_when_the_record_has_none(self) -> None:
        record = _serialize(_map_root(locked=None))
        patched = apply_map_lock(record, True)
        parsed = _parse(patched)
        self.assertEqual(parsed["mapLocked"].py_int, 1)
        self.assertEqual(parsed["mapId"].py_int, 5)
        self.assertEqual(bytes(parsed["colors"].value), ORIGINAL)


class ItemLocatorFlagTests(unittest.TestCase):
    def test_set_and_read_the_locator_flag(self) -> None:
        item = _filled_item(None)
        self.assertFalse(item_locator_enabled(item.raw))
        set_item_locator(item.raw, True)
        self.assertTrue(item_locator_enabled(item.raw))
        set_item_locator(item.raw, False)
        self.assertFalse(item_locator_enabled(item.raw))

    def test_creates_the_tag_compound_when_missing(self) -> None:
        raw = CompoundTag({"Name": StringTag("minecraft:filled_map")})
        set_item_locator(raw, True)
        self.assertTrue(item_locator_enabled(raw))


class MapArtDialogLocatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.application = QApplication.instance() or QApplication([])
        self.image = QImage(128, 128, QImage.Format.Format_RGBA8888)

    def test_option_is_hidden_without_an_item(self) -> None:
        dialog = MapArtDialog("map_5", self.image)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.locator_checkbox.isHidden())

    def test_option_reflects_the_item_state(self) -> None:
        dialog = MapArtDialog("map_5", self.image, item=_filled_item(True))
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.locator_checkbox.isHidden())
        self.assertTrue(dialog.locator_map)


@unittest.skipUnless(_backend_available(), "LevelDB backend is not available")
class ReplaceMapArtLockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.world = Path(self.temporary.name) / "world"
        (self.world / "db").mkdir(parents=True)

    def _write(self, map_id: int, locked: bool) -> None:
        db = open_leveldb(self.world / "db", create_if_missing=True)
        try:
            db.put(f"map_{map_id}".encode("utf-8"), _serialize(_map_root(locked=locked, map_id=map_id)))
        finally:
            db.close()

    def _read(self, map_id: int) -> bytes:
        db = open_leveldb(self.world / "db", create_if_missing=False)
        try:
            return db.get(f"map_{map_id}".encode("utf-8"))
        finally:
            db.close()

    def _flag_and_colors(self, map_id: int) -> tuple[int, bytes]:
        record = self._read(map_id)
        parsed = _parse(record)
        offset, length = map_art_mod._find_colors(record)
        return parsed["mapLocked"].py_int, record[offset : offset + length]

    def test_checked_option_locks_the_replaced_map(self) -> None:
        self._write(5, locked=False)
        map_art_mod.replace_map_art(self.world, b"map_5", REPLACEMENT, lock_map=True)
        flag, colors = self._flag_and_colors(5)
        self.assertEqual(flag, 1)
        self.assertEqual(colors, REPLACEMENT)

    def test_unchecked_option_unlocks_the_replaced_map(self) -> None:
        self._write(5, locked=True)
        map_art_mod.replace_map_art(self.world, b"map_5", REPLACEMENT, lock_map=False)
        flag, colors = self._flag_and_colors(5)
        self.assertEqual(flag, 0)
        self.assertEqual(colors, REPLACEMENT)

    def test_default_keeps_the_existing_lock_state(self) -> None:
        self._write(5, locked=True)
        self._write(6, locked=False)
        map_art_mod.replace_map_art(self.world, b"map_5", REPLACEMENT)
        map_art_mod.replace_map_art(self.world, b"map_6", REPLACEMENT)
        self.assertEqual(self._flag_and_colors(5)[0], 1)
        self.assertEqual(self._flag_and_colors(6)[0], 0)


if __name__ == "__main__":
    unittest.main()
