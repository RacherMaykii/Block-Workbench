"""Cheap live scene checks. File and record integrity is verified again at commit."""
from collections import OrderedDict

from core.constants import normalize_dimension
from core.world_changes import revision


class BaselineStatus:
    def __init__(self):
        self._bindings = OrderedDict()

    def remember(self, api, baseline_id, info):
        self._bindings[baseline_id] = (
            api._session_id(info), normalize_dimension(getattr(info, "dimension", None)), revision(info.world_path),
        )
        if len(self._bindings) > 128:
            self._bindings.popitem(last=False)

    def check(self, api, baseline_id):
        session = api._session_provider()
        info = getattr(session, "info", None)
        binding = self._bindings.get(baseline_id)
        if info is None or not binding or api._session_id(info) != binding[0]:
            return self._expired("SESSION_CHANGED", "存档会话已切换，请重新加载场地。")
        if normalize_dimension(getattr(info, "dimension", None)) != binding[1]:
            return self._expired("DIMENSION_CHANGED", "维度已切换，请重新加载场地。")
        if revision(info.world_path) != binding[2]:
            return self._expired("WORKING_COPY_CHANGED", "加载后工作副本已有新编辑，请重新加载场地并重新提交需求。")
        return {"current": True, "code": "CURRENT", "message": ""}

    @staticmethod
    def _expired(code, message):
        return {"current": False, "code": code, "message": message}
