"""Bounded, staged MCP operations. Paths are always selected by the host."""
import base64
from contextlib import closing
from math import prod
import struct
from uuid import uuid4

from core.bedrock_db import chunk_prefix, make_chunk_key, parse_chunk_key
from core.leveldb_backend import open_leveldb
from core.mcp_contract import ART, CHUNKS, WORLD_WRITES, Denied, page


def rectangle(origin, size, unit=1):
    x,z = origin
    w,d = size
    return {(cx, cz) for cx in range(x//unit, (x+w-1)//unit+1)
            for cz in range(z//unit, (z+d-1)//unit+1)}


def parts(name, args, allowed, scopes, library):
    from core.mcp_edits import bounds
    steps = args.get("steps", [{"operation": name, "args": args}])
    commands = []
    total = 0
    for step in steps:
        action, data = step["operation"], step["args"]
        package = None
        if action in WORLD_WRITES:
            if action != name or not WORLD_WRITES[action][0] <= scopes:
                raise Denied("该世界工具需要独立授权、单独提交并人工审核。")
            region, coords, cost = {}, set(), 4096
            if action.startswith("set_entity_"):
                coords = {tuple(data["chunk"])}
                region = {"chunk":data["chunk"]}
        elif action in ART:
            if not {"art_write","art_read"} <= scopes:
                raise Denied("需要单独授权地图画读取和写入。")
            region, coords, cost = {}, set(), 4096
        elif action in CHUNKS | {"copy_chunks"}:
            if "chunk_write" not in scopes:
                raise Denied("未授权区块操作。")
            if action == "paste_chunks":
                package = library.get(data["package_id"])
                if not package:
                    raise Denied("剪贴库中没有此区块包。")
            size = (package or data)["size"]
            coords = rectangle(data["chunk"], size)
            region = {"chunk": data["chunk"], "size": size}
            cost = len(coords)*4096
        elif action == "paint_biome":
            coords = rectangle(data["origin"], data["size"], 16)
            region = {"origin": data["origin"], "size": data["size"]}
            cost = prod(data["size"])*16
        else:
            region = bounds(action, data, allowed)
            if "chunk" in region:
                coords, cost = {tuple(region["chunk"])}, 4096
            else:
                x,y,z = region["min"]
                w,h,d = [b-a for a,b in zip(region["min"],region["max"])]
                coords, cost = rectangle((x,z),(w,d),16), w*h*d
        if not coords <= allowed:
            raise Denied("部分区块未获授权。")
        total += cost
        commands.append((action, data, region, coords, package))
    if total > 65536:
        raise Denied("单笔事务最多 65536 格等效工作量，区块按 4096 格计。")
    return commands, total


def _chunk_records(db, wanted, coords, check):
    prefix_scan = getattr(db, "iterate_prefix", None)
    if not prefix_scan:
        yield from db.iterate()
        return
    for pair in sorted(wanted):
        check()
        prefix = chunk_prefix(*pair, None)
        yield from prefix_scan(prefix)
        if pair in coords:
            key = b"digp" + prefix
            try:
                value = db.get(key)
            except KeyError:
                continue
            yield key, value


def get_chunks(world, coords, check, *, radius=0):
    with closing(open_leveldb(world/"db")) as db:
        return read_chunks(db,coords,check,radius=radius)


def read_chunks(db, coords, check, *, radius=0):
    wanted = {(x+i,z+j) for x,z in coords for i in range(-radius,radius+1) for j in range(-radius,radius+1)}
    records = {coord: {} for coord in wanted}
    size = 0
    for i,(key,val) in enumerate(_chunk_records(db, wanted, coords, check)):
        if not i % 2048:
            check()
        p = parse_chunk_key(key)
        if p and p.dimension_id is None and (p.cx,p.cz) in wanted:
            size += len(val)
            if size > 96*1024**2:
                raise Denied("局部区块数据过大，请缩小单批范围。")
            records[p.cx,p.cz][p.suffix] = val
        if key.startswith(b"digp") and len(key)==12 and val and struct.unpack("<ii",key[4:]) in coords:
            records[struct.unpack("<ii",key[4:])][b"digp"] = val
    return records


def check_write_pressure(db):
    # Our native build disables auto-compaction. At kL0_StopWritesTrigger,
    # rotating a full memtable can wait indefinitely for a background merge.
    inspect = getattr(db, "level_zero_files", None)
    if inspect and (inspect() or 0) >= 12:
        raise Denied("暂存数据库的 L0 文件已达到写入等待阈值，已停止本次操作。请勿重复提交。")


def write_checked(world, updates):
    if not updates:
        raise Denied("没有产生实际变化。")
    with closing(open_leveldb(world/"db")) as db:
        check_write_pressure(db)
        db.put_batch(updates)
    with closing(open_leveldb(world/"db")) as db:
        for key,expected in updates.items():
            try:
                actual = db.get(key)
            except KeyError:
                actual = None
            if actual != expected:
                raise Denied("写入后独立读回不一致。")


def chunks(tx, name, args, coords, package, records):
    x,z = args["chunk"]
    rows, copied = [], {}
    for pair in sorted(coords):
        old = records[pair]
        if any(old.get(k) for k in (b"1", b"2", b"digp", b"3", b":")):
            raise Denied("目标或来源包含实体、方块实体或待处理刻，请改用手动区块工具。")
        if any(len(k) == 1 and k[0] not in range(43, 66) and k != b"v" for k in old):
            raise Denied("区块含无法验证的附加记录，请改用手动区块工具。")
        offset = pair[0]-x, pair[1]-z
        if name == "copy_chunks":
            if not any(len(k)==2 and k.startswith(b"/") for k in old):
                raise Denied("不能复制未生成的区块。")
            copied[offset] = dict(old)
            continue
        new = package["records"][offset] if package else {}
        if new == old:
            continue
        records[pair] = dict(new)
        rows.append({"chunk":list(pair),"before":len(old),"after":len(new),"kind":name})
    if copied:
        tx.package = {"package_id":uuid4().hex,"title":args["title"],"size":args["size"],"chunk":[x,z],"records":copied}
        return []
    return rows


def store_package(item):
    """Called after local GUI approval. Never interpret a remote title as a file path."""
    from core.chunk_package import _export_package_plain, safe_name
    from core.constants import CHUNK_LIBRARY
    from core.raw_bedrock_renderer import RawBedrockRenderer
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage, QPainter
    from types import SimpleNamespace

    x,z = item["chunk"]
    w,d = item["size"]
    chunks = {(x+i,z+j):items for (i,j),items in item["records"].items()}
    data = {make_chunk_key(*pair,None,s):v for pair,items in chunks.items() for s,v in items.items()}
    renderer = RawBedrockRenderer(SimpleNamespace(iterate=data.items,get=data.__getitem__),
                                  "minecraft:overworld",cache_write_enabled=False)
    thumb = QImage(w*16,d*16,QImage.Format.Format_ARGB32)
    thumb.fill(0)
    painter = QPainter(thumb)
    try:
        for cx,cz in chunks:
            tile = renderer.render_chunk(cx,cz,1,use_position_cache=False)
            if tile is not None:
                painter.drawImage(QRect((cx-x)*16,(cz-z)*16,16,16),tile)
    finally:
        painter.end()
    title = "MCP-" + safe_name(item["title"]).rstrip(". ") + "-" + uuid4().hex[:8]
    return _export_package_plain(CHUNK_LIBRARY, "minecraft:overworld", set(chunks), title, 1,
                                 thumbnail_image=thumb, record_loader=lambda a,b:list(chunks[a,b].items()))


def image_png(image):
    from PySide6.QtCore import QBuffer, QIODevice
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buf,"PNG"):
        raise Denied("预览图生成失败。")
    return bytes(buf.data().toBase64()).decode("ascii")


def read_maps(db, name, args):
    from core.map_art import _find_colors, _image_from_colors
    if name == "get_map_art_batch":
        items, images, cache = [], [], {}
        for mid in args["map_ids"]:
            if mid not in cache:
                try:
                    image = read_maps(db, "get_map_art", {"map_id":mid})
                except KeyError:
                    cache[mid] = {"map_id":mid, "status":"missing"}
                except ValueError:
                    cache[mid] = {"map_id":mid, "status":"invalid"}
                else:
                    cache[mid] = {"map_id":mid, "status":"ok", "image_index":len(images)}
                    images.append(image["png_base64"])
            items.append(cache[mid])
        return {"items":items, "image_count":len(images), "images_base64":images}
    if name == "list_map_art":
        ids = []
        scan = getattr(db, "iterate_prefix", None)
        for key,_ in (scan(b"map_") if scan else db.iterate()):
            if key.startswith(b"map_") and key[4:].removeprefix(b"-").isdigit() and len(key[4:].removeprefix(b"-"))<=19:
                ids.append(key[4:].decode("ascii"))
        return page(ids, args)
    raw = db.get(("map_"+args["map_id"]).encode("ascii"))
    off,n = _find_colors(raw)
    return {"map_id":args["map_id"],"png_base64":image_png(_image_from_colors(raw[off:off+n]))}


def map_edit(tx, args):
    from core.map_art import _create_map_art_plain, _find_colors, _image_from_colors
    try:
        colors = base64.b64decode(args["rgba_base64"], validate=True)
    except ValueError:
        raise Denied("地图画编码无效。") from None
    if len(colors) != 65536:
        raise Denied("只接受 128×128 RGBA 原始像素。")
    old = None
    if "map_id" in args:
        key = ("map_"+args["map_id"]).encode("ascii")
        with closing(open_leveldb(tx.stage/"db")) as db:
            raw = db.get(key)
        off,n = _find_colors(raw)
        if raw[off:off+n] == colors:
            raise Denied("地图画内容没有变化。")
        if n != len(colors):
            raise Denied("只允许替换 RGBA 地图画。")
        old = _image_from_colors(raw[off:off+n])
        write_checked(tx.stage,{key:raw[:off]+colors+raw[off+n:]})
    else:
        with closing(open_leveldb(tx.stage/"db")) as db:
            check_write_pressure(db)
        _,key = _create_map_art_plain(tx.stage,colors)
    with closing(open_leveldb(tx.stage/"db")) as db:
        raw = db.get(key)
        off,n = _find_colors(raw)
        if raw[off:off+n] != colors:
            raise Denied("地图画读回失败。")
    mid = key[4:].decode("ascii")
    tx.art.append((mid,old,_image_from_colors(colors)))
    return [{"map_id":mid,"before":"原图" if old else "无","after":"新图"}]


def _paint3d(data, xs, zs, target):
    # Keep every untouched index, not just the editor's 4x4 preview samples.
    from core.biome_editor import _decode_packed_array_sampled_4
    out = bytearray(data[:512])
    start = 512
    old = set()
    for section in range(25):
        if start == len(data) and section == 24:
            break
        if start >= len(data):
            raise Denied("生物群系记录不完整。")
        header = data[start]
        if header == 255:
            if not section:
                raise Denied("首层生物群系缺失。")
            start += 1
            out.append(header)
            continue
        end,bits,_ = _decode_packed_array_sampled_4(data,start)
        if bits not in (0,1,2,3,4,5,6,8,16):
            raise Denied("不支持的生物群系编码。")
        length = 1
        if bits:
            length, = struct.unpack_from("<I",data,end)
            end += 4
        if not 1 <= length <= 4096:
            raise Denied("生物群系调色板损坏。")
        palette = list(struct.unpack_from(f"<{length}i",data,end))
        values = [0]*4096
        if bits:
            stride = 32//bits
            words = struct.unpack_from(f"<{(4095//stride)+1}I",data,start+1)
            values = [(words[i//stride] >> (bits*(i%stride))) & ((1<<bits)-1) for i in range(4096)]
            if max(values)>=length:
                raise Denied("生物群系索引损坏。")
        start = end+4*length
        if target not in palette:
            if length == 4096:
                raise Denied("生物群系调色板已满。")
            palette.append(target)
        slot = palette.index(target)
        for x in xs:
            for z in zs:
                i = (x*16+z)*16
                old.update(palette[v] for v in values[i:i+16])
                values[i:i+16] = [slot]*16
        b = next(n for n in (0,1,2,3,4,5,6,8,16) if 1<<n >= len(palette))
        out.append((b<<1)|(header&1))
        if b:
            stride = 32//b
            words = [0]*(4095//stride+1)
            for i,v in enumerate(values):
                words[i//stride] |= v << (b*(i%stride))
            out.extend(struct.pack(f"<{len(words)}I",*words))
            out.extend(struct.pack("<I",len(palette)))
        out.extend(struct.pack(f"<{len(palette)}i",*palette))
    if start != len(data):
        raise Denied("无法核验附加生物群系记录。")
    return bytes(out),old


def paint(tx, args, coords, records):
    from core.biome_editor import BIOME_BY_ID
    target = args["biome_id"]
    if target not in BIOME_BY_ID:
        raise Denied("未知生物群系。")
    x,z = args["origin"]
    w,d = args["size"]
    rows = []
    for cx,cz in sorted(coords):
        tx.check()
        xs = range(max(0,x-cx*16),min(16,x+w-cx*16))
        zs = range(max(0,z-cz*16),min(16,z+d-cz*16))
        old = set()
        updates = {}
        for suffix in (b"-",b"+"):
            raw = records[cx,cz].get(suffix)
            if raw is None:
                continue
            if suffix == b"-" and len(raw)>=768:
                data = bytearray(raw)
                for i in xs:
                    for j in zs:
                        n = 512+j*16+i
                        old.add(data[n])
                        data[n] = target
                updates[suffix] = bytes(data)
            elif suffix == b"+" and all(v%4==0 for v in (x,z,w,d)):
                updates[suffix],previous = _paint3d(raw,xs,zs,target)
                old.update(previous)
            else:
                raise Denied("记录不完整或 3D 编辑未按 4×4 对齐。")
        if not old:
            raise Denied("缺少生物群系数据。")
        if old == {target}:
            continue
        records[cx,cz].update(updates)
        rows.append({"chunk":[cx,cz],"origin":[cx*16+xs.start,cz*16+zs.start],
                     "size":[len(xs),len(zs)],"before":sorted(old),"after":target,"kind":"paint_biome"})
    return rows
