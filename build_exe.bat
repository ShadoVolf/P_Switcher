@echo off
rem ============================================================
rem Сборка P_Switcher в один exe через PyInstaller (P_Switcher.spec).
rem
rem Зачем скрипт: при нескольких Python на машине голый "pyinstaller"
rem с PATH может указывать на другой интерпретатор, чем pip, — тогда
rem зависимости (httpx, PySide6) не находятся и exe выходит битым.
rem Здесь ОДИН интерпретатор на всё: зависимости ставятся тем же
rem python, которым затем запускается PyInstaller
rem (python -m pip / python -m PyInstaller).
rem
rem Запуск из корня репозитория: build_exe.bat
rem Результат: dist\P_Switcher.exe
rem ============================================================

setlocal
cd /d "%~dp0"

if not exist P_Switcher.spec (
    echo Ошибка: запустите скрипт из корня репозитория P_Switcher.
    exit /b 1
)

echo Интерпретатор сборки:
python -c "import sys; print(' ', sys.executable); print('  Python', sys.version.split()[0])"

rem pyinstaller>=6.10: свежие хуки PySide6 (старый 6.1.0 не знает Qt 6.12)
rem extra "web" ставит fastapi/uvicorn: P_Switcher.spec включает
rem веб-консоль в сборку, если библиотеки присутствуют (#40)
python -m pip install -e .[web] "pyinstaller>=6.10"
if errorlevel 1 (
    echo Ошибка установки зависимостей.
    exit /b 1
)

python -m PyInstaller --clean --noconfirm P_Switcher.spec
if errorlevel 1 (
    echo Сборка PyInstaller завершилась с ошибкой.
    exit /b 1
)

echo.
echo Готово: dist\P_Switcher.exe
endlocal
