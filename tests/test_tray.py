"""Тесты трея: пункт «Веб-консоль...» и его подключение (Qt offscreen).

В контейнере без libEGL (и вообще без дисплея) PySide6.QtWidgets не
импортируется или QApplication не стартует — тесты пропускаются; в CI
(github runners) Qt-библиотеки есть.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PySide6")

try:
    from PySide6.QtWidgets import QApplication
except ImportError as exc:  # нет системных библиотек (libEGL и др.)
    pytest.skip(f"PySide6 недоступна: {exc}", allow_module_level=True)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pswitcher.core.settings import Settings
from pswitcher.runtime import Runtime
from pswitcher.ui.tray import TrayIcon
from test_runtime import FakePorts


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance() or QApplication([])
    yield app


def make_tray(**callbacks) -> TrayIcon:
    runtime = Runtime(Settings(), ports=FakePorts().to_ports())
    return TrayIcon(runtime, **callbacks)


def menu_texts(tray: TrayIcon) -> list[str]:
    return [action.text() for action in tray._menu.actions()]


class TestWebConsoleMenuItem:
    def test_menu_has_web_console_item(self, qapp) -> None:
        tray = make_tray(open_web_console=lambda: None)
        tray.update_state()
        assert "Веб-консоль..." in menu_texts(tray)

    def test_menu_without_callback_has_no_item(self, qapp) -> None:
        tray = make_tray()
        tray.update_state()
        assert "Веб-консоль..." not in menu_texts(tray)

    def test_item_triggers_callback(self, qapp) -> None:
        calls: list[str] = []
        tray = make_tray(open_web_console=lambda: calls.append("open"))
        tray.update_state()
        for action in tray._menu.actions():
            if action.text() == "Веб-консоль...":
                action.trigger()
                break
        assert calls == ["open"]

    def test_visible_text_uses_plain_layout(self, qapp) -> None:
        """Видимые строки меню - только символы обычной раскладки."""
        tray = make_tray(open_web_console=lambda: None)
        tray.update_state()
        for text in menu_texts(tray):
            if text is None:
                continue
            assert "\u2026" not in text  # многоточие
            assert "\u2192" not in text  # стрелка
