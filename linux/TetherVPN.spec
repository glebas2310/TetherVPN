# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH)
analysis = Analysis(
    [str(root / "proxy_switcher_linux.py")],
    pathex=[str(root)],
    datas=[(str(root / "app_icon.png"), ".")] + collect_data_files("customtkinter"),
    # Pillow's native ImageTk bridge loads _tkinter_finder at runtime.
    hiddenimports=["pystray._xorg", "PIL.ImageTk", "PIL._imagingtk", "PIL._tkinter_finder"],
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
