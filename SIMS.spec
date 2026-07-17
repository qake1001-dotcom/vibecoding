# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

project_root = Path(SPEC).resolve().parent
page_scripts = sorted(str(path) for path in (project_root / 'pages').glob('*.py'))

a = Analysis(
    ['utils/desktop_launcher.py', 'app.py', *page_scripts],
    pathex=[],
    binaries=[],
    datas=copy_metadata('streamlit') + collect_data_files('streamlit') + [
        ('app.py', '.'),
        ('config.py', '.'),
        ('pages', 'pages'),
        ('assets', 'assets'),
    ],
    hiddenimports=sorted(collect_submodules('streamlit')),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'torch', 'torchvision', 'torchaudio', 'tensorflow', 'keras',
        'scipy', 'sklearn', 'cv2', 'IPython', 'pytest', 'tkinter',
        'PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'qtpy',
        'clr', 'clr_loader', 'pythonnet', 'notebook', 'jupyter', 'zmq',
        'statsmodels', 'patsy', 'sympy', 'joblib', 'jupyter_client',
        'ipykernel', 'ipywidgets', 'matplotlib_inline', 'debugpy',
    ],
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
    name='SIMS',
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
)
