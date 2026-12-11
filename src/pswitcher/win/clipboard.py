"""Буфер обмена Windows: чтение/запись текста, снимок/восстановление, история.

Текст — CF_UNICODETEXT, изображения — CF_DIB (сырые байты; для показа в UI
они оборачиваются в BMP-заголовок через dib_to_bmp_bytes).

Исключения менеджеров паролей: по имени процесса foreground-окна
и по маркеру ExcludeClipboardContentFromMonitorProcessing.
"""

from __future__ import annotations

import ctypes
import dataclasses
import logging
import struct
import sys
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import Any, Literal

logger = logging.getLogger(__name__)

CF_UNICODETEXT = 13
CF_DIB = 8
CF_TEXT = 1
CF_OEMTEXT = 7
CF_PALETTE = 9
CF_LOCALE = 16
CF_HDROP = 15
CF_DIBV5 = 17
GMEM_MOVEABLE = 0x0002

#: форматы, которые снимок буфера сохраняет целиком и умеет вернуть:
#: Unicode-текст (спутники CF_TEXT/CF_OEMTEXT/CF_LOCALE система создаёт
#: к нему сама) и картинка CF_DIB (CF_PALETTE — сопутствующая палитра,
#: дублируется в заголовке DIB). Всё прочее — CF_HDROP (скопированные
#: файлы), CF_DIBV5, CF_BITMAP и зарегистрированные форматы приложений
#: (RTF, HTML) — восстановить нельзя: проба выделения обязана отступить,
#: не затирая чужое содержимое (#37)
_RESTORABLE_FORMATS: frozenset[int] = frozenset(
    {CF_TEXT, CF_OEMTEXT, CF_DIB, CF_PALETTE, CF_UNICODETEXT, CF_LOCALE}
)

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
    """Снимок содержимого буфера: текст и/или изображение.

    restorable=False — в буфере есть форматы, которые снимок не
    восстанавливает (файлы CF_HDROP и прочие чужие): restore обязан
    отказаться от записи, чтобы подмена не уничтожила чужое содержимое.
    """

    text: str | None
    has_text: bool
    #: сырые байты DIB (CF_DIB), если в буфере было изображение
    dib: bytes | None = None
    has_dib: bool = False
    #: True — в буфере не было форматов вне _RESTORABLE_FORMATS
    restorable: bool = True


@dataclasses.dataclass
class HistoryEntry:
    kind: ClipKind
    text: str | None = None
    #: сырые байты DIB (CF_DIB) для kind == "image"
    image_bytes: bytes | None = None
    source_process: str | None = None
    timestamp: float = dataclasses.field(default_factory=time.time)
    #: закреплённые записи не вытесняются из истории и не удаляются при clear
    pinned: bool = False

    def preview(self, max_len: int = 80) -> str:
        if self.kind == "text" and self.text is not None:
            t = self.text.replace("\n", " ").strip()
            if len(t) > max_len:
                return t[: max_len - 3] + "..."
            return t
        if self.kind == "image":
            size = dib_dimensions(self.image_bytes or b"")
            if size is not None:
                return f"[изображение {size[0]}x{size[1]}]"
            return "[изображение]"
        return "[пусто]"


def dib_dimensions(dib: bytes) -> tuple[int, int] | None:
    """(ширина, высота) из BITMAPINFOHEADER; None — байты не похожи на DIB."""
    if len(dib) < 12:
        return None
    try:
        width, height = struct.unpack_from("<ii", dib, 4)
    except struct.error:
        return None
    if width <= 0 or height == 0:
        return None
    return width, abs(height)


def dib_to_bmp_bytes(dib: bytes) -> bytes | None:
    """Обернуть DIB в BITMAPFILEHEADER (14 байт) — получается корректный BMP.

    QImage/QPixmap читают файлы BMP, но не сырой DIB из буфера обмена.
    """
    if len(dib) < 12:
        return None
    try:
        header_size = struct.unpack_from("<I", dib, 0)[0]
    except struct.error:
        return None
    if header_size < 12 or header_size > len(dib):
        return None
    file_header = struct.pack(
        "<2sIHHI", b"BM", 14 + len(dib), 0, 0, 14 + header_size
    )
    return file_header + dib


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
    _user32.EnumClipboardFormats.argtypes = (wintypes.UINT,)
    _user32.EnumClipboardFormats.restype = wintypes.UINT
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


def formats_restorable(formats: Iterable[int]) -> bool:
    """True, если все форматы снимок умеет восстанавливать (текст/картинка).

    Платформонезависимая чистая логика (покрыта тестами). Пустой набор —
    пустой буфер: восстановление пустоты доступно любому (#37).
    """
    return all(fmt in _RESTORABLE_FORMATS for fmt in formats)


def foreign_content_present() -> bool:
    """True — в буфере есть форматы вне снимка (CF_HDROP и прочие).

    Одна попытка OpenClipboard без ретраев: вызов живёт в том числе в
    потоке mouse-хука (решение о перехвате ПКМ) — задержки там недопустимы.
    Занятый буфер читается как «чужой»: лучше не взять клик, чем затереть
    чужое содержимое. Не-Windows — False (буфера нет) (#37).
    """
    if sys.platform != "win32" or _user32 is None:
        return False
    if not _user32.OpenClipboard(None):
        return True
    try:
        fmt = _user32.EnumClipboardFormats(0)
        formats: list[int] = []
        while fmt:
            formats.append(fmt)
            fmt = _user32.EnumClipboardFormats(fmt)
        return not formats_restorable(formats)
    finally:
        _user32.CloseClipboard()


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


def get_dib() -> bytes | None:
    """Прочитать изображение из буфера (CF_DIB, сырые байты) или None."""
    _require_win32()
    assert _user32 is not None and _kernel32 is not None
    if not _user32.IsClipboardFormatAvailable(CF_DIB):
        return None
    if not _open_clipboard():
        logger.warning("OpenClipboard failed (get_dib)")
        return None
    try:
        handle = _user32.GetClipboardData(CF_DIB)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            size = _kernel32.GlobalSize(handle)
            if not size:
                return None
            return ctypes.string_at(ptr, size)
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def _alloc_set(fmt: int, data: bytes) -> bool:
    """Выделить глобальную память и положить данные в уже открытый буфер.

    Вызывается только между OpenClipboard/CloseClipboard. После успешного
    SetClipboardData память принадлежит системе (free нельзя).
    """
    assert _user32 is not None and _kernel32 is not None
    if not data:
        return False
    hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
    if not hmem:
        return False
    ptr = _kernel32.GlobalLock(hmem)
    if not ptr:
        _kernel32.GlobalFree(hmem)
        return False
    ctypes.memmove(ptr, data, len(data))
    _kernel32.GlobalUnlock(hmem)
    if not _user32.SetClipboardData(fmt, hmem):
        _kernel32.GlobalFree(hmem)
        return False
    return True


def set_text(text: str) -> bool:
    """Записать Unicode-текст в буфер (очищает прежнее содержимое)."""
    _require_win32()
    assert _user32 is not None
    # UTF-16 LE + NUL
    if not _open_clipboard():
        logger.warning("OpenClipboard failed (set_text)")
        return False
    try:
        _user32.EmptyClipboard()
        return _alloc_set(CF_UNICODETEXT, (text + "\0").encode("utf-16le"))
    finally:
        _user32.CloseClipboard()


def set_dib(dib: bytes) -> bool:
    """Записать изображение (CF_DIB) в буфер."""
    _require_win32()
    assert _user32 is not None
    if not dib:
        return False
    if not _open_clipboard():
        logger.warning("OpenClipboard failed (set_dib)")
        return False
    try:
        _user32.EmptyClipboard()
        return _alloc_set(CF_DIB, dib)
    finally:
        _user32.CloseClipboard()


def snapshot() -> ClipboardSnapshot:
    """Снимок содержимого буфера: текст + изображение.

    restorable=False, когда в буфере есть форматы вне _RESTORABLE_FORMATS
    (например, скопированные файлы CF_HDROP): восстановление такой буфер
    затёрло бы — restore обязан отказаться от записи (#37).
    """
    try:
        if foreign_content_present():
            return ClipboardSnapshot(text=None, has_text=False, restorable=False)
        text = get_text()
        dib = get_dib()
        return ClipboardSnapshot(
            text=text,
            has_text=text is not None,
            dib=dib,
            has_dib=dib is not None,
        )
    except RuntimeError:
        return ClipboardSnapshot(text=None, has_text=False)


def restore(snap: ClipboardSnapshot) -> bool:
    """Восстановить текст и/или изображение из снимка.

    False — восстанавливать нечего, буфер недоступен или снимок
    нересторабельный: запись перезаписала бы чужие форматы (файлы
    CF_HDROP и прочие), которых в снимке нет (#37).
    """
    if not snap.restorable or not (snap.has_text or snap.has_dib):
        return False
    try:
        return _restore_unlocked(snap)
    except RuntimeError:
        return False


def _restore_unlocked(snap: ClipboardSnapshot) -> bool:
    """Запись снимка в буфер: платформенная часть restore (#37)."""
    _require_win32()
    assert _user32 is not None
    if not _open_clipboard():
        logger.warning("OpenClipboard failed (restore)")
        return False
    try:
        _user32.EmptyClipboard()
        ok = True
        if snap.has_dib and snap.dib:
            ok = _alloc_set(CF_DIB, snap.dib) and ok
        if snap.has_text and snap.text is not None:
            data = (snap.text + "\0").encode("utf-16le")
            ok = _alloc_set(CF_UNICODETEXT, data) and ok
        return ok
    finally:
        _user32.CloseClipboard()


@contextmanager
def temporary_text(text: str) -> Iterator[None]:
    """Подменить буфер на `text`, по выходе восстановить прежнее.

    Буфер с невосстановимым содержимым (скопированные файлы и прочие
    чужие форматы) не подменяется: подмена опустошала бы его
    EmptyClipboard-ом, а восстановление вернуло бы только текст —
    чужое содержимое терялось безвозвратно (#37).
    """
    snap = snapshot()
    try:
        if snap.restorable:
            set_text(text)
        yield
    finally:
        restore(snap)


#: кеш имён процессов по hwnd: хук клавиатуры спрашивает имя активного
#: процесса на каждом событии — без кеша это OpenProcess +
#: QueryFullProcessImageNameW на каждое нажатие в потоке LL-хука
_fg_process_cache: dict[int, tuple[int, str]] = {}
_fg_cache_lock = threading.Lock()


def _lookup_process_name(hwnd: int, pid: int) -> str | None:
    assert _user32 is not None and _kernel32 is not None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wintypes.DWORD(260)
        if not _QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return None
        path = buf.value
        return path.rsplit("\\", 1)[-1].lower()
    finally:
        _kernel32.CloseHandle(handle)


def get_foreground_process_name() -> str | None:
    """Имя exe foreground-процесса (lowercase) или None.

    Результат кешируется по hwnd: пока окно живо, имя его процесса
    не меняется (проверка pid ловит переиспользование дескриптора).
    """
    if sys.platform != "win32" or _QueryFullProcessImageNameW is None:
        return None
    assert _user32 is not None and _kernel32 is not None
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    pid_value = int(pid.value)
    if not pid_value:
        return None
    with _fg_cache_lock:
        cached = _fg_process_cache.get(hwnd)
    if cached is not None and cached[0] == pid_value:
        return cached[1]
    name = _lookup_process_name(hwnd, pid_value)
    if name is not None:
        with _fg_cache_lock:
            if len(_fg_process_cache) >= 16:
                # окна закрываются, дескрипторы переиспользуются:
                # полный сброс проще и дешевле отслеживания мёртвых hwnd
                _fg_process_cache.clear()
            _fg_process_cache[hwnd] = (pid_value, name)
    return name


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
    """История копирований: текст и изображения, поиск в UI, закрепление.

    Закреплённые записи не вытесняются при переполнении и не удаляются
    при clear() — только явным delete/toggle_pin.
    """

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
        self._entries: list[HistoryEntry] = []
        self._lock = threading.Lock()
        self._last_text: str | None = None
        self._last_image: bytes | None = None

    def record_current(self) -> HistoryEntry | None:
        """Прочитать буфер (текст или изображение) и добавить в историю."""
        if self.exclude_password_managers and is_password_manager_foreground(
            self.extra_excludes
        ):
            logger.debug("clipboard: пропуск — менеджер паролей")
            return None
        try:
            text = get_text()
        except RuntimeError:
            return None
        if text is not None:
            if text == self._last_text:
                return None
            entry = HistoryEntry(
                kind="text",
                text=text,
                source_process=get_foreground_process_name(),
            )
            self.add_entry(entry)
            return entry
        try:
            dib = get_dib()
        except RuntimeError:
            return None
        if dib is not None and dib != self._last_image:
            entry = HistoryEntry(
                kind="image",
                image_bytes=dib,
                source_process=get_foreground_process_name(),
            )
            self.add_entry(entry)
            return entry
        return None

    def add_text(self, text: str, source: str | None = None) -> HistoryEntry:
        """Явно добавить текст (без проверки foreground)."""
        entry = HistoryEntry(kind="text", text=text, source_process=source)
        self.add_entry(entry)
        return entry

    def add_entry(self, entry: HistoryEntry) -> HistoryEntry:
        """Добавить запись: наверх списка, дубль — наверх, лимит с защитой pinned."""
        with self._lock:
            if entry.kind == "text":
                self._last_text = entry.text
            elif entry.kind == "image":
                self._last_image = entry.image_bytes
            # тот же текст/картинка уже в истории — поднять наверх
            for existing in self._entries:
                if self._same_content(existing, entry):
                    self._entries.remove(existing)
                    break
            self._entries.insert(0, entry)
            self._trim()
        return entry

    @staticmethod
    def _same_content(a: HistoryEntry, b: HistoryEntry) -> bool:
        if a.kind != b.kind:
            return False
        if a.kind == "text":
            return a.text == b.text
        if a.kind == "image":
            return a.image_bytes == b.image_bytes
        return False

    def _trim(self) -> None:
        """Урезать до max_entries, вытесняя только незакреплённые (с конца)."""
        overflow = len(self._entries) - self.max_entries
        if overflow <= 0:
            return
        for index in range(len(self._entries) - 1, -1, -1):
            if overflow <= 0:
                break
            if self._entries[index].pinned:
                continue
            del self._entries[index]
            overflow -= 1

    def delete_entry(self, entry: HistoryEntry) -> bool:
        """Удалить запись (в т.ч. закреплённую — явное действие)."""
        with self._lock:
            if entry in self._entries:
                self._entries.remove(entry)
                return True
            return False

    def toggle_pin(self, entry: HistoryEntry) -> bool:
        """Переключить закрепление записи."""
        entry.pinned = not entry.pinned
        return entry.pinned

    def search(self, query: str) -> list[HistoryEntry]:
        """Фильтр по подстроке (регистронезависимо); пустой запрос — всё."""
        if not query:
            return self.entries()
        lower = query.lower()
        return [
            e
            for e in self.entries()
            if (e.text and lower in e.text.lower())
            or (e.kind == "image" and "изображение".startswith(lower))
        ]

    def entries(self) -> list[HistoryEntry]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        """Очистить историю, кроме закреплённых."""
        with self._lock:
            self._entries = [e for e in self._entries if e.pinned]
            self._last_text = None
            self._last_image = None

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
