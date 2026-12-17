# Building the Bedrock-Compatible LevelDB DLL for Windows x64

This backend loads `vendor/win64/leveldb_bedrock_nocompact.dll` through the
Google LevelDB C API. Bedrock worlds may contain Mojang raw-deflate table blocks using
compression type `0x04`; a vanilla Google LevelDB DLL can fail on those blocks
with `Corruption: bad block type`.

The DLL must also be built with Snappy compression support. Without Snappy,
LevelDB can rewrite tables uncompressed during compaction. After a delete or
overwrite, a later read can trigger compaction and make a small world database
grow many times larger. The Python binding explicitly requests Snappy
compression when opening a database, but the DLL must actually include Snappy
for this to help.

The bundled DLL also exposes `leveldb_options_set_disable_auto_compactions`.
Block Workbench enables that option when opening Bedrock worlds so a scan or a
small edit does not rewrite large portions of the database.

The source tree does not require committing the DLL. Release packages may ship
the DLL together with the matching license notices.

## Required inputs for the 0.2.0 portable build

The reference build uses a locally patched LevelDB 1.23.0. This repository does
not contain those C++ patches. A stock upstream checkout and CMake flags alone
will NOT reproduce this DLL. The metadata is a build label, not a Git commit.
To reproduce the application packaging, obtain the matching trusted binary set
from the maintainer or a previous verified portable package under
`_internal/native_backends/leveldb_native_backend/vendor/win64/`. Put these
three files into `vendor/win64/` in this backend directory:

- `leveldb_bedrock_nocompact.dll` (SHA-256 `bc53354e75a4d1097d5461b5c249bfe99b9e545036e7cdb7853179a0e31a05a5`)
- `snappy.dll` (SHA-256 `a47ed960f9b158bc74d0772d08b9c576ed0218eb7120c89a83536c2638dd69c0`)
- `LEVELDB_COMMIT.txt` containing `leveldb-1.23.0-local-raw-zlib-snappy`

Check DLL hashes with `Get-FileHash .\vendor\win64\*.dll -Algorithm SHA256`.
Keep all notices in LICENSES with the DLLs. Test only on disposable copies.

Run backend tests:

```powershell
.\.venv-blockworkbench\Scripts\python.exe -m unittest discover native_backends\leveldb_native_backend\tests
```

Notes:

- Build a 64-bit DLL for the 64-bit Python process.
- Keep the raw-deflate patch enabled when building for Bedrock worlds.
- Keep Snappy enabled. Verify the resulting DLL links or embeds Snappy before
  using it for write tests.
- Do not run repair, destroy, or compact automatically from this backend.
- Keep `create_if_missing=False` when opening real Minecraft worlds unless a
  test explicitly creates a temporary database.
