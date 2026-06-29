# Third-Party License Notices

Keep third-party license notices for native backend binaries in this folder.

Current notices:

- `LEVELDB_LICENSE.txt` - Google LevelDB license notice.
- `ZLIB_LICENSE.txt` - zlib license notice, required when the bundled DLL links zlib.
- `SNAPPY_LICENSE.txt` - Snappy license notice, required when the package bundles `snappy.dll`.

Source checkouts do not need to include native DLL files. Release packages that
bundle `vendor/win64/leveldb_bedrock_nocompact.dll` or `vendor/win64/snappy.dll` must keep
the matching license notices here.
