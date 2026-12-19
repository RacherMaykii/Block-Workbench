import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from shiboken6 import delete

from core import flat_world_layers as layers, leveldb_backend, settings, world_creation as worlds
from core.bedrock_nbt import ByteTag, IntTag, LongTag
from core.level_dat import get_int, get_string, read_level_dat


class NewWorldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name).resolve()
        workspace = self.parent / "workspace"
        for module in (worlds, layers):
            local = patch.object(module, "APP_WORKSPACE", workspace)
            local.start()
            self.addCleanup(local.stop)

    def test_flat_order_height_and_types(self):
        flat = layers.PRESETS["城市建设"]
        self.assertEqual(flat.surface, 63)
        self.assertEqual(flat.adjust(2, 70).surface, 70)
        for preset in layers.PRESETS.values():
            data = json.loads(preset.encode())
            self.assertEqual(data["block_layers"][0]["block_name"], "minecraft:bedrock")
            self.assertEqual(data["block_layers"][-1]["block_name"], "minecraft:" + preset.layers[0][0])
            self.assertEqual(data["encoding_version"], 6)
        tag = worlds.NewWorld(flat=flat).level_tag().compound
        self.assertIsInstance(tag["GameType"], IntTag)
        self.assertIsInstance(tag["RandomSeed"], LongTag)
        self.assertIsInstance(tag["showcoordinates"], ByteTag)
        self.assertEqual(tag["Generator"].py_int, 2)
        self.assertEqual(tag["SpawnY"].py_int, 32767)

    def test_invalid_settings(self):
        for kwargs in (dict(seed=2**63), dict(seed=-(2**63)-1), dict(spawn=(0, -62, 0)),
                       dict(flat=layers.FlatLayers(1, ())), dict(flat=layers.FlatLayers(8, layers.CLASSIC.layers)),
                       dict(flat=layers.FlatLayers(1, (("bedrock", 383),))),
                       dict(flat=layers.FlatLayers(1, (("bad", 2),)))):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                worlds.NewWorld(**kwargs).validate()

    def test_no_overwrite_or_traversal(self):
        existing = self.parent / "World"
        existing.mkdir()
        marker = existing / "level.dat"
        marker.write_bytes(b"keep")
        for name in ("..", ".", "../a", "a/b", "NUL.txt", "CON", "world.", "a:b", "", "minecraftWorlds"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                worlds.creation_target(self.parent, name)
        with self.assertRaises(ValueError):
            worlds.creation_target(existing, "test")
        self.assertEqual(worlds.creation_target(self.parent, "World"), self.parent / "World_2")
        with patch.object(worlds, "open_leveldb", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                worlds.create_world(self.parent, worlds.NewWorld(name="World"))
        self.assertEqual(list(self.parent.iterdir()), [existing])
        self.assertEqual(marker.read_bytes(), b"keep")

    def test_preset_and_settings(self):
        layers.save_preset("sample", layers.CLASSIC)
        with self.assertRaises(FileExistsError):
            layers.save_preset("sample", layers.CLASSIC)
        self.assertEqual(dict(layers.personal_presets()), {"sample": layers.CLASSIC})
        with patch.object(settings, "SETTINGS_FILE", self.parent / "settings.json"):
            config = settings.AppSettings()
            settings.remember_dialog_directory(config, "new_world_dir", self.parent)
            settings.save_settings(config)
            self.assertEqual(settings.load_settings().new_world_dir, str(self.parent))
            self.assertEqual(settings.load_settings().open_world_dir, "")

    def test_native_reopen_and_duplicate(self):
        if leveldb_backend.detect_backend({"mode": "builtin"})["backend_available"] != "true":
            self.skipTest("Native DLL not installed")
        with patch.object(leveldb_backend, "_load_backend_config", return_value={"mode": "builtin"}):
            first = worlds.create_world(self.parent, worlds.NewWorld())
            second = worlds.create_world(self.parent, worlds.NewWorld(
                flat=None, seed=-(2**63), spawn=(5, 80, -2), starting_map=True, bonus_chest=True))
            self.assertEqual(second.name, first.name + "_2")
            for path in (first, second):
                db = leveldb_backend.open_leveldb(path / "db")
                try:
                    self.assertIsNone(next(db.iterate(), None))
                finally:
                    db.close()
                info = read_level_dat(path)
                self.assertEqual(get_string(info, "LevelName"), "新的世界")
                self.assertEqual(info.header_version, 10)
            self.assertEqual(get_int(info, "Generator"), 1)
            self.assertEqual(get_int(info, "RandomSeed"), -(2**63))
            self.assertEqual(get_int(info, "SpawnZ"), -2)
            self.assertEqual(get_int(info, "startWithMapEnabled"), 1)
            self.assertNotIn("FlatWorldLayers", info.root)

    def test_dialog_modes_and_layers(self):
        from ui.new_world_dialog import NewWorldDialog

        app = QApplication.instance() or QApplication([])
        dialog = NewWorldDialog(None, self.parent)
        self.addCleanup(delete, dialog)
        flat, infinite = (dialog.generators.widget(i) for i in range(2))
        flat.seed.setText("12")
        flat.editor.modify("copy")
        flat.editor.modify("down")
        flat.editor.count.setValue(5)
        self.assertEqual(flat.editor.value().layers[1], ("grass_block", 5))
        dialog.kind.group.button(1).click()
        infinite.seed.setText("-15")
        infinite.chest.setChecked(True)
        dialog.kind.group.button(0).click()
        self.assertIs(dialog.generators.currentWidget(), flat)
        self.assertEqual(flat.seed.text(), "12")
        dialog.kind.group.button(1).click()
        dialog.apply_rules(True)
        dialog.submit()
        self.assertTrue(dialog.options.bonus_chest)
        self.assertTrue(dialog.options.rules["keepinventory"])
        self.assertIsNone(dialog.options.flat)
        self.assertEqual(dialog.options.seed, -15)
        self.assertFalse(list(self.parent.iterdir()))

    def test_grid_does_not_export_virtual_bounds(self):
        from ui.map_view import MapView

        app = QApplication.instance() or QApplication([])
        view = MapView()
        self.addCleanup(delete, view)
        view.set_empty_grid()
        bounds = view.map_bounds
        view.locate_chunk(-2000, 5000)
        self.assertEqual(view.map_bounds, bounds)
        self.assertFalse(view.tiles)
        view.set_scene_bounds((0, 0, 0, 0))
        self.assertFalse(view.empty_grid)
