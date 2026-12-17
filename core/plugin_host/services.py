"""Additive public services. Snapshot methods never return live Qt or NBT objects."""
from types import SimpleNamespace

from core.constants import APP_VERSION


def bind_services(api):
    api.host_version = APP_VERSION
    api.world = SimpleNamespace(info=api.get_session_info, baseline=api.create_baseline,
                                check_baseline=api.check_baseline_status, export_copy=api.export_world_copy,
                                validate_patch=api.validate_patch, write_patch=api.write_patch_to_original)
    api.chunks = SimpleNamespace(read=api.read_region, preview=api.read_region_preview,
                                 map_preview=api.get_map_preview)
    api.blocks = SimpleNamespace(context=api.get_sample_context, samples=api.read_block_samples,
                                 slice=api.read_block_slice, material=api.get_block_material)
    api.selection = SimpleNamespace(get=api.get_selection, request=api.request_region_selection)


class Events:
    names = {"world_opened", "world_closed", "world_saved", "selection_changed",
             "settings_changed", "show", "hide", "map_click", "map_move", "map_reset"}

    def __init__(self, log):
        self._handlers = {}
        self._log = log

    def on(self, name, callback):
        if name not in self.names or not callable(callback):
            raise ValueError("无效的事件名称或回调。")
        handlers = self._handlers.setdefault(name, [])
        if callback not in handlers:
            handlers.append(callback)

        def unsubscribe():
            if callback in handlers:
                handlers.remove(callback)
        return unsubscribe

    def emit(self, name, *args):
        for callback in tuple(self._handlers.get(name, ())):
            try:
                callback(*(dict(v) if isinstance(v, dict) else v for v in args))
            except Exception as exc:
                self._log(f"{name}: {exc}")
                if name == "map_move" and callback in self._handlers.get(name, ()):
                    self._handlers[name].remove(callback)

    def clear(self):
        self._handlers.clear()


class Snapshots:
    """Read already loaded editor data only; no implicit scans or writes."""
    def __init__(self, host):
        self.host = host

    def players(self):
        return [{"key": p.key_text, "is_local": p.is_local, "parsed": p.parsed,
                 "inventory": [{"source": i.source, "slot": i.slot, "name": i.name,
                                "count": i.count, "damage": i.damage} for i in p.inventory]}
                for p in getattr(self.host, "player_entries", ())]

    def maps(self):
        return [{"key": m.key_text, "width": m.image.width(), "height": m.image.height(),
                 "color_length": m.color_length} for m in getattr(self.host, "map_art_entries", ())]

    def scoreboard(self):
        from core.scoreboard_tools import subject_kind, subject_name
        data = getattr(self.host, "scoreboard_data", None)
        if data is None:
            return None
        subjects = [{"id": getattr(e.get("ScoreboardId"), "py_int", None),
                     "name": subject_name(e), "kind": subject_kind(e)}
                    for e in data.root.get("Entries", ()) if hasattr(e, "get")]
        objectives = []
        for obj in data.root.get("Objectives", ()):
            if not hasattr(obj, "get"):
                continue
            scores = [{"id": getattr(s.get("ScoreboardId"), "py_int", None),
                       "score": getattr(s.get("Score"), "py_int", None)}
                      for s in obj.get("Scores", ()) if hasattr(s, "get")]
            objectives.append({"name": getattr(obj.get("Name"), "py_str", ""), "scores": scores})
        return {"subjects": subjects, "objectives": objectives}

    def biome_at(self, x, z):
        from core.biome_editor import NO_BIOME
        if type(x) is not int or type(z) is not int:
            raise ValueError("方块坐标必须为整数。")
        result = getattr(self.host, "biome_result", None)
        if result is None:
            return None
        u = (x - result.bounds[0] * 16) // result.step
        v = (z - result.bounds[1] * 16) // result.step
        width = result.image.width()
        if 0 <= u < width and 0 <= v < result.image.height():
            value = result.current_pixels[v * width + u]
            return None if value == NO_BIOME else int(value)
        return None

    def bind(self, api):
        api.players = SimpleNamespace(snapshot=self.players)
        api.map_art = SimpleNamespace(snapshot=self.maps)
        api.scoreboard = SimpleNamespace(snapshot=self.scoreboard)
        api.biomes = SimpleNamespace(at=self.biome_at)
