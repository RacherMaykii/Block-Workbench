from pathlib import Path
import json
import stat
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from core.plugin_host.registry import PluginError, PluginManager


class PluginRegistryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.manager = PluginManager(self.root / "data")
        self.manifest = {"schema_version": 1, "id": "sample", "name": "示例", "version": "0.1.0", "host_api": 1, "entry": "example.entry:create_page"}

    def archive(self, additions=None):
        path = self.root / "example.bwplugin"
        files = {"plugin.json": json.dumps(self.manifest), "example/__init__.py": "", "example/entry.py": "def create_page(api, parent=None):\n    return api\n"}
        files.update(additions or {})
        with zipfile.ZipFile(path, "w") as z:
            for name, value in files.items():
                info = zipfile.ZipInfo(name)
                # Windows ZipInfo normalizes backslashes; construct a raw hostile entry.
                info.filename = name
                z.writestr(info, value)
        return path

    def test_install_persists_and_loads_namespaced_entry(self):
        result = self.manager.install(self.archive())
        self.assertEqual(result["id"], "sample")
        reopened = PluginManager(self.manager.data_root)
        self.assertEqual(len(reopened.list_installed()), 1)
        token = object()
        self.assertIs(reopened.create_page("sample", token), token)

    def test_duplicate_does_not_overwrite_installed_code(self):
        path = self.archive()
        self.manager.install(path)
        with self.assertRaisesRegex(PluginError, "已经安装"):
            self.manager.install(path)
        self.assertEqual(len(self.manager.list_installed()), 1)

    def test_upgrade_keeps_old_code_and_plugin_data(self):
        first = self.manager.install(self.archive())
        data = self.manager.data_root / "plugin_data" / "sample"
        data.mkdir(parents=True)
        (data / "project.json").write_text("user data")
        self.manifest["version"] = "0.2.0"
        second = self.manager.install(self.archive({"example/entry.py": "def create_page(api, parent=None):\n    return 'updated'\n"}))
        self.assertTrue(Path(first["path"]).exists())
        self.assertEqual(self.manager.list_installed()[0]["version"], "0.2.0")
        self.assertEqual(self.manager.create_page("sample", None), "updated")
        self.assertEqual((data / "project.json").read_text(), "user data")

    def test_traversal_and_windows_unsafe_names_rejected_before_extraction(self):
        for name in ("../escape.py", "/absolute.py", "C:/drive.py", "example/CON.py", "example/x.py:stream", "example/file. /x.py", "example\\x.py"):
            with self.subTest(name=name):
                with self.assertRaises(PluginError):
                    self.manager.install(self.archive({name: "bad"}))
                self.assertEqual(self.manager.list_installed(), [])
        self.assertFalse((self.root / "escape.py").exists())

    def test_native_dependency_and_case_collision_rejected(self):
        for extra in ({"example/tool.dll": "bad"}, {"EXAMPLE/entry.py": "bad"}):
            with self.assertRaises(PluginError):
                self.manager.install(self.archive(extra))

    def test_missing_entry_and_api_mismatch_leave_no_install(self):
        self.manifest["entry"] = "example.missing:create_page"
        with self.assertRaises(PluginError):
            self.manager.install(self.archive())
        self.manifest["host_api"] = 2
        with self.assertRaises(PluginError):
            self.manager.install(self.archive())
        self.assertEqual(self.manager.list_installed(), [])

    def test_symlink_rejected(self):
        path = self.archive()
        with zipfile.ZipFile(path, "a") as z:
            link = zipfile.ZipInfo("example/link.py")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(link, "../../outside")
        with self.assertRaises(PluginError):
            self.manager.install(path)

    def test_syntax_error_does_not_publish_or_execute(self):
        with self.assertRaisesRegex(PluginError, "语法"):
            self.manager.install(self.archive({"example/entry.py": "def broken(:"}))
        self.assertEqual(self.manager.list_installed(), [])

    def test_navigation_metadata_and_icon_are_validated(self):
        self.manifest.update({
            "description": "在已选区域中制作建筑。",
            "icon": "example/icon.svg",
            "requires_selection": True,
            "clip_action": "AI建筑",
        })
        installed = self.manager.install(self.archive({"example/icon.svg": "<svg/>"}))
        self.assertEqual(installed["description"], "在已选区域中制作建筑。")
        self.assertTrue(installed["requires_selection"])
        self.assertEqual(installed["clip_action"], "AI建筑")
        self.assertEqual(installed["icon"], "example/icon.svg")

        self.manifest["version"] = "0.2.0"
        self.manifest["icon"] = "example/missing.svg"
        with self.assertRaisesRegex(PluginError, "图标不存在"):
            self.manager.install(self.archive())

    def test_uninstall_removes_all_code_versions_and_preserves_plugin_data(self):
        first = self.manager.install(self.archive())
        self.manifest["version"] = "0.2.0"
        second = self.manager.install(self.archive())
        data = self.manager.data_root / "plugin_data" / "sample"
        data.mkdir(parents=True)
        (data / "project.json").write_text("keep", encoding="utf-8")
        self.manager.create_page("sample", object())
        self.assertTrue(any(name.startswith("bw_extension_sample_") for name in __import__("sys").modules))

        result = self.manager.uninstall("sample")

        self.assertEqual(result["removed_versions"], ["0.1.0", "0.2.0"])
        self.assertTrue(result["plugin_data_preserved"])
        self.assertFalse(Path(first["path"]).exists())
        self.assertFalse(Path(second["path"]).exists())
        self.assertEqual((data / "project.json").read_text(encoding="utf-8"), "keep")
        self.assertFalse(any(name.startswith("bw_extension_sample_") for name in __import__("sys").modules))

    def test_uninstall_rejects_tampered_link_tree(self):
        installed = self.manager.install(self.archive())
        marker = Path(installed["path"]) / "example" / "link.py"
        marker.write_text("tampered", encoding="utf-8")
        real_is_link = __import__("core.plugin_host.registry", fromlist=["_is_link"])._is_link
        with patch("core.plugin_host.registry._is_link", side_effect=lambda path: path == marker or real_is_link(path)):
            with self.assertRaisesRegex(PluginError, "包含链接"):
                self.manager.uninstall("sample")
        self.assertTrue(Path(installed["path"]).exists())


if __name__ == "__main__":
    unittest.main()
