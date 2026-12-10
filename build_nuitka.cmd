@echo off
rem ============================================================
rem Сборка P_Switcher в один exe через Nuitka (onefile).
rem
rem У Nuitka нет .spec-файлов (в отличие от PyInstaller) — все
rem параметры сборки заданы здесь. Аналог P_Switcher.spec.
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

rem Пакет нужен для --include-package и чтения версии
pip install -e .
pip install nuitka

rem Версия из src/pswitcher/__init__.py (пакет уже установлен)
for /f "usebackq delims=" %%V in (`python -c "from pswitcher import __version__; print(__version__)"`) do set VER=%%V
echo Версия: %VER%

python -m nuitka ^
    --onefile ^
    --enable-plugin=pyside6 ^
    --windows-console-mode=disable ^
    --include-package=pswitcher ^
    --include-data-dir=src/pswitcher/core/data=pswitcher/core/data ^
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
