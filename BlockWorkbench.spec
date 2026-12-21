# -*- mode: python ; coding: utf-8 -*-
from importlib.metadata import distribution
from pathlib import Path
import sys

root = Path(SPECPATH)
native = Path("native_backends/leveldb_native_backend")
vendor = native / "vendor/win64"


def include(relative):
    path = root / relative
    if not path.exists():
        raise FileNotFoundError(f"Missing build input: {path}")
    return str(path), (relative if path.is_dir() else relative.parent).as_posix()


binaries = [include(vendor / name) for name in ("leveldb_bedrock_nocompact.dll", "snappy.dll")]
datas = [include(Path(item)) for item in (
    "resources/app_icons", "resources/ui_icons", "resources/style.qss", "resources/block_templates",
    "docs/images", "docs/HELP.md", "docs/PLUGIN_HOST_API.md", "docs/MCP_AGENT_GUIDE.md",
    "README.md", "CHANGELOG.md", "THIRD_PARTY_NOTICES.md",
)]
datas += [include(vendor / "LEVELDB_COMMIT.txt"), include(native / "LICENSES")]
datas += [include(p.relative_to(root)) for p in (root / native / "bw_leveldb_native").glob("*.py")]
for name in ("numpy", "Pillow", "Markdown", "PySide6", "PySide6_Essentials", "PySide6_Addons", "shiboken6", "PyInstaller"):
    dist = distribution(name)
    for item in dist.files or ():
        if ".dist-info/licenses/" in str(item).replace(chr(92), "/"):
            target = Path("licenses") / name / Path(*item.parts[2:]).parent
            datas.append((str(dist.locate_file(item)), target.as_posix()))
python_license = Path(sys.base_prefix) / "LICENSE.txt"
if python_license.exists():
    datas.append((str(python_license), "licenses/python"))

a = Analysis(
    [str(root / "main.py")],
    pathex=[str(root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=['PySide6.QtOpenGLWidgets', 'PySide6.QtOpenGL'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
# Qt uses the Windows ICU ABI. Dependency scanning can pick up Poppler's
# incompatible ICU 78 from PATH (suffixed exports) and shadow System32.
# Keep Qt WebEngine's resources/icudtl.dat; only exclude these stray DLLs.
a.binaries = [item for item in a.binaries if item[0].lower() not in {'icuuc.dll', 'icudt78.dll'}]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='BlockWorkbench',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(root / "resources/app_icons/app_icon.ico")],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='BlockWorkbench',
)
