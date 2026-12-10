"""Фоновые задачи UI: воркеры «рабочий поток → сигнал».

Общее для трея и окна настроек: тяжёлые операции (запрос к LLM)
выполняются в потоке-демоне, результат приходит в GUI-поток сигналом.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from pswitcher.runtime import Runtime


class WordAddWorker(QObject):
    """Добавление слова в словарь (отбор через LLM) в фоновом потоке."""

    finished = Signal(object)

    def __init__(self, runtime: Runtime, word: str, lang: str = "auto") -> None:
        super().__init__()
        self._runtime = runtime
        self._word = word
        self._lang = lang

    def run(self) -> None:
        result = self._runtime.add_word_to_dictionary(self._word, self._lang)
        self.finished.emit(result)


def start_daemon(target: Callable[[], None]) -> None:
    """Запустить задачу потоком-демоном (не мешает выходу приложения)."""
    threading.Thread(target=target, daemon=True).start()
