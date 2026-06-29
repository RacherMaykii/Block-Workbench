Place a compatible 64-bit `leveldb_bedrock_nocompact.dll` here.

The DLL is not required for the source repository. Build or obtain it separately
and keep the matching license notice in `native_backends/leveldb_native_backend/LICENSES/`.

Current development state:

- `leveldb_bedrock_nocompact.dll` - Bedrock-compatible build with raw-deflate,
  Snappy support, and auto-compaction disabled through the C API.
- `snappy.dll` - Runtime dependency when `leveldb_bedrock_nocompact.dll` links Snappy dynamically.

If you build the DLL locally, also place `LEVELDB_COMMIT.txt` next to it with
the source commit or release tag used for that binary.
