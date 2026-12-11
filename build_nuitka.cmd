@echo off
rem ============================================================
rem Сборка P_Switcher в один exe через Nuitka (onefile).
rem
rem У Nuitka нет .spec-файлов (в отличие от PyInstaller) — все
rem параметры сборки заданы здесь. Аналог P_Switcher.spec.
rem Включает веб-консоль (#40): fastapi/uvicorn + статика webstatic
rem (в PyInstaller то же делает P_Switcher.spec).
rem
rem Запуск из корня репозитория (cmd или PowerShell):
rem     build_nuitka.cmd
rem Результат: dist\P_Switcher.exe
rem
rem Примечания:
rem  * первый запуск скачивает зависимости Nuitka (gcc/ccache),
rem    флаг --assume-yes-for-downloads делает это без вопросов;
rem  * сборка onefile долго распаковывается антивирусом при первом
rem    запуске exe — это нормально;
rem  * chcp 65001 нужен для русских сообщений: .cmd-файл хранится
rem    в UTF-8, а консоль Windows по умолчанию в OEM-кодировке.
rem ============================================================

setlocal
cd /d "%~dp0"
chcp 65001 >nul

if not exist src\pswitcher\app.py (
    echo Ошибка: запустите скрипт из корня репозитория P_Switcher.
    exit /b 1
)

rem Один интерпретатор на всё: зависимости ставятся тем же python,
rem которым затем компилирует Nuitka (python -m pip / python -m nuitka).
rem Голый pip при нескольких Python на машине может указывать на другой
rem интерпретатор — тогда httpx/PySide6 не попадут в сборку.
echo Интерпретатор сборки:
python -c "import sys; print(' ', sys.executable); print('  Python', sys.version.split()[0])"

rem Пакет нужен для --include-package и чтения версии. Extra "web"
rem ставит fastapi, uvicorn[standard] и psutil: uvicorn[standard] тянет
rem websockets — без него uvicorn не поднимает WebSocket-маршрут /ws
rem и живой журнал в собранном exe не работает. Без fastapi/uvicorn
rem консоль в exe просто отключится с записью в лог (как и в PyInstaller
rem без библиотек).
python -m pip install -e .[web]
if errorlevel 1 (
    echo Ошибка установки зависимостей.
    exit /b 1
)
rem Nuitka >= 2.0: ниже используется --windows-console-mode,
rem в Nuitka 1.x этот флаг назывался --disable-console.
python -m pip install "nuitka>=2.0"
if errorlevel 1 (
    echo Ошибка установки Nuitka.
    exit /b 1
)

rem Предполётная проверка по образцу REQUIRED_DEPS в P_Switcher.spec:
rem библиотеки обязаны импортироваться тем же интерпретатором, которым
rem собираем, — иначе Nuitka «тихо» выпустит exe без веб-консоли,
rem живого журнала или монитора ресурсов.
python -c "import httpx, PySide6, fastapi, uvicorn, psutil, websockets"
if errorlevel 1 (
    echo Ошибка: зависимости не импортируются тем же интерпретатором,
    echo которым собираем — обычно на машине несколько Python.
    echo Соберите одним интерпретатором: python -m pip install -e .[web],
    echo затем python -m nuitka ... как в этом файле.
    exit /b 1
)

rem Версия из src/pswitcher/__init__.py (пакет уже установлен), дополненная
rem до 4 компонентов: ресурс VERSIONINFO в exe требует формат a.b.c.d.
for /f "usebackq delims=" %%V in (`python -c "from pswitcher import __version__; p=__version__.split('.'); print('.'.join(p+['0']*(4-len(p))))"`) do set VER=%%V
echo Версия: %VER%

rem --include-package ниже — не страховка от «ModuleNotFoundError в exe»:
rem * psutil импортируется лениво (try/except в webconsole.ResourceMonitor) —
rem   без него монитор ресурсов отдаёт {"available": false};
rem * websockets выбирается uvicorn по строке конфига — пакет нужен целиком;
rem * uvicorn сам динамически импортирует реализации протоколов/lifespan.
python -m nuitka ^
    --onefile ^
    --enable-plugin=pyside6 ^
    --windows-console-mode=disable ^
    --include-package=pswitcher ^
    --include-package=httpx ^
    --include-package=fastapi ^
    --include-package=uvicorn ^
    --include-package=psutil ^
    --include-package=websockets ^
    --include-data-dir=src/pswitcher/core/data=pswitcher/core/data ^
    --include-data-dir=src/pswitcher/webstatic=pswitcher/webstatic ^
    --onefile-tempdir-spec="{CACHE_DIR}/{COMPANY}/{PRODUCT}/{VERSION}" ^
    --company-name="ShadoVolf" ^
    --product-name="P_Switcher" ^
    --product-version=%VER% ^
    --file-version=%VER% ^
    --assume-yes-for-downloads ^
    --output-dir=dist ^
    --output-filename=P_Switcher.exe ^
    src\pswitcher\app.py

if errorlevel 1 (
    echo Сборка Nuitka завершилась с ошибкой.
    exit /b 1
)

echo Готово: dist\P_Switcher.exe
endlocal
