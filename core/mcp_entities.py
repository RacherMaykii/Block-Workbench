"""Selected modern Bedrock actor records. Never rewrite the chunk index."""
import hashlib
import math
import re

from core.bedrock_db import chunk_prefix
from core.bedrock_nbt import ByteTag, DoubleTag, FloatTag, ListTag, LongTag, StringTag
from core.mcp_contract import Denied, page
from core.mcp_records import _checked, _encode, _optional


def _actors(db, dim, chunk):
    prefix = chunk_prefix(*chunk, dim)
    index = _optional(db, b"digp" + prefix) or b""
    if len(index) % 8 or len(index) > 8 * 4096:
        raise Denied("实体索引不完整或超出单区块限制。")
    ids = [index[i:i+8] for i in range(0,len(index),8)]
    if len(set(ids)) != len(ids):
        raise Denied("实体索引重复。")
    return prefix, ids


def _actor(db, sid, prefix, actor_id, chunk):
    key = b"actorprefix" + actor_id
    raw = _optional(db,key)
    if not raw or len(raw)>2*1024**2:
        raise Denied("实体记录缺失或过大。")
    tag = _checked(raw)
    root = tag.compound
    kind = root.get_string("identifier").py_str
    pos = root.get("Pos")
    if (not re.fullmatch(r"minecraft:[a-z0-9_]+",kind) or kind=="minecraft:player"
            or not isinstance(root.get("UniqueID"), LongTag)
            or not isinstance(pos,ListTag) or len(pos)!=3
            or not all(isinstance(v,(FloatTag,DoubleTag)) and math.isfinite(v.py_float) for v in pos)):
        raise Denied("不支持的实体记录。")
    xyz = [v.py_float for v in pos]
    if [math.floor(xyz[i]/16) for i in (0,2)] != chunk:
        raise Denied("实体已移动或索引不匹配。")
    name = root.get("CustomName", StringTag(""))
    flag = root.get("CustomNameVisible")
    if not isinstance(name,StringTag) or (flag is not None and not isinstance(flag,ByteTag)):
        raise Denied("未知名称格式。")
    handle = hashlib.sha256(sid.encode()+prefix+key+raw).hexdigest()[:32]
    row = dict(entity_id=handle,chunk=chunk,identifier=kind,pos=xyz,name=name.py_str[:128],
               visible=bool(flag.py_int) if flag is not None else None)
    return key,tag,row


def _scan(db,dim,sid,args):
    chunk = args["chunk"]
    prefix, ids = _actors(db,dim,chunk)
    rows, skipped = [], 0
    for actor_id in ids:
        try:
            key,tag,row = _actor(db,sid,prefix,actor_id,chunk)
        except (Denied,ValueError,RecursionError):
            skipped += 1
            continue
        if row["entity_id"]==args.get("entity_id"):
            return key,tag,row
        rows.append(row)
    if "entity_id" in args:
        raise Denied("实体不存在、不支持或已变化，请重新查询。")
    return None,None,dict(page(rows,args),skipped=skipped)


def read_actors(db,dim,sid,args):
    return _scan(db,dim,sid,args)[2]


def edit_actor(db,sid,action,args,allowed):
    if tuple(args["chunk"]) not in allowed:
        raise Denied("实体超出授权范围。")
    key,tag,row = _scan(db,None,sid,args)
    root = tag.compound
    label = f"{row['identifier']} · {row['pos']} · {row['entity_id'][:8]}"
    if action=="set_entity_name":
        before,after = row["name"],args["name"]
        if len(root.get_string("CustomName").py_str)>128 or not after.isprintable():
            raise Denied("名称过长或含不可显示字符。")
        root["CustomName"] = StringTag(after)
        label += " · 自定义名称"
    else:
        if row["visible"] is None or not row["name"]:
            raise Denied("实体缺少名称或名称显示字段。")
        before,after = row["visible"],args["visible"]
        root["CustomNameVisible"] = ByteTag(int(after))
        label += " · 显示名称"
    if before==after:
        raise Denied("没有实际修改。")
    return key,_encode(tag),label,before,after
