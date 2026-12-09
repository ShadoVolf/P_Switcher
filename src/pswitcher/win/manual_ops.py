"""Ручные операции над выделенным текстом: копировать, заменить, вставить.

Схема «конвертировать выделенное» (Shift+Pause в P_Switcher):
1. Ctrl+C — выделение уходит в буфер обмена;
2. текст читается, конвертируется (ядро);
3. результат кладётся в буфер;
4. Ctrl+V — замена выделения вставкой;
5. прежнее содержимое буфера восстанавливается.

Захват выделенного идёт через Ctrl+C: в терминале это прерывает
программу — документированное ограничение (см. README).
"""

from __future__ import annotations

import logging
import time

from pswitcher.win import clipboard
from pswitcher.win.send_input import VK_CONTROL, send_combo

logger = logging.getLogger(__name__)


def copy_selection(timeout_ms: int = 300, *, retries: int = 15) -> str | None:
    """Ctrl+C и чтение результата из буфера (None, если выделения нет).

    Буфер предварительно очищается (с восстановлением), чтобы различать
    «выделения нет» и «выделение совпадает с прежним содержимым буфера».
    """
    with clipboard.temporary_text(""):
        send_combo(VK_CONTROL, ord("C"))
        deadline = time.monotonic() + timeout_ms / 1000.0
        for _ in range(retries):
            time.sleep(0.02)
            try:
                text = clipboard.get_text()
            except RuntimeError:
                return None
            if text:
                return text
            if time.monotonic() >= deadline:
                break
    return None


def paste_text(text: str, *, restore_clipboard: bool = True) -> bool:
    """Заменить выделение: положить `text` в буфер, Ctrl+V, восстановить буфер."""
    snap = clipboard.snapshot()
    try:
        if not clipboard.set_text(text):
            logger.warning("paste_text: не удалось записать в буфер")
            return False
        send_combo(VK_CONTROL, ord("V"))
        return True
    finally:
        if restore_clipboard:
            clipboard.restore(snap)


def send_paste() -> bool:
    """Отправить Ctrl+V без записи в буфер (содержимое уже там)."""
    send_combo(VK_CONTROL, ord("V"))
    return True
