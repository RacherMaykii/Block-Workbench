# Block Workbench 0.2.0

Windows x64 development preview. This update ships the host, not individual plugins.

## Plugin center

- Install, enable, disable and uninstall plugins independently. View descriptions, changelogs, settings and diagnostics in one place.
- Pin plugin workspaces to navigation and manage their shortcuts. Extensions can add actions to toolbars, sidebars and context menus.
- Select compatible installed versions. The host checks version requirements, dependencies and migrations before switching. Older code cannot open newer plugin data formats.

## Host API and SDK

- API v2 adds managed background tasks, progress, cancellation and error handling. Existing v1 entry points remain available.
- Plugins can subscribe to map and selection events and draw overlays without modifying the world.
- The SDK provides project scaffolding, validation and packaging. See [the host API](docs/PLUGIN_HOST_API.md).

## Editor

- Save As creates a new world folder inside the selected parent without replacing the parent directory.
- Minecraft textures are now a separate installation under Settings > Resource Packs.
- Includes map art, inventory and diagnostics fixes.

Back up important worlds before use. Install only trusted plugins: they execute Python code in the host process.
