# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

block_cipher = None

a = Analysis(
    ['knowledge_base/webui/app.py'],
    pathex=[],
    binaries=[],
    datas=[('knowledge_base', 'knowledge_base')],
    hiddenimports=[
        'jieba', 'whisper', 'zhconv', 'PIL', 'lxml', 'trafilatura',
        'playwright', 'paddleocr', 'easyocr', 'urllib3', 'requests',
        'bs4', 'knowledge_base.collectors.webpage',
        'knowledge_base.collectors.video',
        'knowledge_base.collectors.playlist',
        'knowledge_base.analyzers.status',
        'knowledge_base.analyzers.tags',
        'knowledge_base.analyzers.search',
        'knowledge_base.analyzers.review',
        'knowledge_base.fixers.backup',
        'knowledge_base.fixers.optimize',
        'knowledge_base.fixers.clean',
        'knowledge_base.core.config',
        'knowledge_base.core.utils',
        'knowledge_base.dedup',
        'knowledge_base.feedback',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='知识引擎',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)