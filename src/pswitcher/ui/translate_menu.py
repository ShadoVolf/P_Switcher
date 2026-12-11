"""Меню перевода по правой кнопке мыши (у курсора).

Схема: WH_MOUSE_LL ловит нажатие ПКМ и спрашивает решение у
Runtime (should_take_right_click — чтение настроек, микросекунды):
режим «любая ПКМ» или «Ctrl+ПКМ» + настроенный AI + незанятый UI.
Если клик перехвачен, нативное контекстное меню приложения не
открывается, а у курсора показывается меню перевода:

* «Перевести (авто)» / «…на английский» / «…на русский» — перевод
  выделенного текста активным AI-подключением, перевод заменяет
  выделение (та же схема, что Ctrl+Alt+T);
* «AI-коррекция» — проверка орфографии выделенного (как Ctrl+Shift+F);
* «Системное меню» — вернуть нативное меню: приложение получает
  синтетический ПКМ (send_right_click).

Проверка «есть ли выделение» (Ctrl+C, до ~300 мс) выполняется в
фоновом потоке уже после перехвата: если выделения нет, клик
переотправляется и нативное меню открывается как обычно. На Windows
всё работает через WinAPI-хук; should_take_right_click вынесен в
Runtime, чтобы тестироваться без GUI.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QWidget

from pswitcher.runtime import Runtime
from pswitcher.ui.workers import start_daemon

logger = logging.getLogger(__name__)

#: пункты перевода: (код направления, подпись)
_TARGET_ITEMS: tuple[tuple[str, str], ...] = (
    ("auto", "Перевести (авто)"),
    ("en", "Перевести на английский"),
    ("ru", "Перевести на русский"),
)


class TranslateMenuController(QObject):
    """Мост «поток mouse-хука → GUI-поток»: меню перевода у курсора.

    Хук глотает правый клик, когда Runtime разрешает (настройка +
    AI-профиль); контроллер в фоне проверяет выделение и по сигналу
    открывает меню в точке клика. Пункты меню вызывают те же методы
    Runtime, что и горячие клавиши (сетевой запрос — в фоне).
    """

    #: запрос на показ меню: x, y экрана (эмитится из фонового потока,
    #: сигнал уводит исполнение в GUI-поток)
    _show_requested = Signal(int, int)

    def __init__(self, runtime: Runtime, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._menu: QMenu | None = None
        self._show_requested.connect(self._show_menu)

    # --- вход из потока mouse-хука ---

    def on_right_down(self, x: int, y: int, ctrl: bool) -> bool:
        """Решение для mouse-хука: перехватить клик (True = проглотить).

        Вызывается синхронно в потоке хука: только чтение настроек
        из памяти, никакого GUI и никакого буфера обмена. Сам клик
        уже проверяет Runtime.should_take_right_click в GUI-настройках;
        здесь остаётся запомнить точку и запустить фоновую проверку
        выделения.
        """
        if not self._runtime.should_take_right_click(ctrl):
            return False
        start_daemon(lambda: self._check_selection(x, y))
        return True

    # --- фоновая проверка выделения ---

    def _check_selection(self, x: int, y: int) -> None:
        """Фоновый поток: есть ли выделение (Ctrl+C; буфер восстановится).

        Выделения нет — клик переотправляется (нативное меню как обычно).
        Выделение есть — сигнал открывает меню перевода у курсора.
        """
        try:
            text = self._runtime.copy_selection_text()
        except RuntimeError:
            text = None
        if not text:
            self._forward_native_menu()
            return
        self._show_requested.emit(int(x), int(y))

    def _forward_native_menu(self) -> None:
        """Повторно отправить ПКМ (приложение откроет своё меню)."""
        try:
            from pswitcher.win.send_input import send_right_click

            send_right_click()
        except RuntimeError:
            logger.debug("ПКМ-меню: платформа не поддерживает send_right_click")

    # --- меню (GUI-поток) ---

    def _show_menu(self, x: int, y: int) -> None:
        """Собрать и показать меню перевода в точке клика."""
        if self._menu is not None:
            self._menu.close()  # второй клик не должен плодить меню
        menu = QMenu()
        for code, label in _TARGET_ITEMS:
            action = QAction(label, menu)
            action.triggered.connect(
                lambda _checked=False, code=code: self._translate(code)
            )
            menu.addAction(action)
        menu.addSeparator()
        ai_action = QAction("AI-коррекция выделенного", menu)
        ai_action.triggered.connect(self._runtime.ai_correct)
        menu.addAction(ai_action)
        sys_action = QAction("Системное меню...", menu)
        sys_action.triggered.connect(self._forward_native_menu)
        menu.addAction(sys_action)
        self._menu = menu
        try:
            menu.exec(QPoint(x, y))
        finally:
            self._menu = None

    # --- действия меню ---

    def _translate(self, target: str) -> None:
        """Пункт перевода: перевод выделенного (в фоне через Runtime)."""
        self._runtime.translate_selection(target)
