"""Автозапуск с Windows: ключ Run в HKCU (без прав администратора).

При сборке PyInstaller (--onefile) регистрируется путь к exe; в
разработке — pythonw -m pswitcher.app (окно консоли не открывается).
Включается галочкой в настройках; ключ создаётся/удаляется сразу при
сохранении настроек, перезапуск не требуется.
"""

from __future__ import annotations

import logging
import sys
from types import ModuleType

logger = logging.getLogger(__name__)

#: имя значения в ключе Run
VALUE_NAME = "P_Switcher"
#: ключ автозапуска текущего пользователя
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_command(executable: str, *, frozen: bool) -> str:
    """Команда автозапуска: exe сборки или pythonw -m pswitcher.app."""
    if frozen:
        return f'"{executable}"'
    return f'"{executable}" -m pswitcher.app'


def _winreg() -> ModuleType:
    """winreg только на Windows (импортируется лениво)."""
    if sys.platform != "win32":
        raise RuntimeError("Автозапуск доступен только на Windows")
    import winreg

    return winreg


def current_command() -> str:
    """Команда текущего процесса для ключа Run."""
    return autostart_command(
        sys.executable, frozen=bool(getattr(sys, "frozen", False))
    )


def is_enabled() -> bool:
    """Есть ли запись P_Switcher в ключе Run."""
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
            return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("autostart: не удалось прочитать ключ Run: %s", exc)
        return False


def enable() -> bool:
    """Создать запись автозапуска. True — успех."""
    winreg = _winreg()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, current_command())
        logger.info("autostart: включён (%s)", VALUE_NAME)
        return True
    except OSError as exc:
        logger.warning("autostart: не удалось включить: %s", exc)
        return False


def disable() -> bool:
    """Удалить запись автозапуска. True — успеха или записи не было."""
    winreg = _winreg()
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, VALUE_NAME)
        logger.info("autostart: отключён")
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        logger.warning("autostart: не удалось отключить: %s", exc)
        return False


def sync(enabled: bool) -> bool:
    """Привести ключ Run в соответствие настройке."""
    return enable() if enabled else disable()
