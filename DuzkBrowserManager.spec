# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

source = Path(SPECPATH)

datas = [
    (str(source / 'assets' / 'profile_import_template.csv'), 'assets'),
    (str(source / 'assets' / 'profile_import_template.csv'), '.'),
    (str(source / 'extensions'), 'extensions'),
]
binaries = []
hiddenimports = [
    'duzk_engine',
    'geoip2.database',
    'maxminddb',
    'socksio',
    'httpx',
    'api_server',
    'synchronizer',
    'extensions_core',
    'workflow_core',
    'ui_theme',
    'ui_components',
    'ui_icons',
    'account_vault',
    'content_affiliate',
    'warmup_presets',
    'fingerprint_pool',
    'sync_core',
    'account_discovery',
    'duzk_mcp_server',
    'creator_ops',
    'analytics_core',
    'automation_scheduler',
    'mcp_config_writer',
    'dialogs_creator',
    'dialogs_integrations',
    'dialogs_social',
    'dialogs_video',
    'dialogs_ops',
    'dialogs_team',
    'dialogs_profiles',
    'dialogs_proxy',
    'dialogs_maintenance',
    'dialogs_workflow',
    'ui_shared',
    'browser_worker',
    'smoke_tests',
    'media_storage',
    'social_publish',
    'video_studio',
    'notifier',
]
hiddenimports += collect_submodules('duzk_engine')

tmp_ret = collect_all('playwright')
datas += tmp_ret[0]
binaries += tmp_ret[1]
hiddenimports += tmp_ret[2]


a = Analysis(
    [str(source / 'app.py')],
    pathex=[
        str(source),
        str(source / 'src' / 'core'),
        str(source / 'src' / 'automation'),
        str(source / 'src' / 'server'),
        str(source / 'src' / 'ui'),
    ],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['cloakbrowser'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DuzkBrowserManager',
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
    name='DuzkBrowserManager',
)
