"""Windows-слой: хук клавиатуры, SendInput, буфер обмена, DPAPI.

Тонкая обёртка над WinAPI (pywin32/ctypes) без бизнес-логики.
"""

from pswitcher.win.keyboard_hook import (
    KeyEvent,
    KeyboardHook,
    WordBuffer,
    get_foreground_layout_lang,
)

__all__ = [
    "KeyEvent",
    "KeyboardHook",
    "WordBuffer",
    "get_foreground_layout_lang",
]
