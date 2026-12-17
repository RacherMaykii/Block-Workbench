# Third-party components

- Native backend: modified Google LevelDB, Snappy and zlib. See native_backends/leveldb_native_backend/LICENSES and BUILDING_LEVELDB_WIN64.md.
- Block templates: transformed CloudburstMC/Data palettes. See resources/block_templates/profiles.json for source URLs, commit IDs and hashes and CloudburstMC-Data-LICENSE for the license text. The historical license caveats in the profiles still apply.
- Optional Minecraft Bedrock sample resources (installed separately, not bundled): (c) Mojang AB. All rights reserved. See [Minecraft EULA](https://www.minecraft.net/en-us/eula) and [usage guidelines](https://www.minecraft.net/en-us/usage-guidelines). This project is not affiliated with or endorsed by Mojang or Microsoft.
- Python, PySide6 / Qt, Shiboken, Qt WebEngine, Pillow, NumPy, Markdown and the PyInstaller bootloader retain their own terms. The portable build collects available distribution notices under _internal/licenses. These files are not a substitute for checking the applicable Qt, Chromium and other redistribution requirements.

This inventory does not grant redistribution rights. Verify permission for bundled assets and third-party code before publishing binaries or plugin packages.
