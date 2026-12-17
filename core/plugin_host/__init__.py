"""Small trusted-plugin loader. World access is provided separately by plugin_api."""
from .registry import PluginError, PluginManager, plugin_data_root

__all__ = ["PluginError", "PluginManager", "plugin_data_root"]
