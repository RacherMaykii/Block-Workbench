"""Local package transactions. Clients never supply a filesystem path."""
import base64
import hashlib
import json
import re
from uuid import uuid4

from core import chunk_package, constants
from core.mcp_contract import Denied, page
from core.mcp_journal import _atomic
from core.mcp_operations import store_package
from core.plugin_baseline_files import _is_link_like, _reject_symlinks


def _root(archived=False):
    root = constants.CHUNK_LIBRARY
    if root != chunk_package.CHUNK_LIBRARY:
        raise Denied("区块库配置不一致。")
    if archived:
        root = root.with_name(".chunk_library_archive")
    if _is_link_like(root) or root.resolve()!=root.absolute():
        raise Denied("区块库不能使用链接目录。")
    return root


def _file(path, limit):
    if _is_link_like(path) or not path.is_file() or path.stat().st_size>limit:
        raise Denied("区块包文件缺失、过大或使用链接。")
    with path.open("rb") as stream:
        data = stream.read(limit+1)
    if len(data)>limit:
        raise Denied("区块包文件过大。")
    return data


def _entry(folder):
    if _is_link_like(folder) or not folder.is_dir() or folder.name.startswith("."):
        raise Denied("区块包路径异常。")
    content = _file(folder/"metadata.json",2*1024**2)
    meta = json.loads(content)
    if (not isinstance(meta,dict) or meta.get("package_format")!="raw_leveldb_v2"
            or meta.get("raw_package_version")!=chunk_package.RAW_PACKAGE_VERSION
            or meta.get("dimension")!="minecraft:overworld" or meta.get("thumbnail")!="thumbnail.png"
            or not isinstance(meta.get("name"),str) or not meta["name"].isprintable()
            or not isinstance(meta.get("chunks"),list)):
        raise Denied("仅支持主世界原始区块包。")
    size = [meta.get("width_chunks"),meta.get("depth_chunks")]
    if any(type(n)!=int or n<1 for n in size):
        raise Denied("无效区块包尺寸。")
    key = hashlib.sha256(folder.name.encode()+b"\0"+content).hexdigest()[:32]
    return meta,dict(library_id=key,title=meta["name"][:128],size=size,chunks=len(meta["chunks"]))


def _entries(archived):
    root = _root(archived)
    if not root.exists():
        return
    for folder in sorted(root.iterdir()):
        try:
            meta,row = _entry(folder)
        except (Denied,OSError,ValueError,RecursionError):
            continue
        yield folder,meta,row


def list_library(args):
    archived = args.get("archived",False)
    return dict(page([row for _,_,row in _entries(archived)],args),archived=archived)


def _resolve(handle, archived):
    for folder,meta,row in _entries(archived):
        if row["library_id"]==handle:
            _reject_symlinks(folder)
            records = folder/"records"
            if ({p.name for p in folder.iterdir()} != {"thumbnail.png","metadata.json","records"}
                    or not (folder/"thumbnail.png").is_file() or not records.is_dir()):
                raise Denied("区块包目录不完整或含额外文件。")
            expected = {item["file"] for item in meta["chunks"]
                        if isinstance(item,dict) and isinstance(item.get("file"),str)}
            files = list(records.iterdir())
            if (not expected or len(expected)!=row["chunks"] or
                    any(not re.fullmatch(r"-?[0-9]+_-?[0-9]+[.]bin",f) for f in expected) or
                    len(files)!=len(expected) or {p.name for p in files if p.is_file()}!=expected):
                raise Denied("区块包记录目录与清单不符。")
            return folder,meta,row
    raise Denied("区块包不存在或内容已变化，请重新列出区块库。")


def _destination(folder, restore):
    target = _root(not restore)/folder.name
    if target.exists() or _is_link_like(target):
        raise Denied("目标已有同名区块包，不会覆盖。")
    return target


def _load(folder,meta,row):
    def read(x,z):
        return json.loads(_file(folder/"records"/f"{x}_{z}.bin",16*1024**2))
    return decode_package(meta,row,read)


def decode_package(meta,row,read):
    from core.block_editor import parse_subchunk

    width,depth = row["size"]
    if width*depth>16 or width*depth!=row["chunks"] or meta.get("skipped_actor_records"):
        raise Denied("仅支持不超过 16 个区块、无实体记录的完整矩形。")
    records = {}
    origin = None
    budget = 96*1024**2
    for entry in meta["chunks"]:
        x,z = entry["source"]
        i,j = entry["relative"]
        if (not all(type(v)==int for v in (x,z,i,j)) or not 0<=i<width or not 0<=j<depth
                or (i,j) in records or entry["file"]!=f"{x}_{z}.bin"):
            raise Denied("区块包坐标或文件名异常。")
        origin = origin or [x-i,z-j]
        if origin != [x-i,z-j] or max(abs(x),abs(z))>1875000:
            raise Denied("区块坐标不一致。")
        raw = read(x,z)
        if not isinstance(raw,list) or len(raw)>128 or len(raw)!=entry["record_count"]:
            raise Denied("区块记录数不一致。")
        items = records[i,j] = {}
        for item in raw:
            key = base64.b64decode(item["suffix"],validate=True)
            value = base64.b64decode(item["value"],validate=True)
            budget -= len(value)
            if (budget<0 or key in items or key in (b"1",b"2",b"3",b":")
                    or not ((len(key)==2 and key.startswith(b"/") and value)
                            or (len(key)==1 and (43<=key[0]<=65 or key==b"v") and key!=b"/"))):
                raise Denied("不支持实体、待处理刻、重复或异常区块记录。")
            if len(key)==2:
                cy = int.from_bytes(key[1:],signed=True)
                if not -4<=cy<=19 or parse_subchunk(value,cy).cy!=cy:
                    raise Denied("子区块高度与记录不一致。")
            items[key] = value
        if not any(len(k)==2 for k in items):
            raise Denied("缺少子区块。")
    return dict(package_id=uuid4().hex,chunk=origin,title=row["title"],size=row["size"],records=records)


class LibraryTask:
    """Uses the normal review UI but never stages, installs or rolls back a world."""
    cost = 0
    region = {}
    art = ()
    review = True
    picture = None
    progress = 0

    def __init__(self,name,args,clipboard):
        self.operation = name
        self.args = args
        self.item = clipboard.get(args.get("package_id"))
        self.loaded = None
        self.result = {}
        if name=="store_library_package" and not self.item:
            raise Denied("会话区块包不存在。")
        if name=="load_library_package" and len(clipboard)>=8:
            raise Denied("会话剪贴库已满。")

    def prepare(self,undo=None):
        name = self.operation
        if name=="store_library_package":
            _root()
            title,size = self.item["title"],self.item["size"]
            action,before,after = "永久存入","会话剪贴库","本地区块库（新增）"
        else:
            folder,meta,row = _resolve(self.args["library_id"],name=="restore_library_package")
            title,size = row["title"],row["size"]
            if name=="load_library_package":
                self.loaded = _load(folder,meta,row)
                action,before,after = "载入","本地区块库","会话剪贴库"
            elif name=="rename_library_package":
                action,before,after = "更改显示名称",title,self.args["title"]
                if not after.strip() or not after.isprintable() or chunk_package.safe_name(after)!=after:
                    raise Denied("区块包显示名称无效。")
            else:
                restore = name=="restore_library_package"
                _destination(folder, restore)
                if restore:
                    action,before,after = "恢复","本地归档","本地区块库"
                else:
                    action,before,after = "归档","本地区块库","本地归档"
        if not title.isprintable():
            raise Denied("区块包名称无效。")
        self.rows = [dict(field=f"{action} · {title} · {size[0]} × {size[1]}",before=before,after=after)]
        self.progress = 90

    def install(self,stop):
        name = self.operation
        if stop.is_set():
            raise Denied("已取消。")
        if self.loaded:
            self.result = {"package_id":self.loaded["package_id"]}
            return
        if name=="store_library_package":
            _root()
            folder = store_package(self.item).path
        else:
            restore = name=="restore_library_package"
            folder,meta,row = _resolve(self.args["library_id"],restore)
            if stop.is_set():
                raise Denied("已取消。")
            if name=="rename_library_package":
                _atomic(folder/"metadata.json",dict(meta,name=self.args["title"]))
            else:
                target = _destination(folder, restore)
                target.parent.mkdir(exist_ok=True)
                folder.rename(target)
                folder = target
        result = _entry(folder)[1]
        self.result = {"library_id":result["library_id"],"title":result["title"]}

    def cleanup(self):
        self.loaded = self.item = None
