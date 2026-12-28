# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['desktop.pyw'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets'), ('tools/extract_icons.ps1', 'tools'), ('app.pyw', '.'), ('README.md', '.')],
    hiddenimports=['desktop_pet', 'glass_surface', 'clipboard_box', 'starry_settings', 'starry_gl_compositor', 'ripple_plugin', 'ripple_plugin.audio', 'ripple_plugin.plugin', 'ripple_plugin.surface'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'pandas', 'openpyxl', 'lxml', 'pypdf', 'docx', 'pptx', 'xlsxwriter'],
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
    name='guiwei',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets/app.ico'],
)
