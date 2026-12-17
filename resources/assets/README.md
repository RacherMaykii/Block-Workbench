# Optional game resources

The application reads the active resource pack under `%LOCALAPPDATA%/BlockWorkbench/resource_packs`. Use Settings > Resource Packs and restart. The importer only takes texture indexes and selected PNG/TGA assets. It does not install behavior packs or change worlds.

For development only, a local ignored `vanilla/` folder with both JSON indexes at its root and a `textures/` tree is used when no pack is installed. Portable builds never use that fallback. Tests that verify actual texture mappings require the pinned Bedrock Samples full pack. Do not commit or bundle downloaded assets.
