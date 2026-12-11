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
rem    запуске exe — это нормально.
rem ============================================================

setlocal
cd /d "%~dp0"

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

rem Пакет нужен для --include-package и чтения версии; extra "web"
rem ставит fastapi/uvicorn — без них exe соберётся, но веб-консоль
rem в нём будет отключена (как и в PyInstaller без библиотек)
python -m pip install -e .[web]
if errorlevel 1 (
    echo Ошибка установки зависимостей.
    exit /b 1
)
python -m pip install nuitka
if errorlevel 1 (
    echo Ошибка установки Nuitka.
    exit /b 1
)

rem Версия из src/pswitcher/__init__.py (пакет уже установлен)
for /f "usebackq delims=" %%V in (`python -c "from pswitcher import __version__; print(__version__)"`) do set VER=%%V
echo Версия: %VER%

python -m nuitka ^
    --onefile ^
    --enable-plugin=pyside6 ^
    --windows-console-mode=disable ^
    --include-package=pswitcher ^
    --include-package=httpx ^
    --include-package=fastapi ^
    --include-package=uvicorn ^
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
