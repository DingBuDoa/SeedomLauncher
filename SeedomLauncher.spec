# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

root = Path(SPECPATH)
assets = root / 'assets'
a = Analysis(
    [str(root / 'src/launcher.py')],
    pathex=[str(root / 'src')],
    binaries=[],
    datas=[(str(assets / name), 'assets') for name in
           ('Seedom-wordmark.svg', 'Seedom.ico', 'check.svg', 'patch-1.1.1.zip')],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
# This Qt build imports the stable Windows ICU API from System32/icuuc.dll.
# An unrelated Poppler/Conda ICU on PATH exports versioned symbols and must
# never shadow Windows ICU in the bundle. Windows 10/11 supply the native API.
a.binaries = [entry for entry in a.binaries
              if Path(entry[0]).name.lower() != 'icuuc.dll'
              and not Path(entry[0]).name.lower().startswith('icudt')]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='SeedomLauncher', debug=False, bootloader_ignore_signals=False,
    strip=False, upx=False, console=False,
    icon=str(assets / 'Seedom.ico'),
)
