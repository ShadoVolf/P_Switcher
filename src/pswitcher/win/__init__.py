"""Windows-слой: хук клавиатуры, SendInput, буфер обмена, DPAPI.

Тонкая обёртка над WinAPI (pywin32/ctypes) без бизнес-логики.
"""

from pswitcher.win.clipboard import (
    ClipboardHistory,
    ClipboardSnapshot,
    HistoryEntry,
    get_foreground_process_name,
    get_text,
    is_password_manager_foreground,
    restore,
    set_text,
    snapshot,
    temporary_text,
)
from pswitcher.win.keyboard_hook import (
    KeyEvent,
    KeyboardHook,
    WordBuffer,
    get_foreground_layout_lang,
)
from pswitcher.win.send_input import (
    INJECTED_MARKER,
    ReplacementSession,
    apply_case_pattern,
    cancel_active_replacement,
    get_active_replacement,
    replace_word,
    send_backspaces,
    send_unicode,
)

__all__ = [
    "ClipboardHistory",
    "ClipboardSnapshot",
    "HistoryEntry",
    "get_foreground_process_name",
    "get_text",
    "is_password_manager_foreground",
    "restore",
    "set_text",
    "snapshot",
    "temporary_text",
    "KeyEvent",
    "KeyboardHook",
    "WordBuffer",
    "get_foreground_layout_lang",
    "INJECTED_MARKER",
    "ReplacementSession",
    "apply_case_pattern",
    "cancel_active_replacement",
    "get_active_replacement",
    "replace_word",
    "send_backspaces",
    "send_unicode",
]
