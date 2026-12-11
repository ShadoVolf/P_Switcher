"""Эмуляция ввода через SendInput: Backspace и печать Unicode.

Используется для автозамены слова: стереть N символов, напечатать
исправленный текст. Все события помечаются dwExtraInfo = INJECTED_MARKER,
чтобы KeyboardHook мог их игнорировать (LLKHF_INJECTED тоже ставится
системой, но маркер — дополнительная страховка).

На non-Windows модуль импортируется, но send_* поднимают RuntimeError.
"""

from __future__ import annotations

import ctypes
import dataclasses
import logging
import sys
import threading
import time

from pswitcher.win.focus import FocusContext, focus_matches, get_focus_context

logger = logging.getLogger(__name__)

# --- constants ---
INPUT_KEYBOARD = 1
INPUT_MOUSE = 0
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_EXTENDEDKEY = 0x0001
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010

VK_BACK = 0x08
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_CAPITAL = 0x14
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C

#: модификаторы, которые могут быть зажаты физически во время
#: синтетических Ctrl+C/Ctrl+V (Shift+Pause: приложение получило бы
#: Ctrl+Shift+C вместо Ctrl+C — копирование не происходит)
USER_MODIFIER_VKS: tuple[int, ...] = (
    VK_SHIFT,
    VK_LSHIFT,
    VK_RSHIFT,
    VK_CONTROL,
    VK_LCONTROL,
    VK_RCONTROL,
    VK_MENU,
    VK_LMENU,
    VK_RMENU,
    VK_LWIN,
    VK_RWIN,
)

#: маркер в dwExtraInfo наших синтетических событий
INJECTED_MARKER = 0x50535748  # 'PSWH'

ULONG_PTR = ctypes.c_size_t


if sys.platform == "win32":
    from ctypes import wintypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        )

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = (
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        )

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = (
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        )

    class _INPUTUNION(ctypes.Union):
        _fields_ = (
            ("ki", KEYBDINPUT),
            ("mi", MOUSEINPUT),
            ("hi", HARDWAREINPUT),
        )

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = (
            ("type", wintypes.DWORD),
            ("u", _INPUTUNION),
        )

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _SendInput = _user32.SendInput
    _SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    _SendInput.restype = wintypes.UINT
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short
# на других платформах структуры не определены: _send() сначала требует win32


def _require_win32() -> None:
    if sys.platform != "win32":
        raise RuntimeError("SendInput доступен только на Windows")


def _kb_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(
        wVk=vk,
        wScan=scan,
        dwFlags=flags,
        time=0,
        dwExtraInfo=INJECTED_MARKER,
    )
    return inp


def _mouse_input(flags: int) -> INPUT:
    """Одно событие мыши (dx/dy игнорируются — абсолютная позиция не задаётся,
    MOUSEEVENTF_RIGHTDOWN/UP идут в текущей позиции курсора)."""
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(
        dx=0,
        dy=0,
        mouseData=0,
        dwFlags=flags,
        time=0,
        dwExtraInfo=INJECTED_MARKER,
    )
    return inp


def _send(inputs: list[INPUT]) -> int:
    _require_win32()
    n = len(inputs)
    if n == 0:
        return 0
    arr = (INPUT * n)(*inputs)
    sent = _SendInput(n, arr, ctypes.sizeof(INPUT))
    if sent != n:
        err = ctypes.get_last_error()
        logger.warning("SendInput: отправлено %s/%s, GetLastError=%s", sent, n, err)
    return int(sent)


def send_backspaces(count: int) -> int:
    """Отправить `count` нажатий Backspace. Возвращает число отправленных INPUT."""
    if count <= 0:
        return 0
    events: list[INPUT] = []
    for _ in range(count):
        events.append(_kb_input(vk=VK_BACK, flags=0))
        events.append(_kb_input(vk=VK_BACK, flags=KEYEVENTF_KEYUP))
    return _send(events)


def send_unicode(text: str) -> int:
    """Напечатать Unicode-строку через KEYEVENTF_UNICODE (UTF-16 code units)."""
    if not text:
        return 0
    events: list[INPUT] = []
    # UTF-16 LE code units (surrogate pairs для вне-BMP символов)
    import array

    for code in array.array("H", text.encode("utf-16le")):
        events.append(_kb_input(vk=0, scan=code, flags=KEYEVENTF_UNICODE))
        events.append(
            _kb_input(vk=0, scan=code, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
        )
    return _send(events)


def send_vk(vk: int, *, up: bool = False, extended: bool = False) -> int:
    """Одно нажатие/отпускание VK."""
    flags = KEYEVENTF_KEYUP if up else 0
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    return _send([_kb_input(vk=vk, flags=flags)])


def send_combo(*vks: int) -> int:
    """Нажать сочетание: все VK вниз по порядку, вверх — в обратном.

    Пример: send_combo(VK_CONTROL, ord('C')) — Ctrl+C.
    """
    if not vks:
        return 0
    events: list[INPUT] = [_kb_input(vk=vk) for vk in vks]
    for vk in reversed(vks):
        events.append(_kb_input(vk=vk, flags=KEYEVENTF_KEYUP))
    return _send(events)


def _modifier_physically_down(vk: int) -> bool:
    """Клавиша зажата физически прямо сейчас (GetAsyncKeyState, старший бит)."""
    _require_win32()
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def release_user_modifiers() -> list[int]:
    """Отпустить физически зажатые модификаторы; вернуть список отпущенных.

    Синтетические Ctrl+C/Ctrl+V обязаны уходить без пользовательских
    модификаторов: Shift+Pause при зажатом Shift даёт приложению
    Ctrl+Shift+C (в браузерах — DevTools, копирования нет), Ctrl+Alt+T —
    Ctrl+Alt+V («Специальная вставка» в Word). Отпущенные события —
    инжектированные (наш хук их игнорирует), восстановление — в
    restore_user_modifiers.
    """
    if sys.platform != "win32":
        return []
    released: list[int] = []
    for vk in USER_MODIFIER_VKS:
        if _modifier_physically_down(vk):
            send_vk(vk, up=True, extended=vk in (VK_LWIN, VK_RWIN))
            released.append(vk)
    if released:
        logger.debug("release_user_modifiers: отпущено %d модификаторов", len(released))
    return released


def restore_user_modifiers(released: list[int]) -> None:
    """Вернуть отпущенные release_user_modifiers модификаторы.

    Возвращаются только те, что всё ещё зажаты физически: если пользователь
    успел отпустить Shift во время копирования, синтетический Shift-down
    не отправляется — иначе модификатор «залип» бы до следующего нажатия.
    """
    if sys.platform != "win32" or not released:
        return
    for vk in released:
        if _modifier_physically_down(vk):
            send_vk(vk, extended=vk in (VK_LWIN, VK_RWIN))


def send_right_click() -> int:
    """Синтетический клик правой кнопкой в текущей позиции курсора.

    Помечен INJECTED_MARKER: mouse-хук его игнорирует (не зацикливается).
    Нужен, когда меню перевода по ПКМ отменено (выделения не оказалось):
    повторная отправка клика открывает нативное меню приложения.
    """
    _require_win32()
    events = [
        _mouse_input(MOUSEEVENTF_RIGHTDOWN),
        _mouse_input(MOUSEEVENTF_RIGHTUP),
    ]
    return _send(events)


@dataclasses.dataclass
class ReplacementSession:
    """Сессия замены слова с возможностью отмены.

    Пока идёт замена (backspaces + type), любые «живые» (не injected) события
    клавиатуры выставляют cancelled=True. Вызывающий код проверяет флаг
    перед/после печати.
    """

    expected_len: int
    replacement: str
    cancelled: bool = False
    _lock: threading.Lock = dataclasses.field(default_factory=threading.Lock, repr=False)

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True

    def is_cancelled(self) -> bool:
        with self._lock:
            return self.cancelled


# глобальная активная сессия — хук может вызвать cancel_active_replacement()
_active: ReplacementSession | None = None
_active_lock = threading.Lock()

#: серийный замок замен: LLM-замена (фоновый поток) и замена по пробелу
#: не должны вперемешку отправлять SendInput в input-поток — иначе в
#: очереди ввода перемешиваются Backspace двух разных слов
_replace_lock = threading.Lock()


def get_active_replacement() -> ReplacementSession | None:
    with _active_lock:
        return _active


def cancel_active_replacement() -> None:
    """Вызвать из хука при реальном вводе пользователя во время замены."""
    with _active_lock:
        if _active is not None:
            _active.cancel()


def replace_word(
    char_count: int,
    new_text: str,
    *,
    delay_ms: float = 0,
    expected_focus: FocusContext = None,
) -> bool:
    """Стереть `char_count` символов и напечатать `new_text`.

    Возвращает True, если замена дошла до конца без отмены.
    delay_ms — пауза между backspace-блоком и печатью (обычно 0).
    expected_focus — контекст фокуса в момент триггера (пробел/
    хоткей): перед стиранием проверяется, что фокус и каретка
    не ушли (клик мышью в другое поле между триггером и фоновым
    исполнением — иначе Backspace стирали бы чужой текст, #38).
    None — проверка выключена (контекст недоступен).

    Выполняется в фоновом потоке (никогда — в колбэке LL-хука):
    SendInput из потока хука блокирует ввод всей системы, пока
    инжектированные события не пройдут цепочку хуков, включая наш же
    занятый колбэк. Параллельные замены сериализуются (_replace_lock).

    Отмена (живой ввод пользователя) проверяется ДО отправки Backspace:
    сессия, пережившая очередь _replace_lock уже отменённой, обязана
    уйти молча — иначе она стирала свежий ввод пользователя (#36).
    Новая сессия вытесняет предыдущую: её отменяет, чтобы «призрак»
    не продолжал печатать своё слово поверх чужого.
    """
    global _active
    session = ReplacementSession(expected_len=char_count, replacement=new_text)
    with _active_lock:
        if _active is not None and _active is not session:
            _active.cancel()  # вытеснена: слово уже неактуально
        _active = session
    try:
        with _replace_lock:
            if session.is_cancelled():
                logger.info("замена отменена до стирания (пользователь печатает)")
                return False
            if not focus_matches(expected_focus, get_focus_context()):
                # между триггером и стиранием пользователь увёл фокус
                # (клик в другое поле/окно, редактор перерисовал каретку):
                # Backspace попали бы в новое место — слово остаётся
                # как набрано, замена молча отменяется (#38)
                logger.info(
                    "замена отменена: фокус ушёл после триггера "
                    "(%d символов не стёрты)",
                    char_count,
                )
                return False
            if char_count > 0:
                send_backspaces(char_count)
            if session.is_cancelled():
                logger.info("замена отменена после backspace")
                return False
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)
            if session.is_cancelled():
                return False
            send_unicode(new_text)
            return not session.is_cancelled()
    finally:
        with _active_lock:
            if _active is session:
                _active = None


def apply_case_pattern(source: str, target: str) -> str:
    """Перенести регистр с source на target (посимвольно, насколько возможно).

    Если source целиком UPPER / lower / Title — применяем тот же режим.
    Иначе — посимвольное сопоставление.
    """
    if not source or not target:
        return target
    if source.isupper():
        return target.upper()
    if source.islower():
        return target.lower()
    # title-like: первая буква upper
    if source[0].isupper() and source[1:].islower():
        return target[:1].upper() + target[1:].lower()
    # посимвольно
    out: list[str] = []
    for i, ch in enumerate(target):
        if i < len(source):
            out.append(ch.upper() if source[i].isupper() else ch.lower())
        else:
            out.append(ch)
    return "".join(out)
