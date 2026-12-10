# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: сборка P_Switcher в один exe (onefile, без консоли).

Полный аналог команды из README:

    pyinstaller --onefile --noconsole --clean --name P_Switcher \
        --collect-data pswitcher src/pswitcher/app.py

Запуск из корня репозитория:

    pyinstaller --clean --noconfirm P_Switcher.spec

Результат: dist/P_Switcher.exe (PyInstaller >= 6).

Частотные словари (src/pswitcher/core/data/*.txt) кладутся внутрь пакета
pswitcher в бандле, поэтому их загрузка через importlib.resources
(pswitcher.core.detector) работает без изменений кода. Win32-модули
(pywin32) и PySide6 импортируются статически и подхватываются анализом
без hiddenimports — как и в CLI-сборке релизного workflow.
"""

import re
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
SRC = ROOT / "src"
ENTRY = SRC / "pswitcher" / "app.py"

# --- данные пакета: частотные словари + файл с источниками ---
DATA_DIR = SRC / "pswitcher" / "core" / "data"
datas = [(str(p), "pswitcher/core/data") for p in sorted(DATA_DIR.glob("*.txt"))]
datas.append((str(DATA_DIR / "SOURCES.md"), "pswitcher/core/data"))

a = Analysis(
    [str(ENTRY)],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="P_Switcher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # icon="assets/icon.ico",  # добавить, когда в репозитории появится иконка
)
