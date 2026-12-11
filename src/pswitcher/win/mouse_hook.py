"""Низкоуровневый хук мыши (WH_MOUSE_LL): правая кнопка -> меню перевода.

Работает только на Windows (на других ОС start() поднимает RuntimeError).
Ловит нажатие правой кнопки и спрашивает решение у колбэка синхронно:
on_right_down(event) -> bool («проглотить клик?»). Решение принимается
по настройкам в памяти (режим ПКМ, сетевая политика) — это микросекунды;
проверка «есть ли выделение» (Ctrl+C, ~300 мс) остаётся за вызывающим
кодом и выполняется в фоне: LL-хук нельзя задерживать дольше пары
миллисекунд, иначе система его снимет.

Каждое уин-событие мыши (включая движения, инжектированные Dameware/RDP)
проходит через колбэк LL-хука прежде, чем попадёт в приложение, поэтому:
- ставится хук только при включённом меню ПКМ и снимается в удалённых
  сессиях (решение в Runtime.right_click_hook_state, #39);
- разбор MSLLHOOKSTRUCT выполняется только для WM_RBUTTONDOWN: остальные
  события (движения, колёсико) возвращаются в цепочку сразу (#39);
- message loop — блокирующий GetMessageW (как в keyboard_hook): прежний
  PeekMessageW + sleep(10ms) будил поток 100 раз в секунду (#39).

Проглоченный клик не доходит до приложения — нативное контекстное меню
не открывается. Если выделения не оказалось, UI переотправляет клик
синтетически (send_right_click): такие события помечены LLMHF_INJECTED
и игнорируются здесь, зацикливания нет.
"""

from __future__ import annotations

import ctypes
import dataclasses
import logging
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from typing import Any

logger = logging.getLogger(__name__)

# --- WinAPI-константы (WinUser.h) ---
WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_RBUTTONDOWN = 0x0204
HC_ACTION = 0
LLMHF_INJECTED = 0x01

VK_CONTROL = 0x11


if sys.platform == "win32":
    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("pt", wintypes.POINT),
            ("mouseData", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    # прототип используется как явный C-callback (см. keyboard_hook)
    LowLevelMouseProc: Any = ctypes.WINFUNCTYPE(
        ctypes.c_long,  # LRESULT
        ctypes.c_int,  # nCode
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
# на других платформах структуры не определены: код ниже использует их
# только после start(), который требует win32


@dataclasses.dataclass(frozen=True)
class MouseEvent:
    """Одно живое нажатие правой кнопки мыши (координаты экрана)."""

    x: int
    y: int
    #: был ли зажат Ctrl в момент клика (GetAsyncKeyState)
    ctrl: bool
    time_ms: int


class MouseHook:
    """WH_MOUSE_LL в отдельном потоке; правый клик → решение колбэка.

    Колбэк обязан быть быстрым (чтение настроек в памяти): время его
    работы — часть цепочки хука мыши. Возврат True проглатывает клик
    (нативное меню не откроется), False — клик идёт в приложение.
    """

    def __init__(
        self,
        on_right_down: Callable[[MouseEvent], bool],
        *,
        hung_timeout_ms: int = 50,
    ) -> None:
        self._on_right_down = on_right_down
        self._hung_timeout_ms = hung_timeout_ms
        self._thread: threading.Thread | None = None
        self._hook_id: int = 0
        self._proc: Any = None  # удерживаем ссылку на callback от GC
        self._stop = threading.Event()
        self._ready = threading.Event()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("MouseHook доступен только на Windows")
        if self.is_running:
            return
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run, name="mouse-hook", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(timeout=5.0):
            raise RuntimeError("не удалось установить WH_MOUSE_LL за 5 с")

    def stop(self) -> None:
        self._stop.set()
        if sys.platform == "win32" and self._hook_id:
            # разбудить GetMessage-цикл: PostThreadMessage в поток хука
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.PostThreadMessageW.argtypes = (
                wintypes.DWORD,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
            )
            user32.PostThreadMessageW.restype = wintypes.BOOL
            user32.PostThreadMessageW(
                self._thread.ident if self._thread else 0,
                WM_QUIT,
                0,
                0,
            )
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        self._hook_id = 0
        self._proc = None

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        # полные сигнатуры обязательны на x64 (см. keyboard_hook)
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.SetWindowsHookExW.argtypes = (
            ctypes.c_int,  # idHook
            LowLevelMouseProc,  # lpfn
            wintypes.HINSTANCE,  # hmod
            wintypes.DWORD,  # dwThreadId
        )
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.UnhookWindowsHookEx.argtypes = (wintypes.HHOOK,)
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.CallNextHookEx.argtypes = (
            wintypes.HHOOK,
            ctypes.c_int,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.CallNextHookEx.restype = ctypes.c_long
        user32.GetMessageW.argtypes = (
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        )
        # BOOL, но GetMessage может вернуть -1 при ошибке — знаковый тип
        user32.GetMessageW.restype = ctypes.c_ssize_t
        user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.DispatchMessageW.restype = wintypes.LPARAM
        user32.PostThreadMessageW.argtypes = (
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.PostThreadMessageW.restype = wintypes.BOOL
        user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        user32.GetAsyncKeyState.restype = ctypes.c_short

        def _proc(n_code: int, w_param: int, l_param: int) -> int:
            suppress = False
            # быстрый путь: ctypes-разбор структуры и GetAsyncKeyState —
            # только для правого клика; движения и колёсико (их всегда
            # большинство, в удалённых сессиях — пачки) сразу идут в
            # цепочку хуков (#39)
            if n_code == HC_ACTION and w_param == WM_RBUTTONDOWN:
                try:
                    suppress = self._handle(w_param, l_param, user32)
                except Exception:
                    logger.exception("ошибка в обработчике mouse-хука")
            if suppress:
                return 1  # проглотить: нативное меню не откроется
            return int(
                user32.CallNextHookEx(self._hook_id, n_code, w_param, l_param)
            )

        self._proc = LowLevelMouseProc(_proc)  # anti-GC
        self._hook_id = user32.SetWindowsHookExW(
            WH_MOUSE_LL,
            self._proc,
            kernel32.GetModuleHandleW(None),
            0,
        )
        if not self._hook_id:
            err = ctypes.get_last_error()
            logger.error(
                "SetWindowsHookExW(WH_MOUSE_LL) failed: %s (%s)",
                err,
                ctypes.FormatError(err).strip() if err else "нет данных",
            )
            self._ready.set()
            return
        self._ready.set()
        logger.info("WH_MOUSE_LL установлен (id=%s)", self._hook_id)

        # message loop — обязателен для LL-хука. GetMessage блокируется
        # до события: поток не просыпается без событий. Прежний вариант
        # PeekMessageW + sleep(10ms) будил поток 100 раз в секунду и
        # добавлял до 10 мс к доставке каждого уин-события мыши
        # (заметно в удалённых сессиях) — #39. stop() посылает
        # WM_QUIT в этот поток — блокировка прерывается.
        msg = wintypes.MSG()
        while not self._stop.is_set():
            result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result <= 0:  # 0 — WM_QUIT, -1 — ошибка очереди сообщений
                if result < 0:
                    logger.error("GetMessageW failed: %s", ctypes.get_last_error())
                break
            if msg.message == WM_QUIT:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        if self._hook_id:
            user32.UnhookWindowsHookEx(self._hook_id)
            logger.info("WH_MOUSE_LL снят")
            self._hook_id = 0

    def _handle(self, w_param: int, l_param: int, user32: Any) -> bool:
        """Живое нажатие ПКМ? Спросить решение у колбэка (True — проглотить)."""
        ms = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
        if ms.flags & LLMHF_INJECTED:
            return False  # синтетика (в т.ч. наш повторный клик) — игнор
        if w_param != WM_RBUTTONDOWN:
            return False
        ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        event = MouseEvent(
            x=int(ms.pt.x),
            y=int(ms.pt.y),
            ctrl=ctrl,
            time_ms=int(ms.time),
        )
        start = time.perf_counter()
        try:
            return bool(self._on_right_down(event))
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000
            if elapsed_ms > self._hung_timeout_ms:
                logger.warning(
                    "обработчик mouse-хука занял %.0f ms (лимит %s)",
                    elapsed_ms,
                    self._hung_timeout_ms,
                )
