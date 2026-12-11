# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec: сборка P_Switcher в один exe (onefile, без консоли).

Полный аналог команды из README:

    pyinstaller --onefile --noconsole --clean --name P_Switcher \
        --collect-data pswitcher src/pswitcher/app.py

Запуск из корня репозитория (одним интерпретатором, см. build_exe.bat):

    python -m pip install -e . pyinstaller
    python -m PyInstaller --clean --noconfirm P_Switcher.spec

Результат: dist/P_Switcher.exe (PyInstaller >= 6).

Частотные словари (src/pswitcher/core/data/*.txt) кладутся внутрь пакета
pswitcher в бандле, поэтому их загрузка через importlib.resources
(pswitcher.core.detector) работает без изменений кода.

Сторонние зависимости приложения — только httpx и PySide6 (win-слой
использует ctypes, pywin32 не импортируется). Обе перечислены в
hiddenimports явно и проверяются перед сборкой: если их нет в
окружении, сборка падает с понятной ошибкой вместо «тихого» exe,
падающего при запуске с ModuleNotFoundError.
"""

import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
SRC = ROOT / "src"
ENTRY = SRC / "pswitcher" / "app.py"

# --- pre-flight: сторонние зависимости обязаны быть в окружении сборки ---
# Импортируем, а не только ищем через find_spec: подхватываются и сломанные
# транзитивные цепочки (например, httpx без anyio/sniffio) — иначе сборка
# «тихо» выпустит exe, падающий при запуске с ModuleNotFoundError.
REQUIRED_DEPS = ["httpx", "PySide6"]
_missing = []
for _dep in REQUIRED_DEPS:
    try:
        __import__(_dep)
    except Exception as _exc:
        _missing.append(f"{_dep} ({_exc})")
if _missing:
    raise SystemExit(
        "P_Switcher.spec: в окружении сборки не работают зависимости: "
        + ", ".join(_missing)
        + "\n\nСборка идёт интерпретатором: "
        + sys.executable
        + " (Python " + sys.version.split()[0] + ")"
        + "\nОбычно это значит, что на машине несколько Python и голый "
        + "\n'pyinstaller' с PATH указывает на тот, где зависимостей нет "
        + "(pip ставил их в другой)."
        + "\nСобирайте одним интерпретатором:"
        + "\n    python -m pip install -e . pyinstaller"
        + "\n    python -m PyInstaller --clean --noconfirm P_Switcher.spec"
        + "\nили просто запустите build_exe.bat — он делает то же самое."
    )

# --- данные пакета: частотные словари + файл с источниками ---
DATA_DIR = SRC / "pswitcher" / "core" / "data"
datas = [(str(p), "pswitcher/core/data") for p in sorted(DATA_DIR.glob("*.txt"))]
datas.append((str(DATA_DIR / "SOURCES.md"), "pswitcher/core/data"))

# --- веб-консоль (#40): включается в сборку, если библиотеки установлены.
# Приложение работает и без них (консоль отключается с записью в лог),
# поэтому зависимость опциональна и в сборке: нет fastapi/uvicorn в
# окружении сборки - exe собирается без веб-консоли.
hiddenimports = ["httpx", "PySide6"]
WEB_DIR = SRC / "pswitcher" / "webstatic"
try:
    import fastapi  # noqa: F401
    import uvicorn  # noqa: F401

    hiddenimports.extend(
        [
            "fastapi",
            "uvicorn",
            # динамические импорты uvicorn (протоколы, lifespan)
            "uvicorn.protocols.http.auto",
            "uvicorn.protocols.websockets.auto",
            "uvicorn.lifespan.on",
        ]
    )
    # uvicorn[standard] (pyproject: extra web): HTTP-протокол на httptools
    try:
        import httptools  # noqa: F401

        hiddenimports.append("uvicorn.protocols.http.httptools_impl")
    except ImportError:
        pass
    # без websockets/wsproto uvicorn не поднимает маршрут /ws — живой
    # журнал веб-консоли не работает
    try:
        import websockets  # noqa: F401

        hiddenimports.extend(
            ["websockets", "uvicorn.protocols.websockets.websockets_impl"]
        )
    except ImportError:
        pass
    # монитор ресурсов: psutil импортируется лениво в ResourceMonitor
    try:
        import psutil  # noqa: F401

        hiddenimports.append("psutil")
    except ImportError:
        pass
    if WEB_DIR.is_dir():
        for web_file in sorted(WEB_DIR.iterdir()):
            datas.append((str(web_file), "pswitcher/webstatic"))
    print("P_Switcher.spec: веб-консоль включена в сборку (fastapi/uvicorn)")
except ImportError:
    print("P_Switcher.spec: веб-консоль НЕ включена (нет fastapi/uvicorn)")

a = Analysis(
    [str(ENTRY)],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hiddenimports,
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
