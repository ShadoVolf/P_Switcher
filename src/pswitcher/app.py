"""Точка входа приложения.

Собирает Runtime (настройки + ядро + хоткеи) и запускает хук клавиатуры.
GUI (PySide6): трей + окна; при недоступности GUI процесс живёт в
консоли и реагирует только на горячие клавиши.
"""

from __future__ import annotations

import logging
import sys
import time

from pswitcher import __version__
from pswitcher.runtime import Runtime

logger = logging.getLogger(__name__)


def setup_logging(level: int = logging.INFO) -> None:
    """Настроить корневое логирование приложения (без текста пользователя)."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main() -> int:
    """Запустить приложение. Возвращает код завершения процесса."""
    setup_logging()
    logger.info("P_Switcher %s запущен", __version__)

    if sys.platform != "win32":
        logger.error(
            "P_Switcher работает только на Windows 10/11 x64 "
            "(ядро и тесты кроссплатформенны)"
        )
        return 1

    from pswitcher.core.settings import Settings
    from pswitcher.core.spellcheck import make_spellchecker
    from pswitcher.runtime import Runtime, default_settings_path

    settings_path = default_settings_path()
    settings = Settings.load(settings_path)
    spellchecker = make_spellchecker(
        settings.spellcheck.service,
        languagetool_url=settings.spellcheck.languagetool_url,
        disable_style=settings.spellcheck.languagetool_disable_style,
    )
    runtime = Runtime(
        settings, settings_path=settings_path, spellchecker=spellchecker
    )
    try:
        runtime.start()
    except RuntimeError as exc:
        logger.error("не удалось запустить хук: %s", exc)
        return 1

    try:
        return _run_gui(runtime)
    except ImportError as exc:
        logger.warning("GUI недоступен (%s), консольный режим", exc)
        return _run_console(runtime)
    finally:
        runtime.stop()


def _run_gui(runtime: Runtime) -> int:
    """Трей + окна PySide6; блокируется до выхода из меню трея."""
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication

    from pswitcher.core.textops import EditSpan
    from pswitcher.ui.confirmation import ConfirmationDialog
    from pswitcher.ui.settings_dialog import SettingsDialog
    from pswitcher.ui.tray import TrayIcon

    app = QApplication(sys.argv)
    app.setApplicationName("P_Switcher")
    app.setQuitOnLastWindowClosed(False)

    tray: TrayIcon
    settings_dialog: SettingsDialog | None = None

    def quit_app() -> None:
        """Выход: остановить трей и хук, закрыть цикл событий."""
        tray.stop()
        app.quit()

    def open_settings() -> None:
        """Открыть окно настроек (одно одновременно)."""
        nonlocal settings_dialog
        if settings_dialog is not None and settings_dialog.isVisible():
            settings_dialog.raise_()
            settings_dialog.activateWindow()
            return
        settings_dialog = SettingsDialog(runtime)
        settings_dialog.exec()
        settings_dialog = None
        tray.update_state()

    class ConfirmationBridge(QObject):
        """Мост поток хука → GUI-поток: показывает окно подтверждения."""

        requested = Signal(str, list, bool)

        def __init__(self) -> None:
            super().__init__()
            self._dialog: ConfirmationDialog | None = None
            self.requested.connect(self._show)  # queued: событие в GUI-поток

        def _show(self, original: str, edits: list[EditSpan], warning: bool) -> None:
            if self._dialog is not None and self._dialog.isVisible():
                self._dialog.raise_()
                return
            runtime.set_ui_busy(True)  # автозамена не портит ввод в диалоге
            dialog = ConfirmationDialog(original, edits, too_many_edits=warning)
            self._dialog = dialog
            dialog.exec()
            self._dialog = None
            runtime.set_ui_busy(False)
            if dialog.result() == ConfirmationDialog.DialogCode.Accepted:
                runtime.paste_confirmed(dialog.applied_text())

    bridge = ConfirmationBridge()
    runtime.set_confirmation_window(
        lambda original, edits, warning: bridge.requested.emit(
            original, edits, warning
        )
    )

    tray = TrayIcon(
        runtime,
        open_settings=open_settings,
        on_quit=quit_app,
    )
    runtime.set_state_listener(tray.update_state)
    tray.start()

    code = app.exec()
    runtime.stop()
    return code


def _run_console(runtime: Runtime) -> int:
    """Режим без GUI: только горячие клавиши, выход по Ctrl+C."""
    logger.info("горячие клавиши активны; Ctrl+C в консоли — выход")
    try:
        while runtime.is_running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        logger.info("остановка по Ctrl+C")
    return 0


if __name__ == "__main__":
    sys.exit(main())
