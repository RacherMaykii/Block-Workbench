"""Desktop-only notifications for material lookups, including api.blocks.material."""
from threading import Lock

from core.plugin_api import PluginHostAPI


class DesktopPluginAPI(PluginHostAPI):
    def __init__(self, *args, on_missing_material=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._on_missing_material = on_missing_material
        self._notify_lock = Lock()

    def get_block_material(self, state):
        result = super().get_block_material(state)
        if self._on_missing_material and result["missing"]:
            # A preview may query thousands of states from a worker thread.
            with self._notify_lock:
                notify, self._on_missing_material = self._on_missing_material, None
            if notify is not None:
                notify()
        return result
