# Устранение неполадок

## ModuleNotFoundError: No module named 'httpx'

Типичный traceback при запуске из исходников:

```text
Traceback (most recent call last):
  File "C:\Users\dima\PycharmProjects\P_Switcher\src\pswitcher\app.py", line 53, in <module>
    from pswitcher.runtime import Runtime  # noqa: E402
  File "C:\Users\dima\PycharmProjects\P_Switcher\src\pswitcher\runtime.py", line 23, in <module>
    from pswitcher.core.ai import (...)
  File "C:\Users\dima\PycharmProjects\P_Switcher\src\pswitcher\core\ai.py", line 33, in <module>
    import httpx
ModuleNotFoundError: No module named 'httpx'
```

### Что происходит

Цепочка импортов при старте: `app.py` → `pswitcher.runtime` → `pswitcher.core.ai` → `httpx`.
`httpx` — HTTP-клиент AI-модуля (`core/ai.py`, OpenAI-совместимые `/chat/completions`:
Ollama, OpenRouter, Groq, свой сервер). Зависимость объявлена в `pyproject.toml`
(`httpx>=0.27`), но **не установлена в тот интерпретатор, которым запущено приложение**.

Классический сценарий — запуск чужим venv: в приведённом примере команда выглядит как

```text
D:\Python\Client\venv\Scripts\python.exe C:\Users\dima\PycharmProjects\P_Switcher\src\pswitcher\app.py
```

то есть код P_Switcher выполняется окружением проекта `Client`, где зависимостей
P_Switcher нет. Пакет `pswitcher` при этом может быть доступен (editable-установка
или текущий каталог), а его сторонние зависимости — нет: они ставятся в окружение
отдельно.

### Диагностика

```powershell
python -c "import sys; print(sys.executable)"   # каким интерпретатором реально запускается
python -m pip show httpx                        # установлен ли httpx именно в него
```

`pip show httpx` должен вывести `Version: 0.27+` и `Location` внутри вашего venv.

### Решения

Вариант 1 (рекомендуется) — своё окружение + editable-установка:

```powershell
cd C:\Users\dima\PycharmProjects\P_Switcher
py -3.11 -m venv venv
venv\Scripts\python.exe -m pip install -e .
venv\Scripts\python.exe src\pswitcher\app.py
```

и укажите `venv\Scripts\python.exe` в PyCharm (Python Interpreter **и** Run Configuration —
подробно в [installation.md](installation.md#4-pycharm)).

Вариант 2 — установить зависимости в уже используемый интерпретатор:

```powershell
D:\Python\Client\venv\Scripts\python.exe -m pip install -e C:\Users\dima\PycharmProjects\P_Switcher
```

Вариант 3 — минимальный, только добить недостающий пакет:

```powershell
D:\Python\Client\venv\Scripts\python.exe -m pip install httpx
```

Не рекомендуется как постоянная практика: рядом всплывут `PySide6` и `pywin32`
(нужны для GUI и Windows-слоя), и придётся ставить их по одному.

### Профилактика

* один venv на проект, в корне репозитория;
* в PyCharm интерпретатор проекта, а не общий для нескольких проектов;
* зависимости ставить только `pip install -e .` из корня репозитория;
* перед запуском — `python -c "import sys; print(sys.executable)"`.

## «GUI недоступен … консольный режим»

Не ошибка. Если импорт PySide6 не удался, приложение продолжает работать в консоли
и реагирует на горячие клавиши (`app.py`: `_run_gui` ловит `ImportError` и передаёт
управление `_run_console`). Хотите трей и окна — `pip install -e .`, PySide6
ставится автоматически.

## «P_Switcher работает только на Windows»

`app.py` проверяет `sys.platform != "win32"` и завершается с кодом 1. Ядро
(`core/`) платформонезависимо и тестируется в CI на Linux и Windows
(Python 3.11/3.12), но хук клавиатуры и `SendInput` существуют только в `win/`.

## «не удалось запустить хук»

`Runtime.start()` не смог установить низкоуровневый хук `WH_KEYBOARD_LL`
(`win/keyboard_hook.py`). Проверьте, что не запущен второй экземпляр приложения.
Если окно-цель запущено от администратора — см. UIPI в [limitations.md](limitations.md):
синтетический ввод в повышенные окна не доходит, это ограничение Windows, а не баг.

## Автозамена не срабатывает в конкретном окне

Проверьте по порядку: приложение не в списке исключений (`core/exclusions.py`,
настройки) → окно не от администратора ([limitations.md](limitations.md)) →
приложение не игнорирует `SendInput` (игры, защищённые поля, RDP-клиенты).
