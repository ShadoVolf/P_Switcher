"""Низкоуровневый хук клавиатуры (WH_KEYBOARD_LL) и буфер набранного слова.

Работает только на Windows. На других платформах импорт безопасен, но
start() поднимает RuntimeError.

Архитектура:
- KeyboardHook крутит message loop в отдельном потоке;
- WordBuffer накапливает физические VK/scan (и посимвольный признак
  верхнего регистра: Shift/Caps) и отдаёт «слово» по разделителю;
- активная раскладка читается через GetKeyboardLayout (foreground thread);
- на каждом keydown читается контекст фокуса (win/focus): смена поля
  или прыжок каретки кликом мыши сбрасывает буфер — слово «до клика»
  не должно стираться в новом месте (#38).

Callback on_event возвращает True, когда событие нужно проглотить
(не доставлять приложению) — так автозамена съедает пробел-инициатор,
чтобы исключить гонку «исходный пробел vs инжектированные Backspace».
Вместе со словом колбэк получает WordChunk (VK + регистр каждой буквы:
без него автозамена печатала замену в нижнем регистре, стирая
набранные заглавные) и контекст фокуса (FocusContext): Runtime по нему
сбрасывает «последнее слово» для Pause/AI (#38).
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import logging
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from typing import Any, Literal

from pswitcher.win.focus import (
    FocusChangeDetector,
    FocusContext,
    get_focus_context,
)

logger = logging.getLogger(__name__)

#: отмена активной замены при живом вводе — один импорт на модуль вместо
#: importlib-поиска sys.modules на каждое нажатие в потоке хука
_cancel_active_replacement: Callable[[], None] | None
try:
    from pswitcher.win.send_input import (
        cancel_active_replacement as _cancel_hook,
    )

    _cancel_active_replacement = _cancel_hook
except Exception:  # pragma: no cover — send_input недоступен (нестандартные сборки)
    _cancel_active_replacement = None

# --- WinAPI constants (локальные, без зависимости от win32con при импорте) ---
WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
HC_ACTION = 0
LLKHF_INJECTED = 0x10
LLKHF_EXTENDED = 0x01
LLKHF_UP = 0x80

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_DELETE = 0x2E
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1

#: Shift-клавиши: буква при зажатом Shift — заглавная
_SHIFT_KEYS: frozenset[int] = frozenset({VK_SHIFT, VK_LSHIFT, VK_RSHIFT})
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_PACKET = 0xE7  # unicode via SendInput
VK_PAUSE = 0x13  # завершает слово: конвертация последнего слова по хоткею

# разделители слова (VK)
_WORD_BREAKERS: frozenset[int] = frozenset(
    {
        VK_SPACE,
        VK_RETURN,
        VK_TAB,
        VK_ESCAPE,
        VK_PAUSE,
        # пунктуация как VK часто совпадает с OEM; пробел/enter достаточно
        # для автозамены по пробелу; остальное сбросит буфер через is_printable
    }
)

# модификаторы — не попадают в буфер слова
_MODIFIERS: frozenset[int] = frozenset(
    {
        VK_SHIFT,
        VK_CONTROL,
        VK_MENU,
        VK_LSHIFT,
        VK_RSHIFT,
        VK_LCONTROL,
        VK_RCONTROL,
        VK_LMENU,
        VK_RMENU,
        VK_CAPITAL,
    }
)


if sys.platform == "win32":
    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    # прототип используется как декоратор C-callback; помечаем Any,
    # чтобы mypy не ругался на нестандартный декоратор
    LowLevelKeyboardProc: Any = ctypes.WINFUNCTYPE(
        ctypes.c_long,  # LRESULT
        ctypes.c_int,  # nCode
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
# на других платформах структуры не определены: весь код ниже по цепочке
# использует их только после успешного start(), который требует win32


EventKind = Literal["down", "up"]


@dataclasses.dataclass(frozen=True)
class KeyEvent:
    """Одно событие с хука (без символа — только физика)."""

    kind: EventKind
    vk: int
    scan: int
    injected: bool
    extended: bool
    time_ms: int


@dataclasses.dataclass(frozen=True)
class WordChunk:
    """Слово, отданное буфером по разделителю.

    vks — физические VK слова; uppers — посимвольный признак верхнего
    регистра (Shift и/или Caps на момент нажатия, длина = len(vks)).
    Без uppers автозамена видела слово в нижнем регистре и печатала
    замену строчными буквами: набранные заглавные стирались (#42).
    """

    vks: list[int]
    uppers: list[bool]


@dataclasses.dataclass
class WordBuffer:
    """Буфер набранного слова по физическим VK.

    Хранит последовательность VK printable-клавиш до разделителя и
    параллельный признак верхнего регистра на каждый VK (Shift/Caps на
    момент нажатия). Не знает про раскладку — символ получается
    снаружи через layout-карту.
    """

    max_len: int = 64
    _vks: list[int] = dataclasses.field(default_factory=list, init=False)
    _uppers: list[bool] = dataclasses.field(default_factory=list, init=False)
    _last_activity: float = dataclasses.field(default_factory=time.monotonic, init=False)

    def push(self, vk: int, *, upper: bool = False) -> None:
        """Добавить VK в буфер (Backspace стирает последний).

        upper — был ли Shift/Caps на момент нажатия: регистр
        запоминается вместе с VK, у заменяющего текста он один шанс
        восстановиться (#42).
        """
        self._last_activity = time.monotonic()
        if vk == VK_BACK:
            if self._vks:
                self._vks.pop()
                self._uppers.pop()
            return
        if vk in _MODIFIERS or vk in _WORD_BREAKERS:
            return
        if not _is_printable_vk(vk):
            # стрелки, F-клавиши и т.п. — сброс (пользователь ушёл из слова)
            self.clear()
            return
        if len(self._vks) >= self.max_len:
            self._vks.pop(0)
            self._uppers.pop(0)
        self._vks.append(vk)
        self._uppers.append(upper)

    def on_breaker(self) -> WordChunk:
        """Разделитель: вернуть накопленное слово (VK + регистр) и очистить буфер."""
        word = WordChunk(vks=list(self._vks), uppers=list(self._uppers))
        self.clear()
        return word

    def clear(self) -> None:
        self._vks.clear()
        self._uppers.clear()
        self._last_activity = time.monotonic()

    @property
    def vks(self) -> list[int]:
        return list(self._vks)

    @property
    def uppers(self) -> list[bool]:
        return list(self._uppers)

    @property
    def length(self) -> int:
        return len(self._vks)

    def idle_seconds(self) -> float:
        return time.monotonic() - self._last_activity


def _caps_lock_on() -> bool:
    """Включён ли CapsLock (системный тумблер, глобальное состояние).

    Верхний регистр буквы = Shift XOR Caps. В потоке LL-хука состояние
    нажатий читается из своего _mods_down (клавиши-модификаторы идут
    через хук и там же снимаются), а тумблер Caps отдельно: он
    переключается без удержания, и его бит toggle — глобальный.
    Не-Windows и любые сбои API — False: регистр просто не помечается.
    """
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetKeyState(VK_CAPITAL) & 1)
    except Exception:  # pragma: no cover — только без user32 (нестандартные сборки)
        return False


def _is_printable_vk(vk: int) -> bool:
    """Грубая эвристика: буквы/цифры/OEM-символы (без стрелок и F-клавиш)."""
    return (
        0x30 <= vk <= 0x5A  # 0-9 A-Z
        or 0xBA <= vk <= 0xC0  # OEM 1-7, comma, period...
        or 0xDB <= vk <= 0xDF  # OEM 4-6, 8
        or 0xE2 <= vk <= 0xE4  # OEM 102 etc.
    )


def get_foreground_layout_lang() -> Literal["en", "ru"] | None:
    """Определить язык раскладки активного окна (en/ru) или None.

    LANGID: младшие 10 бит HKL. 0x0409 = en-US, 0x0419 = ru-RU.
    """
    if sys.platform != "win32":
        return None
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    tid = user32.GetWindowThreadProcessId(hwnd, None)
    hkl = user32.GetKeyboardLayout(tid)
    lang_id = hkl & 0xFFFF
    if lang_id == 0x0409:
        return "en"
    if lang_id == 0x0419:
        return "ru"
    # другие раскладки пока не поддерживаем явно
    return None


# модификаторы, с которыми клавиша — команда (Ctrl+C, Ctrl+Alt+L), а не буква слова
_CTRL_ALT_MODS: frozenset[int] = frozenset(
    {
        VK_CONTROL,
        VK_LCONTROL,
        VK_RCONTROL,
        VK_MENU,
        VK_LMENU,
        VK_RMENU,
    }
)


class SpaceSwallowTracker:
    """Логика проглатывания пробела-инициатора автозамены.

    Платформонезависимая (покрыта тестами): keydown пробела, запустивший
    автозамену, проглатывается вместе с парным keyup — приложению не нужны
    ни сам пробел (иначе он гоняется с инжектированными Backspace),
    ни «сиротский» WM_KEYUP без WM_KEYDOWN.
    """

    def __init__(self) -> None:
        self._await_space_up = False

    def decide(self, kind: EventKind, vk: int, requested: bool) -> bool:
        """Проглотить ли событие: запрошено хуком (requested) или это
        keyup пробела, чей keydown уже был проглочен.

        Пока ждём парный keyup, проглатываются и autorepeat-keydown
        удержанного пробела: приложение не должно получить повторы
        «съеденного» нажатия, а то, что видело keydown без первого
        нажатия и без keyup, ломает вводу состояние (клавиша «залипла»).
        Потерянный keyup (перевешивание хука системой) самолечится
        первым же следующим пробелом: его keyup закроет ожидание.
        """
        if vk != VK_SPACE:
            return requested
        if self._await_space_up:
            if kind == "up":
                self._await_space_up = False
            return True
        if requested and kind == "down":
            self._await_space_up = True
        return requested


class KeyboardHook:
    """WH_KEYBOARD_LL в отдельном потоке + WordBuffer.

    callback(event, word_vks | None, focus_ctx) -> bool:
      - на каждый down/up вызывается с event;
      - если на down сработал разделитель слова, word — WordChunk:
        VK слова (без самого разделителя) и регистр каждой буквы;
      - focus_ctx — контекст фокуса на keydown (FocusContext, None на
        keyup и при недоступном WinAPI): смена поля/прыжок каретки
        сбрасывают буфер ДО разделителя (#38);
      - возврат True проглатывает событие (приложение его не получит).
    """

    def __init__(
        self,
        on_event: Callable[[KeyEvent, WordChunk | None, FocusContext], bool]
        | None = None,
        *,
        ignore_injected: bool = True,
        hung_timeout_ms: int = 50,
        caps_query: Callable[[], bool] | None = None,
    ) -> None:
        self._on_event = on_event
        self._ignore_injected = ignore_injected
        self._hung_timeout_ms = hung_timeout_ms
        #: источник состояния Caps (подменяется в тестах)
        self._caps_query = caps_query if caps_query is not None else _caps_lock_on
        self._buffer = WordBuffer()
        #: сброс слова по смене фокуса/каретки (клики мышью между полями)
        self._focus = FocusChangeDetector()
        self._thread: threading.Thread | None = None
        self._hook_id: int = 0
        self._proc: Any = None  # удерживаем ссылку на callback от GC
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._mods_down: set[int] = set()
        self._swallow = SpaceSwallowTracker()

    @property
    def buffer(self) -> WordBuffer:
        return self._buffer

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("KeyboardHook доступен только на Windows")
        if self.is_running:
            return
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="kb-hook", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout=5.0):
            raise RuntimeError("не удалось установить WH_KEYBOARD_LL за 5 с")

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
        # локальные WinDLL с use_last_error: GetLastError не затирается
        # промежуточными вызовами ctypes (иначе код ошибки бессмыслен)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        # Полные сигнатуры обязательны на x64: без restype HMODULE
        # усекается до 32 бит, SetWindowsHookExW получает мусорный hMod
        # и отвечает ERROR_MOD_NOT_FOUND (126).
        kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.SetWindowsHookExW.argtypes = (
            ctypes.c_int,  # idHook
            LowLevelKeyboardProc,  # lpfn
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
        user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.TranslateMessage.restype = wintypes.BOOL
        user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
        user32.DispatchMessageW.restype = ctypes.c_ssize_t  # LRESULT (64 бит)
        user32.PostThreadMessageW.argtypes = (
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        user32.PostThreadMessageW.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = (
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        )
        # BOOL, но GetMessage может вернуть -1 при ошибке — знаковый тип
        user32.GetMessageW.restype = ctypes.c_ssize_t

        def _proc(n_code: int, w_param: int, l_param: int) -> int:
            swallow = False
            if n_code == HC_ACTION:
                try:
                    swallow = self._handle(w_param, l_param)
                except Exception:
                    logger.exception("ошибка в обработчике хука")
            if swallow:
                # событие не доходит до приложения (автозамена съедает
                # пробел-инициатор, чтобы не гоняться с инжектированными
                # Backspace; аналогично return 1 в mouse-хуке для ПКМ)
                return 1
            return int(
                user32.CallNextHookEx(self._hook_id, n_code, w_param, l_param)
            )

        # ctypes-прототип вызывается явно (а не как декоратор):
        # mypy считает Any-декоратор untyped; явный вызов — то же самое
        self._proc = LowLevelKeyboardProc(_proc)  # anti-GC
        self._hook_id = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL,
            self._proc,
            kernel32.GetModuleHandleW(None),
            0,
        )
        if not self._hook_id:
            err = ctypes.get_last_error()
            logger.error(
                "SetWindowsHookExW failed: %s (%s)",
                err,
                ctypes.FormatError(err).strip() if err else "нет данных",
            )
            self._ready.set()
            return
        self._ready.set()
        logger.info("WH_KEYBOARD_LL установлен (id=%s)", self._hook_id)

        # message loop — обязателен для LL-хука. GetMessage блокируется
        # до события: клавиши доставляются без добавленной задержки.
        # Прежний вариант PeekMessageW + sleep(10ms) опрашивал очередь и
        # добавлял до 10 мс к доставке каждой клавиши (ввод не доходит
        # до приложений, пока колбэк LL-хука не отработал) — на живом
        # наборе это ощущается как подлагивание/зависание редактора.
        # stop() посылает WM_QUIT в этот поток — блокировка прерывается.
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
            logger.info("WH_KEYBOARD_LL снят")
            self._hook_id = 0

    def _handle(self, w_param: int, l_param: int) -> bool:
        """Разобрать событие; возврат True — проглотить (не отдавать приложению)."""
        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        injected = bool(kb.flags & LLKHF_INJECTED)
        if self._ignore_injected and injected:
            return False

        kind: EventKind = "up" if w_param in (WM_KEYUP, WM_SYSKEYUP) else "down"
        event = KeyEvent(
            kind=kind,
            vk=int(kb.vkCode),
            scan=int(kb.scanCode),
            injected=injected,
            extended=bool(kb.flags & LLKHF_EXTENDED),
            time_ms=int(kb.time),
        )

        # если идёт автозамена — любое живое нажатие отменяет её
        # (инжектированные события сюда не доходят — выходят раньше;
        # проверка not injected — на случай ignore_injected=False)
        if (
            kind == "down"
            and not injected
            and _cancel_active_replacement is not None
        ):
            with contextlib.suppress(Exception):
                _cancel_active_replacement()

        focus_ctx: FocusContext = None
        if kind == "down":
            # контекст фокуса читается только на keydown: между нажатиями
            # виден и клик, и переход в другое поле; keyup парный —
            # положение фокуса не меняет и детектору не сообщается
            with contextlib.suppress(Exception):
                focus_ctx = get_focus_context()

        word = self._feed_buffer(kind, event.vk, focus_ctx)

        requested = False
        if self._on_event is not None:
            # не блокируем цепочку хуков дольше hung_timeout
            start = time.perf_counter()
            try:
                requested = bool(self._on_event(event, word, focus_ctx))
            finally:
                elapsed_ms = (time.perf_counter() - start) * 1000
                if elapsed_ms > self._hung_timeout_ms:
                    logger.warning(
                        "обработчик хука занял %.0f ms (лимит %s)",
                        elapsed_ms,
                        self._hung_timeout_ms,
                    )
        return self._swallow.decide(kind, event.vk, requested)

    def _feed_buffer(
        self, kind: EventKind, vk: int, focus_ctx: FocusContext = None
    ) -> WordChunk | None:
        """Провести событие через буфер слова; вернуть слово по разделителю.

        Выделено из _handle: логика платформонезависима и покрыта тестами.
        Ctrl/Alt-сочетания (Ctrl+C, Ctrl+Alt+L) — команды: буфер сбрасывается,
        символ в слово не попадает. Shift не мешает набору (заглавные), а
        помечает букву верхним регистром в WordChunk (Shift XOR Caps, #42).

        focus_ctx — контекст фокуса на keydown: между нажатиями сменилось
        поле или каретка прыгнула кликом — буфер сбрасывается ДО события,
        иначе автозамена стирала бы в новом месте слово, набранное
        в старом (Outlook 2016: «Кому» -> «Тема» -> тело письма, #38).
        """
        word: WordChunk | None = None
        if kind == "down":
            with self._lock:
                if self._focus.note(focus_ctx):
                    self._buffer.clear()
                if vk in _MODIFIERS:
                    self._mods_down.add(vk)
                elif vk in _WORD_BREAKERS:
                    chunk = self._buffer.on_breaker()
                    word = chunk if chunk.vks else None
                elif self._mods_down & _CTRL_ALT_MODS:
                    self._buffer.clear()
                else:
                    # регистр буквы: Shift XOR Caps на момент нажатия.
                    # Shift берём из своего трекинга down/up модификаторов,
                    # тумблер Caps — из системного состояния (в тестах
                    # подменяется caps_query) — иначе автозамена видела
                    # только строчные буквы и стирала заглавные (#42)
                    upper = bool(self._mods_down & _SHIFT_KEYS) != self._caps_query()
                    self._buffer.push(vk, upper=upper)
        else:
            with self._lock:
                self._mods_down.discard(vk)
        return word
