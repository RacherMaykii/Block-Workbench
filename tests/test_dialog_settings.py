from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import settings as settings_module
from core.settings import AppSettings, dialog_directory, load_settings, remember_dialog_directory, save_settings


class DialogSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.app_dir = self.root / "app"
        self.app_dir.mkdir()
        self.settings_file = self.app_dir / "settings.json"
        patches = (
            patch.object(settings_module, "APP_DIR", self.app_dir),
            patch.object(settings_module, "SETTINGS_FILE", self.settings_file),
            patch.object(settings_module, "ensure_app_dirs", lambda: self.app_dir.mkdir(exist_ok=True)),
        )
        for active in patches:
            active.start()
            self.addCleanup(active.stop)

    def test_old_settings_load_and_new_directories_round_trip(self):
        self.settings_file.write_text(json.dumps({
            "render_step": 4,
            "open_world_dir": "old-world",
            "save_as_dir": "old-save",
            "map_art_import_dir": "old-map-import",
            "map_art_export_dir": "old-map-export",
        }), encoding="utf-8")

        settings = load_settings()
        self.assertEqual(settings.render_step, 4)
        self.assertEqual(settings.plugin_import_dir, "")
        self.assertEqual(settings.voidstory_project_dir, "")

        directory = self.root / "chosen"
        directory.mkdir()
        for field_name in (
            "map_art_package_import_dir", "plugin_import_dir", "chunk_export_dir",
            "world_tools_export_dir", "diagnostics_export_dir", "voidstory_project_dir",
        ):
            setattr(settings, field_name, str(directory))
        save_settings(settings)
        loaded = load_settings()
        self.assertEqual(loaded.map_art_package_import_dir, str(directory))
        self.assertEqual(loaded.plugin_import_dir, str(directory))
        self.assertEqual(loaded.chunk_export_dir, str(directory))
        self.assertEqual(loaded.world_tools_export_dir, str(directory))
        self.assertEqual(loaded.diagnostics_export_dir, str(directory))
        self.assertEqual(loaded.voidstory_project_dir, str(directory))

    def test_invalid_paths_fall_back_and_cancel_does_not_overwrite(self):
        settings = AppSettings(plugin_import_dir=str(self.root / "missing"))
        self.assertEqual(dialog_directory(settings, "plugin_import_dir"), str(self.app_dir))

        selected_dir = self.root / "selected"
        selected_dir.mkdir()
        selected_file = selected_dir / "plugin.bwplugin"
        selected_file.write_text("x", encoding="utf-8")
        settings.plugin_import_dir = str(selected_file)
        self.assertEqual(dialog_directory(settings, "plugin_import_dir"), str(selected_dir))

        previous = settings.plugin_import_dir
        self.assertFalse(remember_dialog_directory(settings, "plugin_import_dir", ""))
        self.assertEqual(settings.plugin_import_dir, previous)
        self.assertFalse(remember_dialog_directory(settings, "plugin_import_dir", self.root / "missing" / "file.zip"))
        self.assertEqual(settings.plugin_import_dir, previous)
        self.assertTrue(remember_dialog_directory(settings, "plugin_import_dir", selected_file))
        self.assertEqual(settings.plugin_import_dir, str(selected_dir))


if __name__ == "__main__":
    unittest.main()
