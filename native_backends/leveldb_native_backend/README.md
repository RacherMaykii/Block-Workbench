# Block Workbench Native LevelDB Backend

This folder is a low-coupling native LevelDB backend layer for Block Workbench.

It is intentionally separate from the editor's business logic:

- It does not know anything about Minecraft, chunks, NBT, maps, players, or UI.
- It exposes a small Python API compatible with Block Workbench's backend adapter.
- It loads a Google LevelDB dynamic library through a thin `ctypes` wrapper.

Expected API:

```python
from bw_leveldb_native import DB

db = DB("path/to/db", create_if_missing=False)
for key, value in db.iterate():
    ...
db.get(key)
db.put(key, value)
db.delete(key)
db.put_batch({key: value, other_key: None})
db.close()
```

Backend identity:

- package name: `leveldb_native_backend`
- import name: `bw_leveldb_native`
- class name: `bw_leveldb_native.DB`
- backend_name: `bw_leveldb_native`
- capabilities: `open,iterate,get,put,delete,put_batch`

The source repository does not need to commit
`vendor/win64/leveldb_bedrock_nocompact.dll`.
Release packages may bundle the DLL, but must keep the corresponding LevelDB
license notice in `LICENSES/`.

Safety notes:

- `create_if_missing` defaults to `False`.
- Keys and values are always passed as `bytes + length`, not C strings.
- C API error strings and returned values are released with `leveldb_free`.
- Iterators call `leveldb_iter_get_error` before destruction.
- This backend does not repair, destroy, compact, or intentionally rewrite a
  database unless the caller explicitly performs put/delete/batch operations.
- The bundled DLL exposes an extra C API option to disable automatic
  compactions; Block Workbench enables it to avoid large file growth during
  scans and small edits.

Compatibility note:

- Bedrock worlds may contain Mojang raw-deflate table blocks with compression
  type `0x04`. The built-in backend expects
  `leveldb_bedrock_nocompact.dll` to support that type. A vanilla Google
  LevelDB DLL may report `Corruption: bad block type`.
