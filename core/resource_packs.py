"""Optional Bedrock textures. Publish immutable installations via an atomic pointer."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
from urllib.request import Request, urlopen
import uuid
import zipfile

VERSION = "v1.26.40.20-preview"
RELEASE = "https://github.com/Mojang/bedrock-samples/releases"
DOWNLOAD = f"{RELEASE}/download/{VERSION}/bedrock-samples-{VERSION}-full.zip"
SHA256 = "f94ad39b89fb300a392f74c130e7d8d0e8f1ed444602bfc5f0756ab91df18728"
ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "BlockWorkbench/resource_packs"
INDEXES = ("terrain_texture.json", "item_texture.json")
TEXTURES = tuple(f"textures/{name}/" for name in ("blocks", "items", "colormap", "environment", "entity", "misc"))
MAX_TOTAL = 512 * 1024 * 1024
MAX_FILE = 16 * 1024 * 1024
RESERVED = {"aux", "con", "nul", "prn"} | {f"{name}{i}" for name in ("com", "lpt") for i in range(1, 10)}


class Cancelled(Exception):
    pass


def installed(root=ROOT):
    try:
        meta = json.loads((root / "active.json").read_text(encoding="utf8"))
        if (isinstance(meta, dict) and isinstance(meta.get("id"), str) and re.fullmatch("[a-f0-9]{32}", meta["id"])
                and isinstance(meta.get("name"), str) and type(meta.get("count")) is int):
            folder = root / str(meta["id"])
            if folder.resolve().parent == root.resolve() and all((folder / i).is_file() for i in INDEXES):
                return meta
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def _safe(name):
    return (not name.startswith("/") and "\\" not in name and ":" not in name
            and not re.search(r'[\x00-\x1f<>?"|*]', name)
            and all(part and not part.endswith((" ", ".")) and part.lower().split(".")[0] not in RESERVED
                    for part in name.split("/")))


def _validate_index(file):
    source = file.read_text(encoding="utf-8-sig")
    raw = "\n".join(line for line in source.splitlines() if not line.strip().startswith("//"))
    obj = json.loads(raw)
    data = obj.get("texture_data") if isinstance(obj, dict) else None
    if not isinstance(data, dict) or not data or not all(isinstance(entry, dict) for entry in data.values()):
        raise ValueError(f"{file.name} 不包含有效的 texture_data。")
    for entry in data.values():
        textures = entry.get("textures")
        for value in textures if isinstance(textures, list) else [textures]:
            path = value.get("path") if isinstance(value, dict) else value
            if not isinstance(path, str) or not path.startswith("textures/") or not _safe(path):
                raise ValueError(f"{file.name} 包含不支持的贴图路径。")
    if file.read_bytes().startswith(b"\xef\xbb\xbf"):
        file.write_bytes(file.read_bytes()[3:])


def _download(dest, report):
    digest = hashlib.sha256()
    request = Request(DOWNLOAD, headers={"User-Agent": "Block-Workbench"})
    with urlopen(request, timeout=25) as response, dest.open("xb") as output:
        size = int(response.headers.get("Content-Length", 0))
        if size > MAX_TOTAL:
            raise ValueError("下载文件超过大小限制。")
        while chunk := response.read(256 * 1024):
            if output.tell() + len(chunk) > MAX_TOTAL:
                raise ValueError("下载文件超过大小限制。")
            output.write(chunk)
            digest.update(chunk)
            report(f"下载中 · {output.tell() / 1048576:.1f} MB", output.tell(), size)
    if digest.hexdigest() != SHA256:
        raise ValueError("官方资源包 SHA-256 校验失败，请重新下载。")


def _linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


@contextmanager
def _files(source, report):
    files = {}
    if source.is_dir():
        candidates = [source / "resource_pack", source]
        if source.name.lower() == "textures":
            candidates.insert(0, source.parent)
        base = next((d for d in candidates if (d / "textures").is_dir() and
                     ((d / "textures/terrain_texture.json").is_file() or (d / "terrain_texture.json").is_file())), None)
        if not base or _linked(base) or _linked(base / "textures"):
            raise ValueError("请选择包含 textures 的资源包或 Bedrock Samples 文件夹。")
        for index in INDEXES:
            path = base / index
            if path.is_file() and not _linked(path):
                files[index] = path
        for folder, dirs, names in os.walk(base / "textures"):
            report("扫描本地文件", 0, 0)
            dirs[:] = [n for n in dirs if not _linked(Path(folder) / n)]
            for name in names:
                path = Path(folder) / name
                if not _linked(path) and path.is_file():
                    files[path.relative_to(base).as_posix()] = path
                if len(files) > 60000:
                    raise ValueError("资源包文件过多。")
        yield files, lambda path: path.open("rb")
        return
    if source.stat().st_size > MAX_TOTAL:
        raise ValueError("压缩包超过 512 MB。")
    with zipfile.ZipFile(source) as archive:
        if len(archive.filelist) > 60000:
            raise ValueError("压缩包文件过多。")
        for item in archive.infolist():
            if item.is_dir():
                continue
            if (not _safe(item.orig_filename) or item.flag_bits & 1 or
                    stat.S_ISLNK(item.external_attr >> 16) or item.filename in files):
                raise ValueError("压缩包存在非法路径、链接、加密或重复文件。")
            files[item.filename] = item
        yield files, archive.open


def _extract(source, dest, report):
    from PIL import Image

    with _files(source, report) as (files, opener):
        roots = set()
        for name in files:
            if name == INDEXES[0] or name.endswith("/" + INDEXES[0]):
                prefix = name[:-len(INDEXES[0])]
                if prefix + INDEXES[1] in files:
                    roots.add(prefix.removesuffix("textures/"))
        if len(roots) != 1:
            raise ValueError("需要一个完整资源包，含 terrain_texture.json 和 item_texture.json。")
        prefix = roots.pop()
        chosen = {}
        for name, item in files.items():
            if not name.startswith(prefix):
                continue
            path = name[len(prefix):]
            if path.removeprefix("textures/") in INDEXES:
                path = path.removeprefix("textures/")
            elif not (path.startswith(TEXTURES) and path.lower().endswith((".png", ".tga"))):
                continue
            if not _safe(path) or path.casefold() in chosen:
                raise ValueError("资源包包含无效或重名的贴图。")
            chosen[path.casefold()] = (path, item)
        total = 0
        for i, (path, item) in enumerate(chosen.values()):
            report("校验并安装贴图", i, len(chosen))
            target = dest.joinpath(*PurePosixPath(path).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with opener(item) as stream, target.open("xb") as output:
                while chunk := stream.read(128 * 1024):
                    total += len(chunk)
                    if total > MAX_TOTAL or output.tell() + len(chunk) > MAX_FILE:
                        raise ValueError("资源文件超过大小限制。")
                    output.write(chunk)
            if path in INDEXES:
                _validate_index(target)
            else:
                fmt = target.suffix[1:].upper()
                with Image.open(target, formats=[fmt]) as image:
                    if image.width * image.height > 16_777_216:
                        raise ValueError("贴图像素过多。")
                    image.verify()
        if not all(any(k.startswith("textures/" + category + "/") for k in chosen)
                   for category in ("blocks", "items")):
            raise ValueError("缺少方块或物品贴图，无法作为完整资源包使用。")
        return len(chosen) - 2


def install(source=None, *, root=ROOT, report=lambda text, done, total: None):
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".install-") as tmp:
        stage = Path(tmp)
        report("准备安装", 0, 0)
        if source is None:
            source = stage / "download.zip"
            report("正在连接 GitHub", 0, 0)
            _download(source, report)
            name = "Bedrock Samples " + VERSION
        else:
            source = Path(source)
            name = source.name[:100]
        folder = stage / "files"
        folder.mkdir()
        count = _extract(source, folder, report)
        report("正在启用资源包", count, count)
        meta = {"id": uuid.uuid4().hex, "name": name, "count": count}
        pointer = stage / "active.json"
        pointer.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf8")
        folder.rename(root / meta["id"])
        try:
            pointer.replace(root / "active.json")
        except OSError:
            (root / meta["id"]).rename(folder)
            raise
        return meta
