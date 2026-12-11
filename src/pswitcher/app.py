"""Точка входа приложения.

Собирает Runtime (настройки + ядро + хоткеи) и запускает хук клавиатуры.
GUI (PySide6): трей + окна; при недоступности GUI процесс живёт в
консоли и реагирует только на горячие клавиши.

Запускается любым способом:
* ``p-switcher`` / ``python -m pswitcher.app`` — установленное приложение;
* ``python src/pswitcher/app.py`` — из клона репозитория без установки;
* exe PyInstaller (аналогично первому пункту, пакет уже «установлен»).
"""

from __future__ import annotations

import atexit
import logging
import sys
import time
from pathlib import Path


def _bootstrap_src_layout() -> None:
    """Запуск файла напрямую: обеспечить импорт пакета pswitcher.

    При ``python src/pswitcher/app.py`` интерпретатор кладёт в sys.path
    каталог самого файла (src/pswitcher/), а не корень пакета — импорт
    ``pswitcher`` падал с ModuleNotFoundError. Здесь src/ (каталог над
    pswitcher/) добавляется в начало sys.path: исходники рядом с файлом
    предпочтительнее установленной копии. Запускам через пакет
    (-m, entry point, exe PyInstaller) путь уже верен — выходим сразу.
    """
    if __package__:
        return  # запущено как модуль пакета (-m / entry point) — путь уже верен
    import importlib

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    try:
        importlib.import_module("pswitcher")
    except ImportError:
        print(
            "P_Switcher: не найден пакет pswitcher; запустите "
            "'pip install -e .' из корня репозитория",
            file=sys.stderr,
        )
        raise


# До этого импорта pswitcher может быть не установлен (запуск файла
# напрямую): сначала обеспечиваем путь, затем импортируем.
_bootstrap_src_layout()

from typing import TYPE_CHECKING  # noqa: E402

from pswitcher import __version__  # noqa: E402
from pswitcher.runtime import Runtime  # noqa: E402

if TYPE_CHECKING:  # pragma: no cover — только для аннотаций
    from pswitcher.webconsole import WebConsole

logger = logging.getLogger(__name__)


def setup_logging(level: int = logging.INFO) -> None:
    """Настроить корневое логирование приложения (без текста пользователя)."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def _make_web_console(runtime: Runtime) -> WebConsole | None:
    """Объект веб-консоли (None - не установлены fastapi/uvicorn).

    Объект создаётся всегда, даже при выключенной настройке: из трея
    консоль можно открыть одним кликом - он включит её и запомнит.
    """
    try:
        from pswitcher.webconsole import WebConsole
    except ImportError as exc:
        logger.warning("веб-консоль недоступна: нет зависимости (%s)", exc)
        return None
    return WebConsole(runtime)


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
    from pswitcher.runtime import Runtime, default_settings_path

    settings_path = default_settings_path()
    settings = Settings.load(settings_path)
    if not settings_path.exists():
        # portable-режим: config.json создаётся сразу при первом запуске,
        # чтобы файл настроек был виден рядом с программой (exe) с самого начала
        settings.save(settings_path)
    # сервис онлайн-проверки собирается внутри Runtime из настроек
    # (смена LanguageTool/Яндекс применяется без перезапуска)
    runtime = Runtime(settings, settings_path=settings_path)
    try:
        runtime.start()
    except RuntimeError as exc:
        logger.error("не удалось запустить хук: %s", exc)
        return 1

    # страховка: хук снимается даже при аварийном завершении GUI-цикла
    atexit.register(runtime.stop)

    # веб-консоль до GUI: сервер в потоке-демоне стартует только при
    # включённой настройке; объект консоли живёт всегда - из трея её
    # можно открыть одним кликом (#40). GUI-таймер синхронизирует её
    # с настройками (вкл/выкл, адрес, порт применяются на лету)
    web_console = _make_web_console(runtime)
    if web_console is not None and runtime.settings.web_console.enabled:
        web_console.start()

    try:
        return _run_gui(runtime, web_console)
    except ImportError as exc:
        logger.warning("GUI недоступен (%s), консольный режим", exc)
        return _run_console(runtime, web_console)
    finally:
        if web_console is not None:
            web_console.stop()
        runtime.stop()


def _run_gui(runtime: Runtime, web_console: WebConsole | None = None) -> int:
    """Трей + окна PySide6; блокируется до выхода из меню трея."""
    from PySide6.QtCore import QObject, QTimer, QUrl, Signal
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QMessageBox

    from pswitcher.core.textops import EditSpan
    from pswitcher.ui.clipboard_window import ClipboardWindow
    from pswitcher.ui.confirmation import ConfirmationDialog
    from pswitcher.ui.connections_dialog import ConnectionsDialog
    from pswitcher.ui.settings_dialog import SettingsDialog
    from pswitcher.ui.translate_menu import TranslateMenuController
    from pswitcher.ui.tray import TrayIcon
    from pswitcher.win.clipboard import ClipboardHistory

    app = QApplication(sys.argv)
    app.setApplicationName("P_Switcher")
    app.setQuitOnLastWindowClosed(False)

    #: история буфера обмена (запись — опрос ниже, менеджеры паролей исключены)
    clipboard_history = ClipboardHistory(max_entries=100)

    tray: TrayIcon
    settings_dialog: SettingsDialog | None = None
    clipboard_window: ClipboardWindow | None = None
    connections_dialog: ConnectionsDialog | None = None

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
        settings_dialog = SettingsDialog(runtime, open_connections=open_connections)
        settings_dialog.exec()
        settings_dialog = None
        tray.update_state()
        sync_mouse_hook()  # режим ПКМ мог смениться — применить сразу

    def open_connections() -> None:
        """Открыть окно проверки подключений к сервисам и LLM (одно сразу)."""
        nonlocal connections_dialog
        if connections_dialog is not None and connections_dialog.isVisible():
            connections_dialog.raise_()
            return
        runtime.set_ui_busy(True)  # автозамена не мешает окну
        connections_dialog = ConnectionsDialog(runtime)
        connections_dialog.exec()
        runtime.set_ui_busy(False)
        connections_dialog = None

    def open_clipboard_window() -> None:
        """Открыть окно буфера обмена/шаблонов (из GUI-потока)."""
        nonlocal clipboard_window
        if clipboard_window is not None and clipboard_window.isVisible():
            clipboard_window.raise_()
            return
        clipboard_window = ClipboardWindow(runtime, clipboard_history)
        runtime.set_ui_busy(True)  # автозамена не портит поиск в окне
        clipboard_window.exec()
        runtime.set_ui_busy(False)
        clipboard_window = None

    def open_web_console_in_browser() -> None:
        """Открыть веб-консоль в браузере (пункт трея).

        Выключенная консоль включается: галочка сохраняется в
        config.json и сервер стартует сразу; адрес 0.0.0.0 открывается
        как 127.0.0.1 (браузер всегда идёт на локальную машину).
        """
        if web_console is None:
            QMessageBox.information(
                None,
                "Веб-консоль",
                "Веб-консоль недоступна: не установлены fastapi и uvicorn\n"
                "(pip install fastapi uvicorn) или их нет в сборке.",
            )
            return
        if not web_console.is_running:
            runtime.settings.web_console.enabled = True
            runtime.save_settings()
            web_console.start()
        url = web_console.url
        if url is None:
            QMessageBox.warning(
                None,
                "Веб-консоль",
                "Веб-консоль не запустилась (порт занят?), подробности в журнале.",
            )
            return
        QDesktopServices.openUrl(QUrl(url))

    class ClipboardBridge(QObject):
        """Мост поток хука → GUI-поток: открывает окно Ctrl+`."""

        open_requested = Signal()

        def __init__(self) -> None:
            super().__init__()
            self.open_requested.connect(self._open)

        def _open(self) -> None:
            open_clipboard_window()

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
    clipboard_bridge = ClipboardBridge()
    runtime.set_clipboard_window(clipboard_bridge.open_requested.emit)

    tray = TrayIcon(
        runtime,
        open_settings=open_settings,
        open_clipboard=open_clipboard_window,
        open_connections=open_connections,
        open_web_console=open_web_console_in_browser,
        on_quit=quit_app,
    )
    runtime.set_state_listener(tray.update_state)
    tray.start()

    # меню перевода по правой кнопке мыши (у курсора). WH_MOUSE_LL стоит
    # на пути КАЖДОГО события мыши системы (в т.ч. движений, инжектиро-
    # ванных Dameware/RDP): ставится только при включённом меню ПКМ,
    # снимается в удалённых (RDP) сессиях и перепроверяется по таймеру —
    # раньше висел всегда, и каждое движение мыши шло в Python-колбэк,
    # подтормаживая курсор при удалённом подключении (#39)
    translate_menu = TranslateMenuController(runtime)
    mouse_hook = None

    def sync_mouse_hook() -> None:
        """Привести WH_MOUSE_LL в соответствие с настройками и сессией.

        Решение — Runtime.right_click_hook_state: меню ПКМ выключено
        (дефолт) — хука нет вовсе; RDP-сессия — хук снят (галочка
        «выключать в удалённых сессиях»); иначе хук установлен.
        """
        nonlocal mouse_hook
        if sys.platform != "win32":
            return
        wanted, reason = runtime.right_click_hook_state()
        if wanted and mouse_hook is None:
            try:
                from pswitcher.win.mouse_hook import MouseHook

                hook = MouseHook(
                    lambda event: translate_menu.on_right_down(
                        event.x, event.y, event.ctrl
                    )
                )
                hook.start()
                mouse_hook = hook
                logger.info("mouse-хук установлен: меню ПКМ активно")
            except RuntimeError as exc:
                logger.warning("mouse-хук не запущен, меню ПКМ недоступно: %s", exc)
        elif not wanted and mouse_hook is not None:
            mouse_hook.stop()
            mouse_hook = None
            logger.info("mouse-хук снят (%s)", reason)

    sync_mouse_hook()

    # удалённая сессия может начаться/закончиться, режим ПКМ — смениться
    # в настройках: периодическая сверка применяет это без перезапуска
    mouse_timer = QTimer()
    mouse_timer.setInterval(30000)
    mouse_timer.timeout.connect(sync_mouse_hook)
    mouse_timer.start()

    # опрос буфера обмена: новые копирования попадают в историю
    poll = QTimer()
    poll.setInterval(1200)
    poll.timeout.connect(clipboard_history.record_current)
    poll.start()

    # веб-консоль: сверка с настройками раз в 3 с (вкл/выкл, адрес, порт;
    # объект есть даже у выключенной консоли - синхронизация её остановит)
    web_timer = QTimer()
    web_timer.setInterval(3000)
    if web_console is not None:
        web_timer.timeout.connect(lambda: web_console.sync(runtime.settings))
        web_timer.start()

    code = app.exec()
    poll.stop()
    mouse_timer.stop()
    web_timer.stop()
    if web_console is not None:
        web_console.stop()
    if mouse_hook is not None:
        mouse_hook.stop()
    runtime.stop()
    return code


def _run_console(runtime: Runtime, web_console: WebConsole | None = None) -> int:
    """Режим без GUI: только горячие клавиши, выход по Ctrl+C.

    Консольный режим тоже держит объект веб-консоли: включение её в
    config.json извне (PUT /api/settings) поднимает сервер через sync.
    """
    logger.info("горячие клавиши активны; Ctrl+C в консоли — выход")
    try:
        while runtime.is_running:
            if web_console is not None:
                # дешёвая сверка: перезапуск только при смене привязки
                web_console.sync(runtime.settings)
            time.sleep(0.2)
    except KeyboardInterrupt:
        logger.info("остановка по Ctrl+C")
    return 0


if __name__ == "__main__":
    sys.exit(main())
