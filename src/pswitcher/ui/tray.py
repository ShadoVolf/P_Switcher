"""Трей: значок-флаг текущей раскладки и меню управления.

Значок рисуется программно (QPainter), файлов ресурсов нет: флаг RU/US
для известных раскладок, код языка для прочих; серый перечёркнутый,
когда автопереключение выключено. Смена раскладки отслеживается опросом
(QTimer) — WinAPI-событий для этого не требуется.

Трей решений не принимает: только читает состояние Runtime и вызывает
его действия; окна настроек/буфера подключаются приложением колбэками.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QMessageBox, QSystemTrayIcon

from pswitcher.core.layout import Language
from pswitcher.runtime import Runtime
from pswitcher.ui.workers import WordAddWorker, start_daemon

#: период опроса раскладки и состояния, мс
POLL_INTERVAL_MS = 700

_ICON_SIZE = 32

# цвета флагов
_RU_WHITE = QColor("#FFFFFF")
_RU_BLUE = QColor("#0039A6")
_RU_RED = QColor("#D52B1E")
_US_BLUE = QColor("#3C3B6E")
_US_RED = QColor("#B22234")
_GRAY = QColor("#9E9E9E")
_DISABLED_OVERLAY = QColor(128, 128, 128, 140)
_SLASH_COLOR = QColor("#D32F2F")

#: подписи языков в меню/подсказке
_LANG_LABELS: dict[Language, str] = {"en": "английская (EN)", "ru": "русская (RU)"}


def flag_icon(lang: Language | None, enabled: bool = True) -> QIcon:
    """Значок-флаг раскладки; enabled=False — серый перечёркнутый."""
    image = QImage(_ICON_SIZE, _ICON_SIZE, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    try:
        _draw_flag(painter, lang)
        if not enabled:
            _draw_disabled(painter)
    finally:
        painter.end()
    return QIcon(QPixmap.fromImage(image))


def _draw_flag(painter: QPainter, lang: Language | None) -> None:
    """Флаг раскладки в рамке; None — серый с «?»."""
    body = _ICON_SIZE - 6
    painter.setPen(QPen(QColor("#424242"), 1))
    if lang == "ru":
        painter.setBrush(_RU_WHITE)
        painter.drawRect(3, 3, body, body)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_RU_BLUE)
        painter.drawRect(3, 3 + body // 3, body, body // 3)
        painter.setBrush(_RU_RED)
        painter.drawRect(3, 3 + 2 * body // 3, body, body // 3)
    elif lang == "en":
        painter.setBrush(_RU_WHITE)
        painter.drawRect(3, 3, body, body)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_US_RED)
        for i in range(3):
            painter.drawRect(3, 3 + 2 * i * body // 7, body, body // 7)
        painter.setBrush(_US_BLUE)
        painter.drawRect(3, 3, body * 2 // 5, body * 3 // 7)
    else:
        # раскладка неизвестна (или не en/ru) — код языка не рисуем
        painter.setBrush(_GRAY)
        painter.drawRect(3, 3, body, body)
        painter.setPen(QPen(QColor("#FFFFFF"), 2))
        painter.drawText(3, 3, body, body, Qt.AlignmentFlag.AlignCenter, "?")


def _draw_disabled(painter: QPainter) -> None:
    """Серая заливка поверх флага и красная диагональ."""
    body = _ICON_SIZE - 6
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(_DISABLED_OVERLAY)
    painter.drawRect(3, 3, body, body)
    painter.setPen(QPen(_SLASH_COLOR, 3))
    painter.drawLine(4, _ICON_SIZE - 4, _ICON_SIZE - 4, 4)


class TrayIcon(QSystemTrayIcon):
    """Значок в трее + меню: вкл/выкл, конвертация, перевод, подключения, выход."""

    def __init__(
        self,
        runtime: Runtime,
        *,
        open_settings: Callable[[], None] | None = None,
        open_clipboard: Callable[[], None] | None = None,
        open_connections: Callable[[], None] | None = None,
        open_web_console: Callable[[], None] | None = None,
        on_quit: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._open_settings = open_settings
        self._open_clipboard = open_clipboard
        self._open_connections = open_connections
        self._open_web_console = open_web_console
        self._on_quit = on_quit
        self._menu = QMenu()
        self.setContextMenu(self._menu)
        self._state_key: (
            tuple[Language | None, bool, str, str | None, bool, bool] | None
        ) = None
        #: воркер добавления слова (живёт, пока идёт запрос к LLM)
        self._word_worker: WordAddWorker | None = None

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self.update_state)
        self.activated.connect(self._on_activated)

    # --- жизненный цикл ---

    def start(self) -> None:
        """Показать значок и запустить опрос состояния.

        QSystemTrayIcon по умолчанию скрыт — без show() значок в трее
        не появляется и приложение выглядит «не запустившимся».
        """
        self.update_state()
        self.show()
        self._poll_timer.start()

    def stop(self) -> None:
        """Остановить опрос и скрыть значок (перед выходом)."""
        self._poll_timer.stop()
        self.hide()

    # --- состояние ---

    def update_state(self) -> None:
        """Обновить значок/меню по текущему состоянию Runtime."""
        lang = self._runtime.current_layout()
        enabled = self._runtime.settings.autoreplace_enabled
        active_profile = self._runtime.settings.ai.active_profile
        last_word = self._runtime.last_word()
        local_only = self._runtime.settings.network.local_network_only
        spell_auto = self._runtime.settings.ai.autoreplace_llm
        key = (lang, enabled, active_profile, last_word, local_only, spell_auto)
        if key == self._state_key:
            return
        self._state_key = key
        self.setIcon(flag_icon(lang, enabled))
        self.setToolTip(
            self._tooltip(lang, enabled, active_profile, local_only)
        )
        self._rebuild_menu()

    @staticmethod
    def _tooltip(
        lang: Language | None, enabled: bool, profile: str, local_only: bool
    ) -> str:
        layout = _LANG_LABELS[lang] if lang is not None else "раскладка неизвестна"
        state = "автопереключение включено" if enabled else "автопереключение выключено"
        network = "\nсеть: только внутренняя сеть" if local_only else ""
        return (
            f"P_Switcher\n{layout}\n{state}\nAI: {profile}{network}"
        )

    def _rebuild_menu(self) -> None:
        """Пересобрать меню (состав зависит от состояния и профилей)."""
        self._menu.clear()
        settings = self._runtime.settings

        toggle = QAction("Автопереключение", self._menu)
        toggle.setCheckable(True)
        toggle.setChecked(settings.autoreplace_enabled)
        toggle.triggered.connect(self._runtime.toggle_autoreplace)
        self._menu.addAction(toggle)

        # авто-проверка орфографии (AI-автозамена слова по пробелу через LLM):
        # переключатель в трее (#44) — отключить авто-правку одним кликом,
        # не открывая окно настроек; состояние сохраняется в config.json
        spell_toggle = QAction("Проверка орфографии (авто)", self._menu)
        spell_toggle.setCheckable(True)
        spell_toggle.setChecked(settings.ai.autoreplace_llm)
        spell_toggle.setToolTip(
            "Автоматическое исправление слов через LLM по пробелу: "
            "раскладка и опечатки. Выключите, если правки не нужны."
        )
        spell_toggle.triggered.connect(self._runtime.toggle_ai_autoreplace)
        self._menu.addAction(spell_toggle)

        convert_menu = self._menu.addMenu("Конвертация")
        assert convert_menu is not None
        for text, handler in (
            ("Последнее слово", self._runtime.convert_last_word),
            ("Выделенный текст", self._runtime.convert_selection),
            ("Сменить раскладку", self._runtime.switch_layout),
        ):
            act = QAction(text, convert_menu)
            act.triggered.connect(handler)
            convert_menu.addAction(act)
        if self._runtime.ai_corrector is not None:
            ai_word = QAction(
                "Последнее слово через LLM", convert_menu
            )
            ai_word.setToolTip(
                "Исправить последнее набранное слово через LLM: "
                "раскладка и опечатки (хоткей Ctrl+Pause)"
            )
            # сетевой запрос в фоне (run_async) — меню не блокируется
            ai_word.triggered.connect(
                lambda: self._runtime.ai_convert_last_word()
            )
            convert_menu.addAction(ai_word)

        self._menu.addMenu(self._profiles_menu())

        typos = QAction("Проверка опечаток (офлайн)", self._menu)
        typos.triggered.connect(self._runtime.check_typos_offline)
        self._menu.addAction(typos)

        translate = QAction("Перевод выделенного (LLM)", self._menu)
        # пункт трея = хоткею Ctrl+Alt+T: направление из настроек,
        # сетевой запрос уходит в фон (не блокирует меню)
        translate.triggered.connect(
            lambda: self._runtime.translate_selection()
        )
        self._menu.addAction(translate)

        last_word = self._runtime.last_word()
        if last_word:
            exclude = QAction(f"Слово «{last_word}» — в исключения", self._menu)
            exclude.triggered.connect(
                lambda: self._runtime.add_word_to_exclusions(last_word)
            )
            self._menu.addAction(exclude)
            to_dict = QAction(
                f"Слово «{last_word}» — в словарь (LLM отбор)", self._menu
            )
            to_dict.triggered.connect(
                lambda: self._add_last_word_to_dictionary(last_word)
            )
            self._menu.addAction(to_dict)

        if self._open_connections is not None:
            connections = QAction("Проверка подключений...", self._menu)
            connections.triggered.connect(self._open_connections)
            self._menu.addAction(connections)
        if self._open_web_console is not None:
            web = QAction("Веб-консоль...", self._menu)
            web.setToolTip(
                "Открыть веб-консоль в браузере: вкладки настроек, "
                "живой журнал и монитор ресурсов. Выключенная консоль "
                "включается и запоминается в config.json."
            )
            web.triggered.connect(self._open_web_console)
            self._menu.addAction(web)
        if self._open_settings is not None:
            settings_action = QAction("Настройки...", self._menu)
            settings_action.triggered.connect(self._open_settings)
            self._menu.addAction(settings_action)
        if self._open_clipboard is not None:
            clipboard_action = QAction("Буфер обмена...", self._menu)
            clipboard_action.triggered.connect(self._open_clipboard)
            self._menu.addAction(clipboard_action)

        self._menu.addSeparator()
        quit_action = QAction("Выход", self._menu)
        if self._on_quit is not None:
            quit_action.triggered.connect(self._on_quit)
        else:
            quit_action.triggered.connect(self._runtime.stop)
        self._menu.addAction(quit_action)

    def _profiles_menu(self) -> QMenu:
        """Меню AI-подключений: активный профиль отмечен, клик переключает."""
        menu = QMenu("AI-подключения", self._menu)
        profiles = self._runtime.settings.ai.profiles
        if not profiles:
            empty = QAction("нет профилей", menu)
            empty.setEnabled(False)
            menu.addAction(empty)
            return menu
        active = self._runtime.settings.ai.active_profile
        for profile in profiles:
            act = QAction(profile.name, menu)
            act.setCheckable(True)
            act.setChecked(profile.name == active)
            act.triggered.connect(
                lambda _checked=False, name=profile.name: (
                    self._runtime.set_active_ai_profile(name)
                )
            )
            menu.addAction(act)
        return menu

    # --- служебное ---

    def _add_last_word_to_dictionary(self, word: str) -> None:
        """Добавить слово в словарь: запрос к LLM в фоне, результат — окном."""
        if self._word_worker is not None:
            return  # предыдущий запрос ещё идёт
        worker = WordAddWorker(self._runtime, word)
        self._word_worker = worker
        worker.finished.connect(self._show_word_added)
        start_daemon(worker.run)

    def _show_word_added(self, result: object) -> None:
        """Результат добавления слова (в GUI-потоке) — показать окном."""
        self._word_worker = None
        ok = bool(getattr(result, "ok", False))
        word = getattr(result, "word", "")
        detail = getattr(result, "detail", "")
        lang = getattr(result, "lang", "")
        message = f"Слово: {word}" if word else ""
        if lang:
            message += f"\nСловарь: {lang.upper()}"
        message += f"\n\n{detail}"
        self._runtime.set_ui_busy(True)
        try:
            if ok:
                QMessageBox.information(None, "Словарь P_Switcher", message)
            else:
                QMessageBox.warning(None, "Словарь P_Switcher", message)
        finally:
            self._runtime.set_ui_busy(False)
        self.update_state()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Клик по значку: обновить состояние и показать меню."""
        if reason == QSystemTrayIcon.ActivationReason.Context:
            self.update_state()
