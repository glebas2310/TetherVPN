# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH)
analysis = Analysis(
    [str(root / "proxy_switcher_linux.py")],
    pathex=[str(root)],
    datas=[(str(root / "app_icon.png"), ".")] + collect_data_files("customtkinter"),
    hiddenimports=["pystray._xorg", "PIL.ImageTk"],
)

exe = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="TetherVPN",
    console=False,
    upx=False,
)
