"""Буфер обмена Windows: чтение/запись текста, снимок/восстановление, история.

Текст — CF_UNICODETEXT через ctypes. Изображения в истории пока как заглушка
(метаданные), полная поддержка CF_DIB — на следующем UI-этапе.

Исключения менеджеров паролей: по имени процесса foreground-окна
и по маркеру ExcludeClipboardContentFromMonitorProcessing.
"""

from __future__ import annotations

import ctypes
import dataclasses
import logging
import sys
import threading
import time
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import Any, Literal

logger = logging.getLogger(__name__)

CF_UNICODETEXT = 13
CF_DIB = 8
GMEM_MOVEABLE = 0x0002

# имена процессов менеджеров паролей (lowercase, без .exe обязательно)
DEFAULT_PASSWORD_MANAGERS: frozenset[str] = frozenset(
    {
        "keepass",
        "keepassxc",
        "keepassxc-proxy",
        "1password",
        "1password.exe",
        "bitwarden",
        "bitwarden.exe",
        "lastpass",
        "dashlane",
        "enpass",
        "roboform",
        "passwordsafe",
        "pwsafe",
        "authenticator",
        "authy",
    }
)


ClipKind = Literal["text", "image", "empty", "other"]


@dataclasses.dataclass(frozen=True)
class ClipboardSnapshot:
    """Снимок текстового содержимого (для временной подмены)."""

    text: str | None
    has_text: bool


@dataclasses.dataclass
class HistoryEntry:
    kind: ClipKind
    text: str | None = None
    #: сырые байты изображения (опционально; пока не заполняем)
    image_bytes: bytes | None = None
    source_process: str | None = None
    timestamp: float = dataclasses.field(default_factory=time.time)

    def preview(self, max_len: int = 80) -> str:
        if self.kind == "text" and self.text is not None:
            t = self.text.replace("\n", " ").strip()
            if len(t) > max_len:
                return t[: max_len - 1] + "…"
            return t
        if self.kind == "image":
            return "[изображение]"
        return "[пусто]"


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.OpenClipboard.argtypes = (wintypes.HWND,)
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.CloseClipboard.argtypes = ()
    _user32.CloseClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.argtypes = ()
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = (wintypes.UINT,)
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.IsClipboardFormatAvailable.argtypes = (wintypes.UINT,)
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    _user32.GetForegroundWindow.argtypes = ()
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = (
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    )
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalSize.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalSize.restype = ctypes.c_size_t
    _kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL

    try:
        _kernel32.OpenProcess.argtypes = (
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        )
        _kernel32.OpenProcess.restype = wintypes.HANDLE
        _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        _kernel32.CloseHandle.restype = wintypes.BOOL
        # QueryFullProcessImageNameW (Any: прототип может отсутствовать)
        _QueryFullProcessImageNameW: Any = _kernel32.QueryFullProcessImageNameW
        _QueryFullProcessImageNameW.argtypes = (
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        )
        _QueryFullProcessImageNameW.restype = wintypes.BOOL
    except AttributeError:
        _QueryFullProcessImageNameW = None
else:
    _user32 = None
    _kernel32 = None


def _require_win32() -> None:
    if sys.platform != "win32":
        raise RuntimeError("Clipboard API доступен только на Windows")


def _open_clipboard(retries: int = 5, delay: float = 0.02) -> bool:
    assert _user32 is not None
    for _ in range(retries):
        if _user32.OpenClipboard(None):
            return True
        time.sleep(delay)
    return False


def get_text() -> str | None:
    """Прочитать Unicode-текст из буфера или None, если текста нет."""
    _require_win32()
    assert _user32 is not None and _kernel32 is not None
    if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not _open_clipboard():
        logger.warning("OpenClipboard failed (get_text)")
        return None
    try:
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            text = ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
        return text
    finally:
        _user32.CloseClipboard()


def set_text(text: str) -> bool:
    """Записать Unicode-текст в буфер (очищает прежнее содержимое)."""
    _require_win32()
    assert _user32 is not None and _kernel32 is not None
    # UTF-16 LE + NUL
    data = (text + "\0").encode("utf-16le")
    if not _open_clipboard():
        logger.warning("OpenClipboard failed (set_text)")
        return False
    try:
        _user32.EmptyClipboard()
        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        ptr = _kernel32.GlobalLock(hmem)
        if not ptr:
            _kernel32.GlobalFree(hmem)
            return False
        ctypes.memmove(ptr, data, len(data))
        _kernel32.GlobalUnlock(hmem)
        if not _user32.SetClipboardData(CF_UNICODETEXT, hmem):
            _kernel32.GlobalFree(hmem)
            return False
        # система владеет hmem после успешного SetClipboardData
        return True
    finally:
        _user32.CloseClipboard()


def snapshot() -> ClipboardSnapshot:
    """Снимок текущего текстового содержимого."""
    try:
        t = get_text()
    except RuntimeError:
        return ClipboardSnapshot(text=None, has_text=False)
    return ClipboardSnapshot(text=t, has_text=t is not None)


def restore(snap: ClipboardSnapshot) -> bool:
    """Восстановить текстовый снимок (если был текст)."""
    if not snap.has_text or snap.text is None:
        return False
    try:
        return set_text(snap.text)
    except RuntimeError:
        return False


@contextmanager
def temporary_text(text: str) -> Iterator[None]:
    """Подменить буфер на `text`, по выходе восстановить прежнее."""
    snap = snapshot()
    try:
        set_text(text)
        yield
    finally:
        restore(snap)


def get_foreground_process_name() -> str | None:
    """Имя exe foreground-процесса (lowercase) или None."""
    if sys.platform != "win32" or _QueryFullProcessImageNameW is None:
        return None
    assert _user32 is not None and _kernel32 is not None
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if not _QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        path = buf.value
        name = path.rsplit("\\", 1)[-1].lower()
        return name
    finally:
        _kernel32.CloseHandle(handle)


def is_password_manager_foreground(
    extra_excludes: Iterable[str] | None = None,
) -> bool:
    """True, если foreground — известный менеджер паролей."""
    name = get_foreground_process_name()
    if not name:
        return False
    stem = name[:-4] if name.endswith(".exe") else name
    excludes = set(DEFAULT_PASSWORD_MANAGERS)
    if extra_excludes:
        for e in extra_excludes:
            e = e.lower()
            excludes.add(e)
            if e.endswith(".exe"):
                excludes.add(e[:-4])
            else:
                excludes.add(e + ".exe")
    return name in excludes or stem in excludes


class ClipboardHistory:
    """Кольцевая история копирований (текст; image — заглушка)."""

    def __init__(
        self,
        max_entries: int = 50,
        *,
        exclude_password_managers: bool = True,
        extra_excludes: Iterable[str] | None = None,
    ) -> None:
        self.max_entries = max_entries
        self.exclude_password_managers = exclude_password_managers
        self.extra_excludes = list(extra_excludes or [])
        self._entries: deque[HistoryEntry] = deque(maxlen=max_entries)
        self._lock = threading.Lock()
        self._last_text: str | None = None

    def record_current(self) -> HistoryEntry | None:
        """Прочитать буфер и добавить в историю (с учётом исключений)."""
        if self.exclude_password_managers and is_password_manager_foreground(
            self.extra_excludes
        ):
            logger.debug("clipboard: пропуск — менеджер паролей")
            return None
        try:
            text = get_text()
        except RuntimeError:
            return None
        if text is None:
            return None
        if text == self._last_text:
            return None
        entry = HistoryEntry(
            kind="text",
            text=text,
            source_process=get_foreground_process_name(),
        )
        with self._lock:
            self._entries.appendleft(entry)
            self._last_text = text
        return entry

    def add_text(self, text: str, source: str | None = None) -> HistoryEntry:
        """Явно добавить текст (без проверки foreground)."""
        entry = HistoryEntry(kind="text", text=text, source_process=source)
        with self._lock:
            self._entries.appendleft(entry)
            self._last_text = text
        return entry

    def entries(self) -> list[HistoryEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._last_text = None

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
