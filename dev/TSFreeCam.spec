# -*- mode: python ; coding: utf-8 -*-


# Run from the dev\ folder:  python -m PyInstaller --clean --noconfirm TSFreeCam.spec
# Output: dev\dist\TSFreeCam.exe  ->  copy to the repository root
# (Optional: put your own icon.ico next to this file and set icon='icon.ico')
a = Analysis(
    ['../src/ts_freecam.py'],
    pathex=['../src'],
    binaries=[],
    datas=[('../freecam_addrs.json', '.')],
    hiddenimports=['battle_cam', 'shot', 'scan_vt', 'pausectl', 'addrs', 'cutcam', 'uihide'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='TSFreeCam',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    icon=None,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
