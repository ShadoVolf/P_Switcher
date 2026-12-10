"""Тесты mouse-хука: события, решение колбэка, платформенные ограничения.

WH_MOUSE_LL работает только на Windows; здесь покрыта платформонезависимая
логика — формат события MouseEvent и поведение stop() на не-Windows,
а также то, что send_right_click честно отказывает вне Windows.
"""

from __future__ import annotations

import sys

import pytest

from pswitcher.win.mouse_hook import MouseEvent


class TestMouseEvent:
    def test_fields(self) -> None:
        event = MouseEvent(x=100, y=200, ctrl=True, time_ms=12345)
        assert (event.x, event.y, event.ctrl, event.time_ms) == (100, 200, True, 12345)

    def test_frozen(self) -> None:
        event = MouseEvent(x=0, y=0, ctrl=False, time_ms=0)
        with pytest.raises(Exception):  # noqa: B017, py.typed frozen dataclass
            event.x = 5  # type: ignore[misc]


class TestMouseHookPlatform:
    def test_start_refuses_on_non_windows(self) -> None:
        if sys.platform == "win32":
            pytest.skip("только для не-Windows")
        from pswitcher.win.mouse_hook import MouseHook

        hook = MouseHook(lambda event: False)
        with pytest.raises(RuntimeError):
            hook.start()
        assert not hook.is_running

    def test_stop_safe_when_not_running(self) -> None:
        from pswitcher.win.mouse_hook import MouseHook

        hook = MouseHook(lambda event: False)
        hook.stop()  # не падает, потоков нет
        assert not hook.is_running


class TestSendRightClick:
    def test_refuses_on_non_windows(self) -> None:
        if sys.platform == "win32":
            pytest.skip("только для не-Windows")
        from pswitcher.win.send_input import send_right_click

        with pytest.raises(RuntimeError):
            send_right_click()
