import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from core import resource_packs as packs


class ResourcePackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "installed"
        self.source = self.base / "sample/resource_pack"
        textures = self.source / "textures"
        for index, kind in zip(packs.INDEXES, ("blocks", "items")):
            (textures / kind).mkdir(parents=True)
            Image.new("RGBA", (4, 4)).save(textures / kind / "test.png")
            data = {"texture_data": {"test": {"textures": f"textures/{kind}/test"}}}
            (textures / index).write_text(json.dumps(data), encoding="utf8")
        (textures / "items/unrelated.py").write_text("raise AssertionError", encoding="ascii")

    def archive(self):
        path = self.base / "sample.mcpack"
        with ZipFile(path, "w") as archive:
            for file in self.source.rglob("*"):
                if file.is_file():
                    archive.write(file, file.relative_to(self.base).as_posix())
        return path

    def test_manual_install_layouts(self):
        for source in (self.source.parent, self.source, self.source / "textures", self.archive()):
            with self.subTest(source=source), patch.object(packs, "urlopen") as network:
                meta = packs.install(source, root=self.root)
                network.assert_not_called()
                self.assertEqual(packs.installed(self.root), meta)
                self.assertEqual(meta["count"], 2)
                folder = self.root / meta["id"]
                self.assertTrue((folder / "terrain_texture.json").is_file())
                self.assertTrue((folder / "textures/items/test.png").is_file())
                self.assertFalse((folder / "textures/items/unrelated.py").exists())

    def test_download_integrity_before_replacing_active_pack(self):
        data = self.archive().read_bytes()

        def response(*args, **kwargs):
            stream = io.BytesIO(data)
            stream.headers = {"Content-Length": str(len(data))}
            return stream

        with patch.object(packs, "urlopen", side_effect=response):
            with patch.object(packs, "SHA256", hashlib.sha256(data).hexdigest()):
                original = packs.install(root=self.root)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                packs.install(root=self.root)
        self.assertEqual(packs.installed(self.root), original)
        self.assertFalse(list(self.root.glob(".install-*")))

    def test_cancel_does_not_change_active_pack(self):
        original = packs.install(self.source, root=self.root)

        def cancel(text, done, total):
            if done:
                raise packs.Cancelled()

        with self.assertRaises(packs.Cancelled):
            packs.install(self.archive(), root=self.root, report=cancel)
        self.assertEqual(packs.installed(self.root), original)
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_unsafe_archive_or_index_rejected(self):
        archive = self.archive()
        with ZipFile(archive, "a") as writer:
            writer.writestr("../outside", "invalid")
        with self.assertRaises(ValueError):
            packs.install(archive, root=self.root)
        index = self.source / "textures/terrain_texture.json"
        index.write_text(json.dumps({"texture_data": {"bad": {"textures": "textures/../bad"}}}))
        with self.assertRaises(ValueError):
            packs.install(self.source, root=self.root)
        self.assertFalse(packs.installed(self.root))

    def test_invalid_texture_keeps_previous_installation(self):
        original = packs.install(self.source, root=self.root)
        (self.source / "textures/items/test.png").write_bytes(b"invalid")
        with self.assertRaises(OSError):
            packs.install(self.source, root=self.root)
        self.assertEqual(packs.installed(self.root), original)

    def test_incomplete_or_missing_installation(self):
        meta = packs.install(self.source, root=self.root)
        (self.root / meta["id"] / "terrain_texture.json").unlink()
        self.assertFalse(packs.installed(self.root))
        (self.source / "textures/item_texture.json").unlink()
        with self.assertRaises(ValueError):
            packs.install(self.source, root=self.root)
