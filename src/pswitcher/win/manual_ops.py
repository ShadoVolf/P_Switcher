"""Ручные операции над выделенным текстом: копировать, заменить, вставить.

Схема «конвертировать выделенное» (Shift+Pause в P_Switcher):
1. физически зажатые модификаторы отпускаются (Shift+Pause иначе даёт
   приложению Ctrl+Shift+C — копирования нет);
2. Ctrl+C — выделение уходит в буфер обмена;
3. текст читается, конвертируется (ядро);
4. результат кладётся в буфер;
5. Ctrl+V — замена выделения вставкой;
6. прежнее содержимое буфера восстанавливается, модификаторы возвращаются.

Захват выделенного идёт через Ctrl+C: в терминале это прерывает
программу — документированное ограничение (см. README).
"""

from __future__ import annotations

import logging
import time

from pswitcher.win import clipboard
from pswitcher.win.send_input import (
    VK_CONTROL,
    release_user_modifiers,
    restore_user_modifiers,
    send_combo,
)

logger = logging.getLogger(__name__)


def copy_selection(timeout_ms: int = 300, *, retries: int = 15) -> str | None:
    """Ctrl+C и чтение результата из буфера (None, если выделения нет).

    Буфер предварительно очищается (с восстановлением), чтобы различать
    «выделения нет» и «выделение совпадает с прежним содержимым буфера».
    Физически зажатые модификаторы (Shift у Shift+Pause, Alt у
    Ctrl+Alt+T) отпускаются перед Ctrl+C и возвращаются после — иначе
    приложение видит Ctrl+Shift+C/Ctrl+Alt+C и копирование не происходит.

    Буфер с невосстановимым содержимым (скопированные файлы CF_HDROP и
    прочие форматы вне текста/картинки) не трогается вовсе: прежняя
    версия опустошала его и восстанавливала только текст — файлы
    терялись, «Вставить» в Проводнике оставался неактивным (#37).
    """
    released = release_user_modifiers()
    try:
        snap = clipboard.snapshot()
        if not snap.restorable:
            logger.debug(
                "copy_selection: буфер с невосстановимым содержимым — проба пропущена"
            )
            return None
        try:
            clipboard.set_text("")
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
        finally:
            clipboard.restore(snap)
    finally:
        restore_user_modifiers(released)
    return None


def paste_text(text: str, *, restore_clipboard: bool = True) -> bool:
    """Заменить выделение: положить `text` в буфер, Ctrl+V, восстановить буфер.

    Модификаторы отпускаются и возвращаются: Ctrl+Shift+V (Shift+Pause)
    в части приложений — «вставить без форматирования» или ничего,
    Ctrl+Alt+V — «Специальная вставка».
    """
    released = release_user_modifiers()
    try:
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
    finally:
        restore_user_modifiers(released)


def send_paste() -> bool:
    """Отправить Ctrl+V без записи в буфер (содержимое уже там)."""
    send_combo(VK_CONTROL, ord("V"))
    return True
