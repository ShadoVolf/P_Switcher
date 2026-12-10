"""Проверка целостности каркаса: версия, импортируемость, запуск app.py."""

import os
import subprocess
import sys
from pathlib import Path

import pswitcher

#: путь к точке входа (src/pswitcher/app.py)
_APP = Path(__file__).parent.parent / "src" / "pswitcher" / "app.py"

#: окружение подпроцесса без путей импорта текущего процесса
_CLEAN_ENV = {
    k: v
    for k, v in os.environ.items()
    if k.upper() not in ("PYTHONPATH", "PYTHONHOME")
}


def test_version() -> None:
    """Версия пакета соответствует 0.1.0."""
    assert pswitcher.__version__ == "0.1.0"


def test_subpackages_importable() -> None:
    """Все три слоя проекта импортируются без побочных эффектов."""
    import pswitcher.core
    import pswitcher.ui
    import pswitcher.win  # noqa: F401


def test_entry_point_importable() -> None:
    """Модуль точки входа импортируется и содержит main()."""
    from pswitcher import app

    assert callable(app.main)


def test_app_py_imports_when_run_as_file() -> None:
    """Бутстрап app.py вставляет src/ в путь при запуске файла напрямую.

    Regression: ``python src/pswitcher/app.py`` падал с ModuleNotFoundError
    ('pswitcher') — при запуске файла в sys.path попадает каталог самого
    файла (src/pswitcher/), а не корень src/ (фикс: _bootstrap_src_layout).
    В CI пакет установлен, и ImportError без бутстрапа не воспроизвести,
    поэтому проверяем само поведение: src/ оказывается в начале пути.
    """
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import importlib.util, sys\n"
            "from pathlib import Path\n"
            f"spec = importlib.util.spec_from_file_location('app_direct', r'{_APP}')\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(module)\n"
            "src_root = str(Path(module.__file__).resolve().parent.parent)\n"
            "print('main ok:', callable(module.main))\n"
            "print('version:', module.__version__)\n"
            "print('src first:', sys.path[0] == src_root)\n",
        ],
        capture_output=True,
        text=True,
        env=_CLEAN_ENV,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "ModuleNotFoundError" not in result.stderr, result.stderr
    assert "main ok: True" in result.stdout, result.stdout + result.stderr
    assert f"version: {pswitcher.__version__}" in result.stdout
    assert "src first: True" in result.stdout, result.stdout + result.stderr


def test_app_py_direct_run_linux() -> None:
    """Полный запуск файла app.py на Linux: честный отказ, не краш импорта.

    На Linux приложение обязано отказаться с кодом 1 и сообщением
    «работает только на Windows» — но НЕ с ModuleNotFoundError. На
    Windows запуск поднимал бы настоящий хук, поэтому там не запускаем.
    """
    if sys.platform == "win32":
        return
    result = subprocess.run(
        [sys.executable, str(_APP)],
        capture_output=True,
        text=True,
        env=_CLEAN_ENV,
        timeout=60,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "ModuleNotFoundError" not in result.stderr, result.stderr
    assert "только на Windows" in result.stderr or "только на Windows" in (
        result.stdout
    ), result.stdout + result.stderr
