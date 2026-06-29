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

One reproducible local build flow:

```powershell
cd C:\path\to\build
git clone https://github.com/google/leveldb.git
cd leveldb
git rev-parse HEAD
cmake -S . -B build-win64 `
  -A x64 `
  -DCMAKE_BUILD_TYPE=Release `
  -DLEVELDB_BUILD_TESTS=OFF `
  -DLEVELDB_BUILD_BENCHMARKS=OFF `
  -DBUILD_SHARED_LIBS=ON `
  -DLEVELDB_SNAPPY_INCLUDE_DIR=C:\path\to\snappy\include `
  -DLEVELDB_SNAPPY_LIBRARY=C:\path\to\snappy\lib\snappy.lib `
  -DLEVELDB_ENABLE_RAW_ZLIB=ON `
  -DZLIB_INCLUDE_DIR=C:\path\to\zlib\include `
  -DZLIB_LIBRARY=C:\path\to\zlib\lib\zlibstatic.lib
cmake --build build-win64 --config Release
```

Copy the resulting DLL to:

```text
native_backends/leveldb_native_backend/vendor/win64/leveldb_bedrock_nocompact.dll
```

If the DLL dynamically links Snappy, also copy `snappy.dll` to the same
`vendor/win64` folder so Windows can resolve the dependency at runtime.

Record the LevelDB source commit:

```powershell
git rev-parse HEAD > C:\path\to\Block-Workbench\native_backends\leveldb_native_backend\vendor\win64\LEVELDB_COMMIT.txt
```

Also copy Google LevelDB's `LICENSE` text to:

```text
native_backends/leveldb_native_backend/LICENSES/LEVELDB_LICENSE.txt
```

If the DLL links zlib, keep the zlib license notice in:

```text
native_backends/leveldb_native_backend/LICENSES/ZLIB_LICENSE.txt
```

If the package bundles `snappy.dll`, keep the Snappy license notice in:

```text
native_backends/leveldb_native_backend/LICENSES/SNAPPY_LICENSE.txt
```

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
