"""Allowlisted Bedrock records. All database handles belong to isolated copies."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import struct
from uuid import uuid4

from core import player_data as players, scoreboard_tools as scores
from core.bedrock_db import make_chunk_key
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ListTag, LongTag, NamedTag, ShortTag, StringTag, load
from core.level_dat import _read_level_dat_plain
from core.leveldb_backend import open_leveldb
from core.mcp_contract import Denied, LEVEL_FIELDS, page
from core.mcp_operations import write_checked, rectangle


def _encode(tag):
    buf = BytesIO()
    tag.save_to(buf, compressed=False, little_endian=True)
    return buf.getvalue()


def _checked(raw):
    try:
        tag = load(raw, compressed=False, little_endian=True)
    except (ValueError,struct.error) as exc:
        raise Denied("无法完整解析该 NBT 记录，已拒绝操作。") from exc
    if _encode(tag) != raw:
        raise Denied("记录不能无损往返，已停止写入。")
    return tag


def _handle(session_id, key):
    return sha256(session_id.encode() + key).hexdigest()[:32]


def _records(db, prefix):
    scan = getattr(db, "iterate_prefix", None)
    if scan:
        yield from scan(prefix)
    else:
        for key, value in db.iterate():
            if key.startswith(prefix):
                yield key, value


def _optional(db, key):
    try:
        return db.get(key)
    except KeyError:
        return None


def _players(db):
    local = players.LOCAL_PLAYER_KEY
    raw = _optional(db, local)
    if raw is not None:
        yield local, raw
    yield from _records(db, b"player_")


def _player(db, session_id, player_id):
    for key, raw in _players(db):
        if _handle(session_id, key) == player_id:
            return key, raw
    raise Denied("玩家不存在或会话已变化。")


def _list(root, name):
    items = root.get(name)
    if not isinstance(items, ListTag) or items.element_type not in (0,10) or not all(
            isinstance(item, CompoundTag) for item in items):
        raise Denied("记录列表格式异常。")
    return items


def _inventory(db, session_id, args):
    key, raw = _player(db, session_id, args["player_id"])
    try:
        root = _checked(raw).compound
    except Denied:
        return {"local":key == players.LOCAL_PLAYER_KEY,"status":"unsupported","items":[]}
    rows = []
    for item in players._inventory_from_root(root):
        slot = item.raw.get("Slot")
        rows.append(dict(source=item.source, slot=slot.py_int if isinstance(slot,ByteTag) else None,
                         name=item.name, count=item.count, damage=item.damage))
    return {"local":key == players.LOCAL_PLAYER_KEY, "status":"ok","items":rows}


def _edit_inventory(db, session_id, action, args):
    key, raw = _player(db, session_id, args["player_id"])
    tag = _checked(raw)
    items = _list(tag.compound, "Inventory")
    slots = {}
    for i, item in enumerate(items):
        slot = item.get("Slot")
        if (not isinstance(slot, ByteTag) or not 0 <= slot.py_int < 36 or slot.py_int in slots
                or not isinstance(item.get("Count"), ByteTag) or not isinstance(item.get("Name"), StringTag)
                or item["Count"].py_int < 0 or bool(item["Name"].py_str) != bool(item["Count"].py_int)):
            raise Denied("背包槽位重复、缺失或物品格式异常，拒绝修改。")
        slots[slot.py_int] = i
    slot = args["slot"]
    index = slots.get(slot)
    item = items[index] if index is not None else None
    owner = "本地玩家" if key == players.LOCAL_PLAYER_KEY else args["player_id"]
    label = f"{owner} · 主背包槽位 {slot}"
    if action == "give_map_to_player":
        if item is not None and item["Count"].py_int:
            raise Denied("目标槽位已有物品。")
        from core.map_art import _find_colors
        mid = int(args["map_id"])
        value = _optional(db, f"map_{mid}".encode())
        if value is None or str(mid) != args["map_id"] or not -(2**63) <= mid < 2**63:
            raise Denied("找不到指定地图画。")
        _find_colors(value)
        replacement = players._new_filled_map_item(mid)
        replacement["Slot"] = ByteTag(slot)
        if index is None:
            items.element_type = 10
            items.append(replacement)
        else:
            items[index] = replacement
        before, after = "空", f"地图画 {mid}"
    else:
        if (item is None or item["Name"].py_str != args["expected_item"]
                or item["Count"].py_int != args["expected_count"] or args["count"] >= args["expected_count"]):
            raise Denied("槽位内容已变化，或目标数量未减少。")
        before = f"{args['expected_item']} × {args['expected_count']}"
        item["Count"] = ByteTag(args["count"])
        after = f"{args['expected_item']} × {args['count']}"
        if not args["count"]:
            items[index] = CompoundTag(Slot=ByteTag(slot),Name=StringTag(""),Count=ByteTag(0),Damage=ShortTag(0))
            after = "空"
    return key, _encode(tag), label, before, after


def _scoreboard(db):
    raw = _optional(db, scores.DEFAULT_SCOREBOARD_KEY)
    return _checked(raw) if raw is not None else scores._empty_scoreboard()


def _objective(root, name):
    matches = [o for o in _list(root,"Objectives") if o.get_string("Name").py_str == name]
    if len(matches) != 1:
        raise Denied("规则不存在或名称重复。")
    return matches[0]


def _scores(db, name, args):
    root = _scoreboard(db).compound
    if name == "list_objectives":
        rows = [dict(objective=o.get_string("Name").py_str, display=o.get_string("DisplayName").py_str,
                     count=len(o.get("Scores", ()))) for o in _list(root,"Objectives")]
    elif name == "list_score_subjects":
        linked = scores.referenced_scoreboard_ids(root)
        rows = [dict(scoreboard_id=str(sid),kind=scores.subject_kind(entry),name=scores.subject_name(entry),
                     linked=sid in linked) for sid,entry in scores.subjects_by_scoreboard_id(root).items()]
    else:
        rows = [dict(scoreboard_id=str(e.scoreboard_id), score=e.score, kind=e.kind, name=e.name)
                for e in scores.objective_score_entries(root, _objective(root, args["objective"]))]
    return page(rows,args)


def _edit_score(db, action, args):
    tag = _scoreboard(db)
    root, name = tag.compound, args["objective"]
    objectives = _list(root,"Objectives")
    label = f"计分板 · {name}"
    if action == "add_objective":
        if name != name.strip() or not name or any(o.get_string("Name").py_str == name for o in objectives):
            raise Denied("规则名称为空或已存在。")
        objectives.element_type = 10
        scores.add_rule(root,"Objectives",name)
        before, after = "无", "dummy"
    else:
        obj = _objective(root, name)
        entries = _list(obj,"Scores")
        if action == "remove_objective":
            if entries or any(d.get_string("ObjectiveName").py_str == name for d in root.get("DisplayObjectives",())):
                raise Denied("仅可删除无分数且未展示的规则。")
            before, after = obj.get_string("DisplayName").py_str, "删除规则"
            objectives.remove(obj)
        else:
            sid = int(args["scoreboard_id"])
            subjects = [s for s in _list(root,"Entries") if getattr(s.get("ScoreboardId"),"py_int",None)==sid]
            matches = [i for i,s in enumerate(entries) if getattr(s.get("ScoreboardId"),"py_int",None)==sid]
            if len(subjects)!=1 or len(matches)>1 or not isinstance(subjects[0]["ScoreboardId"],LongTag):
                raise Denied("主体不存在、关联重复或编号类型异常。")
            label += f" · {scores.subject_name(subjects[0])} (ID {sid})"
            old = entries[matches[0]] if matches else None
            if old is not None and not isinstance(old.get("Score"),IntTag):
                raise Denied("未知分数格式。")
            before = old["Score"].py_int if old is not None else "未关联"
            if action=="remove_score":
                if not matches:
                    raise Denied("主体未关联该规则。")
                scores.remove_objective_score_indexes(obj,matches)
                after = "未关联"
            else:
                after = args["score"]
                if old is None:
                    entries.element_type = 10
                    entries.append(CompoundTag(ScoreboardId=LongTag(sid),Score=IntTag(after)))
                else:
                    old["Score"] = IntTag(after)
    return scores.DEFAULT_SCOREBOARD_KEY, _encode(tag), label, before, after


def _areas(db, session_id):
    for key, raw in _records(db,b"tickingarea_"):
        root = _checked(raw).compound
        yield key, dict(area_id=_handle(session_id,key), name=root["Name"].py_str,
                        dimension=root["Dimension"].py_int,circle=bool(root["IsCircle"].py_int),
                        min=[root["MinX"].py_int,root["MinZ"].py_int],
                        max=[root["MaxX"].py_int,root["MaxZ"].py_int])


def _edit_area(db, session_id, action, args, allowed):
    areas = dict(_areas(db,session_id))
    add = action=="add_ticking_area"
    if add:
        if not args["name"].strip() or any(a["name"]==args["name"] for a in areas.values()):
            raise Denied("区域名称为空或已存在。")
        key, area = f"tickingarea_{uuid4()}".encode(), args
    else:
        found = [(k,a) for k,a in areas.items() if a["area_id"]==args["area_id"]]
        if len(found)!=1 or found[0][1]["dimension"]!=0 or found[0][1]["circle"]:
            raise Denied("仅可删除主世界中的矩形区域。")
        key,area = found[0]
    x,z = area["min"]
    u,v = area["max"]
    count = (u//16-x//16+1)*(v//16-z//16+1)
    if (u<x or v<z or count>100 or not rectangle((x,z),(u-x+1,v-z+1),16) <= allowed):
        raise Denied("矩形必须在选区内且不超过 100 个区块。")
    value = None
    if add:
        value = _encode(NamedTag(CompoundTag(Dimension=IntTag(0),IsCircle=ByteTag(0),
                         Name=StringTag(area["name"]),MinX=IntTag(x),MinZ=IntTag(z),MaxX=IntTag(u),MaxZ=IntTag(v))))
    label = f"常加载区域 · {area['name']}"
    bounds = f"({x}, {z}) 至 ({u}, {v})"
    return key, value, label, "无" if add else bounds, bounds if add else "无"


def edit_record(tx):
    with closing(open_leveldb(tx.stage/"db")) as db:
        updates,rows = record_delta(tx,db)
    write_checked(tx.stage,updates)
    return rows


def record_delta(tx,db):
    action, sid = tx.operation, tx.context["session_id"]
    if action.startswith("set_entity_"):
        from core.mcp_entities import edit_actor
        edit = edit_actor(db,sid,action,tx.args,tx.allowed)
    elif action in {"give_map_to_player","set_inventory_count"}:
        edit = _edit_inventory(db,sid,action,tx.args)
    elif action in {"add_ticking_area","remove_ticking_area"}:
        edit = _edit_area(db,sid,action,tx.args,tx.allowed)
    else:
        edit = _edit_score(db,action,tx.args)
    key,value,label,before,after = edit
    if action=="set_score" and before==after:
        raise Denied("没有实际修改。")
    if value is not None:
        _checked(value)
    return {key:value}, [dict(field=label,before=before,after=after)]


def level_settings(world):
    info = _read_level_dat_plain(world)
    return {"fields":{field:info.root[field].py_int for field in LEVEL_FIELDS
                      if isinstance(info.root.get(field),(ByteTag,IntTag))}}


def edit_level(stage, fields):
    info = _read_level_dat_plain(stage)
    def encoded():
        payload = _encode(info.tag)
        return struct.pack("<ii",info.header_version,len(payload)) + payload

    if encoded() != info.raw_bytes:
        raise Denied("level.dat 无法无损往返。")
    rows = []
    for key,value in fields.items():
        old = info.root.get(key)
        if key not in LEVEL_FIELDS or not isinstance(old,(ByteTag,IntTag)):
            raise Denied("字段缺失或类型不支持。")
        if old.py_int != value:
            rows.append(dict(field="level.dat · "+key,before=old.py_int,after=value))
            info.root[key] = type(old)(value)
    if not rows:
        raise Denied("设置未变化。")
    raw = encoded()
    info.path.write_bytes(raw)
    if _read_level_dat_plain(stage).raw_bytes != raw or not fields.items() <= level_settings(stage)["fields"].items():
        raise Denied("level.dat 读回校验失败。")
    return rows


def _slice(raw, dimension, y):
    """Decode the actual requested Y, not the editor's sampled 4x4 cells."""
    from core.biome_editor import _floor_cy_for_dimension
    offset = 512
    layer = y//16 - _floor_cy_for_dimension(dimension)
    if layer < 0 or y >= (320 if dimension=="minecraft:overworld" else 256):
        return None
    palette = None
    for _ in range(layer+1):
        if offset >= len(raw):
            return None
        header = raw[offset]
        offset += 1
        if header == 255:
            if palette is None:
                return None
            continue
        bits = header >> 1
        if bits not in (0,1,2,3,4,5,6,8,16):
            return None
        count = 1
        if bits:
            stride = 32//bits
            words = struct.unpack_from(f"<{4095//stride+1}I",raw,offset)
            offset += len(words)*4
            count, = struct.unpack_from("<I",raw,offset)
            offset += 4
        if not 1<=count<=4096:
            return None
        palette = struct.unpack_from(f"<{count}i",raw,offset)
        offset += 4*count
    if not bits:
        return [palette[0]]*256
    cells = []
    for z in range(16):
        for x in range(16):
            i = (x*16+z)*16 + y%16
            idx = (words[i//stride] >> (bits*(i%stride))) & ((1<<bits)-1)
            cells.append(palette[idx] if idx<len(palette) else None)
    return cells


def biome_query(db, dim, dimension, args):
    from core.biome_editor import _read_3d_biome_cells, _read_legacy_2d_biome_cells, biome_label
    x,z = args.get("pos",args.get("origin"))
    w,d = args.get("size",[1,1])
    chunks = {}
    for pair in rectangle((x,z),(w,d),16):
        records = [(s,_optional(db,make_chunk_key(*pair,dim,s)) or b"") for s in (b"+",b"-")]
        if "y" in args and not ((-64 <= args["y"] < 320) if dim is None else (0 <= args["y"] < 256)):
            chunks[pair] = ([None]*256,"unknown")
            continue
        if "y" in args and records[0][1]:
            try:
                cells = _slice(records[0][1],dimension,args["y"])
            except struct.error:
                cells = None
        else:
            cells = _read_3d_biome_cells(records,dimension)
        source = "data3d"
        if cells is None and ("y" not in args or not records[0][1]):
            cells = _read_legacy_2d_biome_cells(records)
            source = "legacy2d"
        chunks[pair] = (cells,source) if cells is not None else ([None]*256,"unknown")
    values = []
    for j in range(z,z+d):
        for i in range(x,x+w):
            cells,source = chunks[i//16,j//16]
            values.append(cells[(j%16)*16+i%16])
    if "pos" in args:
        return {"biome_id":values[0],"label":biome_label(values[0]) if values[0] is not None else None,
                "source":source,"y":args.get("y")}
    return {"origin":[x,z],"size":[w,d],"y":args.get("y"),"biome_ids":values,
            "sources":[{"chunk":list(k),"source":v[1]} for k,v in sorted(chunks.items())]}


def read(db, dim, ctx, name, args):
    sid = ctx["session_id"]
    if name in ("list_entities","get_entity"):
        from core.mcp_entities import read_actors
        return read_actors(db,dim,sid,args)
    if name=="list_players":
        return page([{"player_id":_handle(sid,k),"local":k==players.LOCAL_PLAYER_KEY}
                     for k,_ in _players(db)],args)
    if name=="get_inventory":
        return _inventory(db,sid,args)
    if name=="list_ticking_areas":
        return page([area for _,area in _areas(db,sid)],args)
    if name in ("get_biome","read_biome_region"):
        return biome_query(db,dim,ctx["dimension"],args)
    if name=="get_world_health":
        from core.world_tools import storage_health_counts
        return storage_health_counts(db)
    return _scores(db,name,args)
