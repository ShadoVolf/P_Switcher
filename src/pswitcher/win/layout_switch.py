"""Переключение раскладки клавиатуры Windows EN <-> RU.

Используется WM_INPUTLANGCHANGEREQUEST к foreground-окну: это корректный
способ сменить раскладку программно (без эмуляции Alt+Shift, которая
зависит от настроек пользователя и портит состояние модификаторов).

На non-Windows функции переключения поднимают RuntimeError.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from typing import Literal

logger = logging.getLogger(__name__)

WM_INPUTLANGCHANGEREQUEST = 0x0050

#: HKL (раскладки): старшее слово — идентификатор устройства, младшее — язык
HKL_EN_US = 0x04090409
HKL_RU_RU = 0x04190419

LayoutName = Literal["en", "ru"]

_HKL_BY_LANG: dict[LayoutName, int] = {"en": HKL_EN_US, "ru": HKL_RU_RU}

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.PostMessageW.argtypes = (
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
    _user32.PostMessageW.restype = wintypes.BOOL


def _require_win32() -> None:
    if sys.platform != "win32":
        raise RuntimeError("Переключение раскладки доступно только на Windows")


def switch_layout(target: LayoutName) -> bool:
    """Переключить раскладку активного окна на `target` (en/ru).

    Возвращает True, если сообщение отправлено. Окон без реакции
    (консоли старых версий, некоторые игры) может не быть — это
    документированное ограничение.
    """
    _require_win32()
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        logger.warning("switch_layout: нет активного окна")
        return False
    hkl = _HKL_BY_LANG[target]
    posted = _user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, hkl)
    if posted:
        logger.debug("раскладка переключена на %s (hwnd=%s)", target, hwnd)
    else:
        logger.warning(
            "PostMessageW(WM_INPUTLANGCHANGEREQUEST, %s) failed: %s",
            target,
            ctypes.get_last_error(),
        )
    return bool(posted)


def toggle_layout(current: LayoutName) -> bool:
    """Переключить раскладку на противоположную (EN<->RU)."""
    target: LayoutName = "ru" if current == "en" else "en"
    return switch_layout(target)
