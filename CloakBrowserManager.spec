# -*- mode: python ; coding: utf-8 -*-
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

source = Path(SPECPATH)
cloak_root = source.parent / 'CloakBrowser'
if not cloak_root.exists():
    cloak_root = Path('D:/VIBECODE/CloakBrowser')
if cloak_root.exists() and str(cloak_root) not in sys.path:
    sys.path.insert(0, str(cloak_root))

datas = [
    (str(source / 'profile_import_template.csv'), '.'),
    (str(source / 'extensions'), 'extensions'),
]
binaries = []
hiddenimports = [
    'cloakbrowser',
    'geoip2.database',
    'socksio',
    'api_server',
    'synchronizer',
    'extensions_core',
    'workflow_core',
    'ui_theme',
    'ui_components',
    'account_vault',
    'content_affiliate',
    'warmup_presets',
    'fingerprint_pool',
    'sync_core',
    'account_discovery',
    'cloak_mcp_server',
    'creator_ops',
    'analytics_core',
    'dialogs_creator',
    'dialogs_integrations',
]
hiddenimports += collect_submodules('cloakbrowser')

cloak_ret = collect_all('cloakbrowser')
datas += cloak_ret[0]
binaries += cloak_ret[1]
hiddenimports += cloak_ret[2]

tmp_ret = collect_all('playwright')
datas += tmp_ret[0]
binaries += tmp_ret[1]
hiddenimports += tmp_ret[2]


a = Analysis(
    [str(source / 'app.py')],
    pathex=[str(source), str(cloak_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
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
    [],
    exclude_binaries=True,
    name='CloakBrowserManager',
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
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='CloakBrowserManager',
)
