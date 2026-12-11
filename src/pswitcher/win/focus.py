"""Контекст фокуса активного окна: hwnd фокуса и позиция каретки.

GetGUIThreadINFO (user32) читает окно, владеющее фокусом клавиатуры,
и прямоугольник системной каретки в координатах клиента. По контексту
между нажатиями клавиш видно два события, невидимых для буфера слова:

* пользователь перешёл в другое поле или окно (изменился hwnd фокуса):
  в Outlook 2016 это поля «Кому» / «Тема» / тело письма;
* пользователь переставил каретку кликом мыши внутри того же поля
  (позиция прыгнула дальше, чем уходит при обычном наборе).

Оба события обязаны сбрасывать набранное слово: автозамена стирает
ровно слово из буфера, и слово, набранное «до клика», больше не
принадлежит текущей позиции каретки — иначе откат стирает соседние
слова (#38).

На non-Windows и при ошибках WinAPI контекст — None: детектор
молча выключается (замены не блокируются, буфер живёт как раньше).
Редакторы, рисующие собственную каретку и не отдающие прямоугольник
(высота 0), распознаются только по смене hwnd фокуса: прыжок каретки
внутри такого поля не виден — см. docs/limitations.md.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

logger = logging.getLogger(__name__)

#: контекст фокуса: (hwnd фокуса, x каретки, y каретки, высота каретки)
FocusContext = tuple[int, int, int, int] | None


if sys.platform == "win32":

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", wintypes.RECT),
        ]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetGUIThreadInfo.argtypes = (wintypes.DWORD, ctypes.POINTER(GUITHREADINFO))
    _user32.GetGUIThreadInfo.restype = wintypes.BOOL
# на других платформах структуры не определены: get_focus_context
# возвращает None без обращения к WinAPI


def get_focus_context() -> FocusContext:
    """Прочитать контекст фокуса активного окна (None — не удалось).

    Вызывается на каждое нажатие клавиши из потока LL-хука: три
    user32-вызова без межпроцессных переходов (GetForegroundWindow ->
    GetWindowThreadProcessId -> GetGUIThreadINFO) — микросекунды.
    Любая ошибка — None: подстановка решений по фокусу выключается,
    автозамена работает как раньше.
    """
    if sys.platform != "win32":
        return None
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return None
        tid = _user32.GetWindowThreadProcessId(hwnd, None)
        if not tid:
            return None
        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        if not _user32.GetGUIThreadInfo(tid, ctypes.byref(info)):
            return None
        return (
            int(info.hwndFocus or 0),
            int(info.rcCaret.left),
            int(info.rcCaret.top),
            int(info.rcCaret.bottom - info.rcCaret.top),
        )
    except Exception:  # pragma: no cover — защита потока хука от всего
        return None


def focus_matches(expected: FocusContext, current: FocusContext) -> bool:
    """Тот же контекст фокуса? None (неизвестен) — совпадение.

    Проверка перед стиранием слова отказывает только в безопасную
    сторону: неизвестный контекст (None) считается совпадением и
    ничего не блокирует, расхождение — False, замена отменяется.
    """
    if expected is None or current is None:
        return True
    return expected == current


class FocusChangeDetector:
    """Детектор смены фокуса и прыжков каретки между нажатиями клавиш.

    note(ctx) возвращает True, если с прошлого вызова контекст изменился:
    другой hwnd фокуса (переход в другое поле/окно) или каретка ушла
    дальше, чем сдвигается при наборе (клик мышью внутри поля).
    Пороги масштабируются высотой каретки — высота строки текущего
    шрифта: одно нажатие сдвигает каретку примерно на половину высоты
    строки, клик — на произвольное расстояние. При нулевой высоте
    (редактор не отдаёт каретку) распознаётся только смена поля.
    """

    #: порог по X: высота строки * 2.5 (около 5 символов набора)
    _DX_PER_HEIGHT = 2.5
    #: минимальные пороги, пока высота каретки неизвестна (в пикселях)
    _MIN_DX = 24
    _MIN_DY = 4

    def __init__(self) -> None:
        self._prev: tuple[int, int, int, int] | None = None

    def note(self, ctx: FocusContext) -> bool:
        """Зафиксировать контекст; True — он изменился с прошлого раза."""
        if ctx is None:
            # контекст недоступен: не мешаем набору, следующее успешное
            # чтение считается «первым» и не даёт ложного изменения
            self._prev = None
            return False
        prev, self._prev = self._prev, ctx
        if prev is None:
            return False
        if ctx[0] != prev[0]:
            return True  # другой контрол с фокусом (поле/окно)
        dx = abs(ctx[1] - prev[1])
        dy = abs(ctx[2] - prev[2])
        line_h = max(ctx[3], prev[3])
        dx_limit = max(int(line_h * self._DX_PER_HEIGHT), self._MIN_DX)
        dy_limit = max(line_h // 2, self._MIN_DY)
        return dx > dx_limit or dy > dy_limit
