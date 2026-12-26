"""One isolated read baseline, reversible deltas and a replayable draft outside the world."""
from base64 import b64encode
from contextlib import closing
from copy import copy
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
from uuid import uuid4

from core import mcp_journal as journal, mcp_operations as ops
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, SESSION_EDITS, SESSION_RECORDS, MUTATIONS, validate, page
from core.mcp_edits import Transaction
from core.mcp_library import decode_package
from core.mcp_records import record_delta
from core.plugin_baseline_files import _directory_size, _is_link_like, _manifest_fingerprint

MAX_STEPS = 512
LOG_LIMIT = 32 * 1024**2
MEMORY_LIMIT = 128 * 1024**2


class Overlay:
    """Read through to the private copy; a None delta masks a deleted key."""
    def __init__(self, db, changes):
        self.db, self.changes = db, changes

    def get(self,key):
        if key not in self.changes:
            return self.db.get(key)
        if self.changes[key] is None:
            raise KeyError(key)
        return self.changes[key]

    def iterate_prefix(self,prefix):
        scan = getattr(self.db,"iterate_prefix",None)
        for key,value in (scan(prefix) if scan else self.db.iterate()):
            if key.startswith(prefix) and key not in self.changes:
                yield key,value
        for key,value in self.changes.items():
            if value is not None and key.startswith(prefix):
                yield key,value

    def iterate(self):
        return self.iterate_prefix(b"")


def _pack(package):
    x,z = package["chunk"]
    chunks, files = [], {}
    for (i,j),items in package["records"].items():
        filename = f"{x+i}_{z+j}.bin"
        chunks.append(dict(source=[x+i,z+j],relative=[i,j],file=filename,record_count=len(items)))
        files[filename] = [dict(suffix=b64encode(k).decode(),value=b64encode(v).decode())
                           for k,v in items.items()]
    return dict(chunks=chunks,files=files,size=package["size"])


def _unpack(data):
    size = data["size"]
    if len(size)!=2 or any(type(n)!=int or not 1<=n<=16 for n in size):
        raise Denied("草稿中的区块包尺寸无效。")
    return decode_package(data,dict(size=size,chunks=len(data["chunks"]),title="草稿"),
                          lambda x,z:data["files"][f"{x}_{z}.bin"])


@dataclass
class Entry:
    instruction: dict
    updates: dict
    rows: list
    cost: int
    old_images: dict
    images: dict


class Draft:
    def __init__(self, tx):
        self.marker = tx.context
        self.grant = tx.grant
        self.path = journal.draft_path(tx.working())
        self.token = uuid4().hex
        self.entries = []
        self.cursor = 0
        self.originals = {}
        self.changes = {}
        self.picture = None
        self.cost = 0
        self.packages = {}
        self.temporary = tempfile.TemporaryDirectory(dir=self.path.parent,prefix=".mcp-view-")
        self.root = Path(self.temporary.name)
        self.stage = self.root/"verified"

    def read(self, reader):
        with closing(open_leveldb(self.stage/"db")) as db:
            return reader(Overlay(db,self.changes),None)

    def info(self,args):
        steps = [dict(step=i+1,operation=e.instruction["name"],count=len(e.rows),
                      patch_id=e.instruction["patch_id"],cost=e.cost,active=i<self.cursor,
                      request_id=e.instruction["args"].get("request_id"))
                 for i,e in enumerate(self.entries)]
        return dict(page(steps,args),status="editing",session_id=self.token,steps=self.cursor,
                    redo=len(self.entries)-self.cursor,records=len(self.changes),cost=self.cost,
                    can_commit=bool(self.changes))

    def update(self, tx):
        # A candidate shares immutable prior entries; only publish after journal replacement.
        result = copy(self)
        result.originals = self.originals.copy()
        result.packages = self.packages.copy()
        if tx.operation=="undo_edit_step":
            if not self.cursor:
                raise Denied("没有可撤销的草稿步骤。")
            result.cursor -= 1
        elif tx.operation=="redo_edit_step":
            if self.cursor==len(self.entries):
                raise Denied("没有可重做的草稿步骤。")
            result.cursor += 1
        else:
            result.entries = self.entries[:self.cursor]
            with closing(open_leveldb(self.stage/"db")) as db:
                result.append(tx,db)
            result.packages = {key:result.packages[key] for entry in result.entries
                               for key in entry.instruction["packages"].values()}
        result.merge()
        if result.cost>tx.remaining:
            raise Denied("本次授权剩余额度不足。")
        return result

    def append(self,tx,db):
        if len(self.entries)>=MAX_STEPS or self.cost+tx.cost>tx.remaining:
            raise Denied("草稿步骤或授权额度不足，请先提交或放弃。")
        view = Overlay(db,self.changes)
        tx.root,tx.stage = self.root,self.stage
        tx.chunks = set().union(*(c[3] for c in tx.commands))
        tx.rows,tx.art = [],[]
        if tx.operation in SESSION_RECORDS:
            updates,tx.rows = record_delta(tx,view)
            tx.old_images,tx.images = {},{}
        else:
            source = ops.read_chunks(view,tx.chunks,tx.check,radius=2)
            if tx.operation=="copy_chunks":
                ops.chunks(tx,tx.operation,tx.args,tx.chunks,None,source)
                return
            updates = tx.transform(source)
        if not updates:
            raise Denied("该步骤没有改变记录。")
        for key in updates:
            if key not in self.originals:
                try:
                    self.originals[key] = db.get(key)
                except KeyError:
                    self.originals[key] = None
        packages = {}
        for _,data,_,_,package in tx.commands:
            if package:
                packed = _pack(package)
                key = journal.digest(packed)
                self.packages[key] = packed
                packages[data["package_id"]] = key
        command = dict(name=tx.operation,args=tx.args,packages=packages,patch_id=tx.token)
        entry = Entry(command,updates,tx.rows,tx.cost,tx.old_images,tx.images)
        self.entries.append(entry)
        self.cursor += 1
        self.cost += tx.cost
        self.changes = self.changes | updates
        payload = sum(len(v) for v in self.originals.values() if v)
        payload += sum(len(v) for e in self.entries for v in e.updates.values() if v)
        if payload>MEMORY_LIMIT:
            raise Denied("草稿历史数据过大，请分次提交。")

    def merge(self):
        active = self.entries[:self.cursor]
        self.cost = sum(e.cost for e in active)
        merged = {}
        self.old_images, self.images = {},{}
        self.rows = []
        for entry in active:
            merged.update(entry.updates)
            for pair,image in entry.old_images.items():
                self.old_images.setdefault(pair,image)
            self.images.update(entry.images)
            self.rows.extend(entry.rows)
        self.changes = {k:v for k,v in merged.items() if self.originals[k]!=v}
        self.originals = {k:self.originals[k] for e in self.entries for k in e.updates}
        self.picture = None

    def save(self):
        payload = dict(version=1,world=self.marker["session_id"],base=self.base,grant=self.grant,
                       token=self.token,cursor=self.cursor,steps=[e.instruction for e in self.entries],
                       packages=self.packages)
        body = dict(payload=payload,digest=journal.digest(payload))
        if len(json.dumps(body,allow_nan=False))>LOG_LIMIT:
            raise Denied("恢复日志超过 32 MiB，请分次提交。")
        if _is_link_like(self.path):
            raise Denied("恢复日志路径异常。")
        journal._atomic(self.path,body)

    def replay(self,tx):
        if _is_link_like(self.path) or self.path.stat().st_size>LOG_LIMIT:
            raise Denied("恢复日志路径或大小异常。")
        log = json.loads(self.path.read_text(encoding="ascii"))
        data = log["payload"]
        if (log["digest"]!=journal.digest(data) or data["version"]!=1 or data["base"]!=self.base
                or data["world"]!=self.marker["session_id"] or data["grant"]!=self.grant
                or type(data["cursor"])!=int or not 0<=data["cursor"]<=len(data["steps"])<=MAX_STEPS):
            raise Denied("草稿校验失败，或存档、选区及权限与原会话不一致。")
        self.token = data["token"]
        with closing(open_leveldb(self.stage/"db")) as db:
            for step in data["steps"]:
                tx.check()
                name,args = step["name"], step["args"]
                if name not in SESSION_EDITS or name=="copy_chunks" or args.get("dry_run"):
                    raise Denied("草稿包含不支持的操作。")
                validate(args,MUTATIONS[name]["inputSchema"])
                library = {pid:_unpack(data["packages"][key]) for pid,key in step["packages"].items()}
                item = copy(tx)
                item.operation,item.args = name,args
                item.token = step["patch_id"]
                if len(item.token)!=32 or any(c not in "0123456789abcdef" for c in item.token):
                    raise Denied("草稿步骤编号无效。")
                item.commands,item.cost = ops.parts(name,args,tx.allowed,tx.scopes,library)
                self.append(item,db)
        self.cursor = data["cursor"]
        self.merge()

    def initialize(self,tx):
        from core.plugin_baseline_files import _copy_ignore, _exclusive_existing_lock, _reject_symlinks, _file_manifest
        from core.world_changes import exclusive_world
        import shutil

        world = tx.working()
        with tx.session.lock, exclusive_world(world), _exclusive_existing_lock(world/"db"/"LOCK"):
            tx.working()
            _reject_symlinks(world)
            if shutil.disk_usage(self.root).free < _directory_size(world)+32*1024**2:
                raise Denied("磁盘空间不足，无法创建编辑基线。")
            tx.stage,tx.copied = self.stage,[]
            shutil.copytree(world,self.stage,ignore=_copy_ignore,copy_function=tx.copy_file)
            files = sorted(tx.copied,key=lambda row: Path(row["path"]))
            if _file_manifest(self.stage)!=files:
                raise Denied("初始副本校验失败。")
            self.base = _manifest_fingerprint(files)
        if tx.operation=="resume_edit_session":
            self.replay(tx)
        else:
            self.merge()


class DraftTask(Transaction):
    """No install or world history for a step. Its scratch directory belongs to the draft."""
    def cleanup(self):
        pass

    def prepare(self,undo=None):
        self.working()
        self.check()
        self.progress = 10
        if self.draft is None:
            self.draft = Draft(self)
            self.draft.initialize(self)
        if self.operation not in {"begin_edit_session","resume_edit_session"}:
            self.draft = self.draft.update(self)
        self.check()
        self.art = []
        self.rows = self.draft.rows
        self.chunks = set(self.draft.images)
        self.old_images,self.images = self.draft.old_images,self.draft.images
        self.progress = 90

    def publish(self):
        self.check()
        self.working()
        self.draft.save()


class DraftCommit(Transaction):
    def prepare(self,undo=None):
        self.working()
        draft = self.draft
        if not draft.changes:
            raise Denied("没有需要提交的差异。")
        self.draft_actions = {e.instruction["name"] for e in draft.entries[:draft.cursor]}
        self.rows,self.art = draft.rows,[]
        self.chunks = set(draft.images)
        self.old_images,self.images = draft.old_images,draft.images
        self.progress = 90

    def install(self,cancelled):
        # The writable copy and the one native batch exist only after human approval.
        super().prepare()
        super().install(cancelled)
        self.draft = None

    def execute(self):
        draft = self.draft
        if _manifest_fingerprint(self.before)!=draft.base:
            raise Denied("存档在编辑期间已变化，未应用草稿。")
        self.check()
        self.old_records,self.records = {},{}
        # Materialize refresh data once, not two full chunk copies per history step.
        if self.chunks:
            with closing(open_leveldb(draft.stage/"db")) as db:
                for source,target in ((db,self.old_records),(Overlay(db,draft.changes),self.records)):
                    for pair,items in ops.read_chunks(source,self.chunks,self.check).items():
                        target[pair] = [(k,v) for k,v in items.items() if k!=b"digp"]
        ops.write_checked(self.stage,draft.changes)
