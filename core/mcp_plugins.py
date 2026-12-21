"""Typed, detached plugin outputs. No client-provided paths or entry points."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import re

from core.mcp_schema import DATA_SCOPES, FEATURES, VERSION, detached, schema
from core.mcp_requests import PluginRequests

VIEW_ID = {"type":"string", "minLength":1, "maxLength":96}
IMAGE_LIMIT = 1024**2


def clean_png(raw):
    from PIL import Image
    if not isinstance(raw, bytes) or not 0 < len(raw) <= IMAGE_LIMIT:
        raise ValueError("图片必须是 1 MiB 以内的 PNG 字节。")
    with Image.open(BytesIO(raw), formats=["PNG"]) as image:
        w,h = image.size
        if w > 1600 or h > 1200 or image.is_animated:
            raise ValueError("仅支持 1600×1200 以内的静态 PNG。")
        clean = image.convert("RGBA")
    clean.info.clear()
    out = BytesIO()
    clean.save(out, "PNG")
    data = out.getvalue()
    if len(data)>IMAGE_LIMIT:
        raise ValueError("重编码后的 PNG 超过 1 MiB。")
    return data,w,h


class PluginExtensions(PluginRequests):
    api_version = VERSION
    features = FEATURES

    def __init__(self, plugin_id, context, tasks=None):
        super().__init__()
        self.plugin_id = plugin_id
        self.prefix = "plugin." + plugin_id + "."
        self.context = context
        self.tasks = tasks
        self.entries = {}
        self.writers = {}
        self.extensions = {}
        self.images = {}
        self._seen = {}
        self.generations = {}

    def _define(self, name, description, kind, inputs, requires, **extra):
        scopes = frozenset(requires)
        if not scopes <= DATA_SCOPES:
            raise ValueError("MCP 读取权限不存在。")
        inputs = schema(inputs)
        if inputs["type"] != "object":
            raise ValueError("工具参数必须是对象。")
        key = self.register(name, description)
        self.entries[key][0]["inputSchema"] = inputs
        self.extensions[key] = dict(kind=kind, requires=scopes, **extra)
        return key

    def register_query(self, name, description, row_schema, *, filters=(), requires=()):
        from core.mcp_contract import PAGE
        row = schema(row_schema)
        if row["type"] != "object":
            raise ValueError("查询结果必须是对象列表。")
        props = dict(PAGE)
        for field in filters:
            spec = row["properties"].get(field)
            if not spec or field in props or spec["type"] in ("object","array"):
                raise ValueError("过滤条件需要引用不重复的标量字段。")
            props[field] = spec
        return self._define(name, description, "read", {"type":"object","properties":props}, requires, row=row)

    def register_image(self, name, description, *, requires=("map",)):
        fields = {"snapshot_id":VIEW_ID, "view_id":VIEW_ID}
        return self._define(name, description, "image", {"type":"object","properties":fields,
                            "required":list(fields)}, requires)

    def register_task(self, name, description, inputs, result, worker, *, requires=()):
        if not callable(worker) or self.tasks is None:
            raise ValueError("插件需要宿主管理的后台任务。")
        return self._define(name, description, "task", inputs, requires,
                            result=schema(result), worker=worker)

    def invalidate(self, name):
        key = self.prefix + name
        definition = self.entries[key][0]
        self._drop_pending(key)
        self._seen.pop(key,None)
        self.entries[key] = (definition,None,[])
        self.images.pop(key,None)
        self.generations.pop(key,None)

    def _publish(self, key, data, marker):
        self.entries[key] = self.entries[key][0],marker,data
        self.generations[key] = object()

    def publish_image(self, name, snapshot_id, view_id, png, metadata=None):
        key = self.prefix + name
        marker = self.context()
        if not marker or self.extensions[key]["kind"] != "image" or not all(
                isinstance(k,str) and re.fullmatch("[a-zA-Z0-9_.-]{1,96}",k) for k in (snapshot_id,view_id)):
            raise ValueError("图片未绑定有效存档、快照和视角。")
        if metadata is not None and not isinstance(metadata,dict):
            raise ValueError("元数据必须是对象。")
        try:
            data,w,h = clean_png(png)
        except (OSError, SyntaxError) as exc:
            raise ValueError("无效的 PNG 图片。") from exc
        meta = dict(snapshot_id=snapshot_id, view_id=view_id, width=w, height=h, preview_only=True,
                    sha256=sha256(data).hexdigest(), metadata=detached(metadata or {},8192))
        _,previous,sid = self.entries[key]
        views = self.images.get(key,{}) if (previous,sid)==(marker,snapshot_id) else {}
        if view_id in views:
            raise ValueError("已发布的视角不可覆盖，请更换快照编号。")
        size = sum(len(raw) for k,group in self.images.items() if k!=key for raw,_ in group.values())
        if len(views)>=32 or size+len(data)+sum(len(raw) for raw,_ in views.values()) > 8*IMAGE_LIMIT:
            raise ValueError("插件图片缓存已满。")
        if not views:
            self._seen.pop(key,None)
        self.images[key] = {**views, view_id:(data,meta)}
        self._publish(key,snapshot_id,marker)
        return detached(meta)

    def image_read(self, snapshot_id, view_id, *, name=None):
        """A granted client fetched the current PNG. This is not proof of visual review."""
        marker = self.context()
        return bool(marker and any((name is None or key == self.prefix+name)
                    and self.entries[key][1:] == (marker,snapshot_id) and view_id in seen
                    for key,seen in self._seen.items()))

    def publish_task(self, name, payload):
        key = self.prefix + name
        marker = self.context()
        if not marker or self.extensions[key]["kind"] != "task":
            raise ValueError("需要安全副本和有效任务。")
        self._publish(key, detached(payload), marker)

    def read(self, key, args):
        from core.mcp_contract import Denied, page, PAGE
        _,marker,rows = self.entries[key]
        if not marker or marker != self.context():
            raise Denied("快照已失效。")
        if key in self.images:
            view = self.images[key].get(args["view_id"])
            if not view or rows != args["snapshot_id"]:
                raise Denied("快照或视角已失效。")
            data,meta = view
            return dict(detached(meta),png_base64=b64encode(data).decode("ascii"))
        filters = {k:v for k,v in args.items() if k not in PAGE}
        if filters:
            rows = [row for row in rows if all(row.get(k)==v for k,v in filters.items())]
        return page(rows,args)
