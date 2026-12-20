# Optional native stdio launcher. Keep it separate from the windowed Qt executable.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH)
datas = collect_data_files("jsonschema_specifications") + copy_metadata("mcp", recursive=True)
a = Analysis(
    [str(root / "mcp_server.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=["anyio._backends._asyncio"],
    excludes=["PySide6", "numpy", "PIL", "tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="BlockWorkbenchMCP",
    icon=[str(root / "resources/app_icons/app_icon.ico")],
    console=True,
    upx=False,
)
