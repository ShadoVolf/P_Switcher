# Установка и запуск

Требования: **Windows 10/11 x64** (ядро и тесты кроссплатформенны, но хук клавиатуры и
`SendInput` — только Windows), **Python 3.11+** (CI проверяет 3.11 и 3.12), git.

## 1. Клонирование

```powershell
git clone https://github.com/ShadoVolf/P_Switcher.git
cd P_Switcher
```

## 2. Виртуальное окружение

Один проект — одно окружение. Не запускайте `app.py` интерпретатором **чужого** venv
(например, `D:\Python\OtherProject\venv`): зависимости P_Switcher в нём не установлены,
и любой импорт упадёт с `ModuleNotFoundError` (см. [troubleshooting.md](troubleshooting.md)).

```powershell
py -3.11 -m venv venv
venv\Scripts\activate
python -c "import sys; print(sys.executable)"   # должен показать ...\P_Switcher\venv\Scripts\python.exe
```

## 3. Зависимости

```powershell
pip install -e .
```

Команда ставит зависимости из `pyproject.toml` (`PySide6`, `httpx`, `pywin32` на Windows)
и регистрирует пакет в режиме editable: после неё работают и консольная команда
`p-switcher`, и импорт `pswitcher` из любого каталога.

Для разработки (pytest, ruff, mypy):

```powershell
pip install -e ".[dev]"
```

Проверка:

```powershell
python -m pip show httpx p-switcher
p-switcher
```

Запуск из исходников без консольной команды — из корня проекта, тем же
интерпретатором, в который ставили зависимости:

```powershell
venv\Scripts\python.exe src\pswitcher\app.py
```

## 4. PyCharm

1. `File → Settings → Project: P_Switcher → Python Interpreter`.
2. `Add Interpreter → Add Local Interpreter → Virtualenv Environment → Existing` —
   укажите `venv\Scripts\python.exe` **этого** проекта.
3. `Run → Edit Configurations → <конфигурация app>` — Python interpreter: тот же venv.

Быстрая проверка перед запуском:

```powershell
venv\Scripts\python.exe -c "import sys; print(sys.executable)"
```

Если печатается путь чужого окружения (например, `D:\Python\Client\venv\...`) —
запускается не тот интерпретатор: либо смените его (шаг 2), либо выполните
`pip install -e .` в том окружении, которым реально запускается приложение.

## 5. Сборка exe

Один файл собирается PyInstaller'ом: локально —

```powershell
pip install -e . pyinstaller
pyinstaller --onefile --noconsole --clean --name P_Switcher --collect-data pswitcher src/pswitcher/app.py
```

— или автоматически: пуш тега `v*` запускает [.github/workflows/release.yml](../.github/workflows/release.yml)
(тесты на Windows → PyInstaller → GitHub Release).

## Что почитать дальше

* [Архитектура](architecture.md) — слои `core` / `win` / `ui`, цепочка запуска.
* [Устранение неполадок](troubleshooting.md) — `ModuleNotFoundError`, «GUI недоступен» и другие типовые ситуации.
* [Ограничения](limitations.md) — UIPI, игры, защищённые поля.
