"""Тесты логики эмуляции ввода (без реального SendInput)."""

from pswitcher.win.send_input import (
    ReplacementSession,
    apply_case_pattern,
    cancel_active_replacement,
    get_active_replacement,
)


class TestApplyCasePattern:
    def test_all_upper(self) -> None:
        assert apply_case_pattern("GHBDTN", "привет") == "ПРИВЕТ"

    def test_all_lower(self) -> None:
        assert apply_case_pattern("ghbdtn", "ПРИВЕТ") == "привет"

    def test_title(self) -> None:
        assert apply_case_pattern("Ghbdtn", "привет") == "Привет"

    def test_mixed(self) -> None:
        assert apply_case_pattern("GhBdTn", "привет") == "ПрИвЕт"

    def test_empty(self) -> None:
        assert apply_case_pattern("", "x") == "x"
        assert apply_case_pattern("x", "") == ""


class TestReplacementSession:
    def test_cancel(self) -> None:
        s = ReplacementSession(expected_len=6, replacement="привет")
        assert not s.is_cancelled()
        s.cancel()
        assert s.is_cancelled()

    def test_active_helpers(self) -> None:
        # без активной сессии cancel безопасен
        cancel_active_replacement()
        assert get_active_replacement() is None
