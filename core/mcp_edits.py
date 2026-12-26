"""MCP transactions: build a verified DB in isolation. Never install to an original world."""
from contextlib import closing
from dataclasses import dataclass
import hashlib
from math import prod
from pathlib import Path
import shutil
import tempfile

from core.bedrock_db import make_chunk_key, parse_chunk_key
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, ART, CHUNKS, WORLD_WRITES
from core import mcp_journal, mcp_operations as ops
from core.plugin_api import PluginHostAPI
from core.plugin_baseline_files import (
    _copy_ignore, _file_manifest, _reject_symlinks, probe_existing_db_lock, _exclusive_existing_lock, _directory_size,
)
from core.plugin_contract import _canonical_state
from core.world_changes import changed, exclusive_world, revision


LIMIT = 4096
BUDGET = 262144


def bounds(name, args, allowed):
    if name == "set_biome":
        cx, cz = args["chunk"]
        if (cx, cz) not in allowed:
            raise Denied("区块不在授权范围内。")
        return {"chunk": [cx, cz]}
    if name in ("submit_patch", "submit_states"):
        points = [tuple(row["pos"]) for row in args["changes"]]
        if len(points) != len(set(points)):
            raise Denied("同一补丁不能重复指定坐标。")
        start = list(map(min, zip(*points)))
        stop = [max(axis) + 1 for axis in zip(*points)]
    else:
        start = args.get("pos", args.get("origin"))
        stop = [a + n for a, n in zip(start, args.get("size", (1, 1, 1)))]
    size = [b - a for a, b in zip(start, stop)]
    large = name in ("edit_area", "replace_area")
    if (max(size) > (256 if large else 64) or prod(size) > (65536 if large else LIMIT)
            or start[1] < -64 or stop[1] > 320):
        raise Denied("超出主世界高度或操作体积限制。")
    for cx in range(start[0] // 16, (stop[0] - 1) // 16 + 1):
        for cz in range(start[2] // 16, (stop[2] - 1) // 16 + 1):
            if (cx, cz) not in allowed:
                raise Denied("修改范围超出授权选区，或选区内有缺口。")
    return {"min": start, "max": stop}


def _changes(api, baseline, region, args):
    # Sample the surrounding chunk(s) within the grant, so a single-cell edit
    # can use existing states even when no version-specific template is available.
    sample = {key: list(value) for key, value in region.items()}
    for i in (0, 2):
        sample["min"][i] = region["min"][i] // 16 * 16
        sample["max"][i] = ((region["max"][i] - 1) // 16 + 1) * 16
    if prod(b-a for a, b in zip(sample["min"], sample["max"])) > 65536:
        sample = region
    scene = api.read_region_preview(baseline, sample)
    pool = {}
    templates = {}
    for state in scene["template_states"]:
        templates.setdefault(state["name"], {})[_canonical_state(state)] = state
    for cell in scene["blocks"]:
        if not cell.get("read_status"):
            state = cell["state"]
            pool.setdefault(state["name"], {})[_canonical_state(state)] = state
    targets = {tuple(row["pos"]): row for row in args.get("changes", [])}
    changes = []
    for cell in scene["blocks"]:
        pos, before = cell["pos"], cell["state"]
        if not all(a <= n < b for n, a, b in zip(pos, region["min"], region["max"])):
            continue
        row = targets.get(tuple(pos), args)
        if "state" in row:
            if _canonical_state(row["state"]) != _canonical_state(before):
                changes.append({"pos":pos, "before":before, "after":row["state"]})
            continue
        block = row.get("block")
        if not block or block == before["name"] or args.get("source", before["name"]) != before["name"]:
            continue
        choices = list(pool.get(block, templates.get(block, {})).values())
        if len(choices) != 1:
            raise Denied(f"{block} 缺少已验证的状态或存在多个变体，不能自动推断。")
        changes.append({"pos": pos, "before": before, "after": choices[0]})
    return sample, changes


def _blocks(api, baseline, stage, region, args):
    sample, edits = _changes(api, baseline, region, args)
    if not edits:
        return [], []
    report = api.export_world_copy(baseline, stage, sample, edits)
    if not report["ok"]:
        errors = report["eligibility"].get("errors") or []
        reason = errors[0]["code"] if errors else report["code"]
        raise Denied(f"方块保护或导出校验未通过：{reason}")
    if not report["readback"]["independent_reopen_readback"]:
        raise Denied("修改未通过独立读回。")
    rows = [{"pos":c["pos"],"before":c["before"]["name"],"after":c["after"]["name"],
             "before_state":c["before"],"after_state":c["after"]} for c in edits]
    return rows, [bytes.fromhex(k) for k in report["readback"]["changed_keys"]]


def _batches(region):
    from itertools import product
    for origin in product(*(range(a,b,16) for a,b in zip(region["min"],region["max"]))):
        yield {"min":list(origin),"max":[min(a+16,b) for a,b in zip(origin,region["max"])]}


def _batch(tx, region, args, source):
    """Only the bounded neighbourhood enters the existing full-record verifier."""
    x,y,z = region["min"]
    end = region["max"]
    coords = ops.rectangle((x,z),(end[0]-x,end[2]-z),16)
    nearby = {(x+i,z+j) for x,z in coords for i in range(-2,3) for j in range(-2,3)}
    src = {pair:source[pair] for pair in nearby}
    with tempfile.TemporaryDirectory(dir=tx.root) as tmp:
        root = Path(tmp)
        world = root / "local"
        world.mkdir()
        shutil.copy2(tx.stage/"level.dat",world/"level.dat")
        with closing(open_leveldb(world/"db",create_if_missing=True)) as db:
            db.put_batch({make_chunk_key(*pair,None,s):v for pair,items in src.items() for s,v in items.items() if s != b"digp"})
        from types import SimpleNamespace
        info = SimpleNamespace(world_path=world, original_path=tx.session.info.original_path,
                               opened_at=0, safe_operation_mode=True, dimension=tx.context["dimension"])
        session = SimpleNamespace(info=info)
        api = PluginHostAPI(root/"api",session_provider=lambda:session)
        baseline = api.create_baseline("mcp")["baseline_id"]
        tx.check()
        rows,keys = _blocks(api, baseline, root/"export",region,args)
        if not rows:
            return []
        with closing(open_leveldb(root/"export"/"db")) as db:
            for key in keys:
                p = parse_chunk_key(key)
                if not p or p.dimension_id is not None or (p.cx,p.cz) not in coords or (
                        p.subchunk_y is None and p.suffix not in (b"+",b"-")):
                    raise Denied("校验输出含目标区域外的记录。")
                source[p.cx,p.cz][p.suffix] = db.get(key)
        return rows


@dataclass
class Transaction:
    session: object
    context: dict
    operation: str
    args: dict
    region: dict
    step: int
    remaining: int
    level_only: bool = False

    def working(self):
        info = self.session.info
        world = info.world_path.resolve()
        from core.constants import SESSION_WORLD
        mcp_journal.require_clean(world)
        if (not info.safe_operation_mode or world != SESSION_WORLD.absolute()
                or info.original_path.resolve().is_relative_to(world)
                or world.is_relative_to(info.original_path.resolve())
                or self.context["dimension"] != "minecraft:overworld"
                or PluginHostAPI._session_id(info) != self.context["session_id"]
                or info.dimension != self.context["dimension"]
                or revision(world) != self.context["revision"]):
            raise Denied("安全副本或维度已变化，已取消。")
        return world

    def check(self):
        if getattr(self, "stop", None) and self.stop.is_set():
            raise Denied("任务已取消。")

    def copy_file(self, src, dst):
        digest = hashlib.sha256()
        with open(src,"rb") as source, open(dst,"xb") as target:
            while data := source.read(1024*1024):
                self.check()
                digest.update(data)
                target.write(data)
            self.copied.append({"path":Path(dst).relative_to(self.stage).as_posix(),
                                "bytes":target.tell(), "sha256":digest.hexdigest()})
        shutil.copystat(src,dst)
        return dst

    def prepare(self, undo=None):
        from core.constants import SESSION_WORLD
        self.root = Path(tempfile.mkdtemp(prefix=".mcp-", dir=SESSION_WORLD.parent))
        self.stage = self.root / "verified"
        self.copied = []
        self.progress = 3
        self.art = []
        self.level_only = undo.level_only if undo else self.operation=="set_level_settings"
        try:
            world = self.working()
            with self.session.lock, exclusive_world(world), _exclusive_existing_lock(world/"db"/"LOCK"):
                self.working()
                _reject_symlinks(world)
                size = (world/"level.dat").stat().st_size if self.level_only else _directory_size(world)
                if shutil.disk_usage(self.root).free < size*2 + 32*1024**2:
                    raise Denied("磁盘空间不足，无法安全暂存本次操作。")
                self.check()
                if self.level_only:
                    self.before = _file_manifest(world)
                    if undo and (self.before != undo.after or self.context != undo.committed):
                        raise Denied("存档已在历史记录之外被修改。")
                    self.stage.mkdir()
                    shutil.copy2(world/"level.dat",self.root/"previous-level.dat")
                    if undo:
                        _reject_symlinks(undo.root)
                    source = undo.root/"previous-level.dat" if undo else self.root/"previous-level.dat"
                    shutil.copy2(source,self.stage/"level.dat")
                    if self._level_manifest() != (undo.before if undo else self.before):
                        raise Denied("level.dat 副本校验失败。")
                elif undo:
                    self.before = _file_manifest(world)
                    if self.before != undo.after or self.context != undo.committed:
                        raise Denied("存档已在历史记录之外被修改。")
                    shutil.copytree(world, self.stage, ignore=lambda p, _: {"db"} if Path(p)==world else set(),
                                    copy_function=self.copy_file)
                else:
                    shutil.copytree(world,self.stage,ignore=_copy_ignore,copy_function=self.copy_file)
                    # Hash source bytes during the locked copy. Independently read
                    # back the stage now and recheck the live world at commit.
                    self.before = sorted(self.copied, key=lambda row: Path(row["path"]))
                    if _file_manifest(self.stage) != self.before:
                        raise Denied("临时副本复制校验失败。")
            self.progress = 15
            if undo:
                if self.level_only:
                    self.after = self._level_manifest()
                else:
                    _reject_symlinks(undo.root / "previous")
                    shutil.copytree(undo.root/"previous", self.stage/"db", copy_function=self.copy_file)
                    self.after = _file_manifest(self.stage)
                if self.after != undo.before:
                    raise Denied("历史备份校验失败。")
                self.rows = []
                for entry in reversed(undo.rows):
                    row = dict(entry,before=entry["after"],after=entry["before"])
                    if "before_state" in entry:
                        row.update(before_state=entry["after_state"],after_state=entry["before_state"])
                    self.rows.append(row)
                self.chunks, self.cost = undo.chunks, undo.cost
                self.draft_actions = getattr(undo,"draft_actions",set())
                self.art = [(key,b,a) for key,a,b in reversed(undo.art)]
                self.old_records, self.old_images = undo.records, undo.images
                self.records, self.images = undo.old_records, undo.old_images
            else:
                self.execute()
                self.check()
                self.after = self._level_manifest() if self.level_only else _file_manifest(self.stage)
            self.copied.clear()
            self.check()
            self.progress = 90
            return self
        except Exception:
            self.cleanup()
            raise

    def _level_manifest(self):
        files = _file_manifest(self.stage)
        if len(files)!=1 or files[0]["path"]!="level.dat":
            raise Denied("level.dat 暂存目录内容不符。")
        return [files[0] if row["path"]=="level.dat" else row for row in self.before]

    def execute(self):
        self.rows = []
        self.chunks = set().union(*(item[3] for item in self.commands))
        if self.cost > self.remaining:
            raise Denied("本次授权剩余额度不足。")
        if self.operation in WORLD_WRITES:
            from core.mcp_records import edit_level, edit_record
            self.old_records, self.old_images, self.records, self.images = {}, {}, {}, {}
            self.rows = edit_level(self.stage,self.args["fields"]) if self.level_only else edit_record(self)
            return
        if self.operation == "copy_chunks":
            ops.chunks(self, self.operation, self.args, self.chunks, None,
                       ops.get_chunks(self.stage, self.chunks, self.check))
            return
        # One bounded working set per transaction. Even overlapping edits see
        # earlier results without rotating a LevelDB log file after each batch.
        source = ops.get_chunks(self.stage, self.chunks, self.check, radius=2) if self.chunks else {}
        updates = self.transform(source)
        if self.chunks:
            ops.write_checked(self.stage,updates)

    def transform(self, source):
        self.old_records, self.old_images = self._render(source)
        jobs = []
        for name, data, region, coords, package in self.commands:
            regions = _batches(region) if name in ("edit_area","replace_area") else [region]
            jobs.extend((name,data,sub,coords,package) for sub in regions)
        if len(jobs)>128:
            raise Denied("单次事务最多 128 个分批。")
        for i,(name,data,region,coords,package) in enumerate(jobs):
            self.check()
            self.progress = 20 + 60*i//len(jobs)
            if name in ART:
                rows = ops.map_edit(self,data)
            elif name in CHUNKS:
                rows = ops.chunks(self,name,data,coords,package,source)
            elif name in ("paint_biome","set_biome"):
                if name == "set_biome":
                    data = dict(data,origin=[v*16 for v in data["chunk"]],size=[16,16])
                rows = ops.paint(self,data,coords,source)
            else:
                rows = _batch(self,region,data,source)
            self.rows.extend(rows)
        if not self.rows:
            raise Denied("没有匹配的修改。")
        self.check()
        self.progress = 82
        updates = {}
        for pair, items in self.old_records.items():
            before = dict(items)
            after = source[pair]
            for suffix in before.keys() | after.keys():
                if suffix != b"digp" and before.get(suffix) != after.get(suffix):
                    updates[make_chunk_key(*pair,None,suffix)] = after.get(suffix)
        self.records, self.images = self._render(source)
        return updates

    def _render(self, source):
        if not self.chunks:
            return {}, {}
        from core.raw_bedrock_renderer import RawBedrockRenderer
        from types import SimpleNamespace
        records = {pair:source[pair] for pair in self.chunks}
        data = {make_chunk_key(*pair,None,s):v for pair,items in records.items()
                for s,v in items.items() if s != b"digp"}
        renderer = RawBedrockRenderer(SimpleNamespace(iterate=data.items,get=data.__getitem__),
                                     "minecraft:overworld",cache_write_enabled=False)
        images = {pair:renderer.render_chunk(*pair,self.step,use_position_cache=False) for pair in records}
        return {pair:[(s,v) for s,v in items.items() if s != b"digp"] for pair,items in records.items()}, images

    def install(self, cancelled):
        world = self.working()
        live = world / "db"
        backup = self.root / "previous"
        with self.session.lock, exclusive_world(world):
            self.working()
            _reject_symlinks(world)
            _reject_symlinks(self.stage)
            staged = self._level_manifest() if self.level_only else _file_manifest(self.stage)
            if staged != self.after or _file_manifest(world) != self.before:
                raise Denied("预览后存档已变化，请重新提交。")
            if self.level_only:
                old = next(row for row in self.before if row["path"]=="level.dat")
                if hashlib.sha256((self.root/"previous-level.dat").read_bytes()).hexdigest()!=old["sha256"]:
                    raise Denied("level.dat 回滚文件已变化。")
            if probe_existing_db_lock(live)[0] or cancelled.is_set():
                raise Denied("数据库占用或授权已失效。")
            entry = mcp_journal.begin(self, world)
            try:
                if cancelled.is_set():
                    raise Denied("任务已取消。")
                if self.level_only:
                    (self.stage/"level.dat").replace(world/"level.dat")
                    try:
                        if _file_manifest(world) != self.after:
                            raise Denied("level.dat 安装后校验失败。")
                    except Exception:
                        (self.root/"previous-level.dat").replace(world/"level.dat")
                        raise
                else:
                    self._swap_database(world, live, backup)
            except Exception:
                if live.is_dir() and not backup.exists() and (not self.level_only or _file_manifest(world)==self.before):
                    mcp_journal.pending(world).unlink()
                    self.keep_backup = False
                raise
            changed(world)
            self.committed = dict(self.context, revision=revision(world))
            try:
                mcp_journal.complete(world, entry)
            except OSError as exc:
                raise Denied("临时库已切换但回执未完成，请重启恢复，勿重复提交。") from exc
            self.keep_backup = False

    def _swap_database(self, world, live, backup):
        live.rename(backup)
        try:
            (self.stage / "db").rename(live)
            if _file_manifest(world) != self.after:
                raise Denied("安装后校验失败。")
        except Exception:
            try:
                if live.exists():
                    live.rename(self.root / "failed")
                backup.rename(live)
            except Exception:
                raise Denied("回滚失败，已保留 .mcp- 临时备份，请停止编辑并重启恢复。")
            raise

    def cleanup(self):
        if hasattr(self, "root") and not getattr(self, "keep_backup", False):
            shutil.rmtree(self.root, ignore_errors=True)
