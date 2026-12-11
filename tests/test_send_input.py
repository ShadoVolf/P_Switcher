"""Тесты логики эмуляции ввода (без реального SendInput)."""

import time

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


class TestReplaceWord:
    """Логика replace_word без реального SendInput (monkeypatch send_*)."""

    def test_cancelled_midway_skips_typing(self, monkeypatch) -> None:
        """Отмена во время backspace-блока — печать не выполняется.

        Регрессия: между backspace и печатью пользователь нажал клавишу
        (хук вызывает cancel_active_replacement) — печатать нельзя,
        иначе чужие буквы попадут внутрь заменяемого слова.
        """
        import pswitcher.win.send_input as si

        def _fake_backspaces(count: int) -> int:
            # хук заметил живой ввод и отменил активную сессию
            cancel_active_replacement()
            return count * 2

        typed: list[str] = []
        monkeypatch.setattr(si, "send_backspaces", _fake_backspaces)
        monkeypatch.setattr(si, "send_unicode", typed.append)
        ok = si.replace_word(6, "привет ")
        assert ok is False
        assert typed == []

    def test_full_run_types_text_and_unregisters(self, monkeypatch) -> None:
        import pswitcher.win.send_input as si

        calls: list[str] = []
        monkeypatch.setattr(
            si, "send_backspaces", lambda count: calls.append(f"bs{count}")
        )
        monkeypatch.setattr(si, "send_unicode", lambda text: calls.append(text))
        ok = si.replace_word(6, "привет ")
        assert ok is True
        assert calls == ["bs6", "привет "]
        # сессия снята: следующее живое нажатие ничего не отменяет
        assert get_active_replacement() is None

    def test_concurrent_replacements_serialized(self, monkeypatch) -> None:
        """Две замены не пересекаются: вторая ждёт окончания первой.

        Регрессия: LLM-замена (фоновый поток) и замена по пробелу
        отправляли SendInput вперемешку — в редакторе перемешивались
        Backspace двух разных слов.
        """
        import threading

        import pswitcher.win.send_input as si

        order: list[str] = []
        first_entered = threading.Event()
        release_first = threading.Event()

        def _fake_backspaces(count: int) -> int:
            return count * 2

        def _fake_unicode(text: str) -> int:
            if text == "первая":
                first_entered.set()
                # первая замена «висит» в критической секции
                assert release_first.wait(timeout=2.0)
            order.append(text)
            return len(text)

        monkeypatch.setattr(si, "send_backspaces", _fake_backspaces)
        monkeypatch.setattr(si, "send_unicode", _fake_unicode)

        first_done = threading.Event()
        second_done = threading.Event()

        def _first() -> None:
            si.replace_word(1, "первая")
            first_done.set()

        def _second() -> None:
            si.replace_word(1, "вторая")
            second_done.set()

        first = threading.Thread(target=_first, daemon=True)
        first.start()
        # первая гарантированно в критической секции до старта второй
        assert first_entered.wait(timeout=2.0)

        second = threading.Thread(target=_second, daemon=True)
        second.start()
        time.sleep(0.05)  # у второй было время нарушить очередь — если может
        # вторая не напечатала и не завершилась, пока первая в секции
        assert order == []
        assert not second_done.is_set()

        release_first.set()
        assert first_done.wait(timeout=2.0)
        assert second_done.wait(timeout=2.0)
        first.join(timeout=2.0)
        second.join(timeout=2.0)
        assert order == ["первая", "вторая"]

    def test_superseded_session_stops_before_typing(self, monkeypatch) -> None:
        """Новая сессия вытесняет активную: «призрак» не печатает своё слово.

        Регрессия #38: вторая регистрация не отменяла первую —
        продолжавшийся «призрак» мог допечатать своё слово поверх
        ввода пользователя.
        """
        import threading

        import pswitcher.win.send_input as si

        bs_calls: list[int] = []
        typed: list[str] = []
        first_in_bs = threading.Event()
        release_first = threading.Event()

        def _fake_backspaces(count: int) -> int:
            bs_calls.append(count)
            if count == 3:  # первая сессия
                first_in_bs.set()
                assert release_first.wait(timeout=2.0)
            return count * 2

        monkeypatch.setattr(si, "send_backspaces", _fake_backspaces)
        monkeypatch.setattr(si, "send_unicode", typed.append)

        def _first() -> None:
            si.replace_word(3, "aaa")

        threading.Thread(target=_first, daemon=True).start()
        assert first_in_bs.wait(timeout=2.0)  # первая внутри критической секции

        # вторая регистрируется, пока первая работает: первая вытеснена
        second_done = threading.Event()

        def _second() -> None:
            si.replace_word(2, "bb")
            second_done.set()

        threading.Thread(target=_second, daemon=True).start()
        time.sleep(0.05)
        release_first.set()
        assert second_done.wait(timeout=2.0)
        assert typed == ["bb"]  # первая отменена и НЕ напечатала «aaa»

    def test_cancelled_while_queued_sends_nothing(self, monkeypatch) -> None:
        """Сессия, отменённая ДО входа в критическую секцию, молчит.

        Регрессия #38: Backspace отправлялись раньше проверки отмены —
        сессия, пережившая очередь _replace_lock уже отменённой,
        стирала свежий ввод пользователя.
        """
        import threading

        import pswitcher.win.send_input as si

        bs_calls: list[int] = []
        typed: list[str] = []
        first_in_bs = threading.Event()
        release_first = threading.Event()

        def _fake_backspaces(count: int) -> int:
            bs_calls.append(count)
            if count == 3:
                first_in_bs.set()
                assert release_first.wait(timeout=2.0)
            return count * 2

        monkeypatch.setattr(si, "send_backspaces", _fake_backspaces)
        monkeypatch.setattr(si, "send_unicode", typed.append)

        def _first() -> None:
            assert si.replace_word(3, "aaa") is False

        threading.Thread(target=_first, daemon=True).start()
        assert first_in_bs.wait(timeout=2.0)

        second_done = threading.Event()

        def _second() -> None:
            ok = si.replace_word(2, "bb")
            assert ok is False
            second_done.set()

        second = threading.Thread(target=_second, daemon=True)
        second.start()
        time.sleep(0.05)  # вторая зарегистрировалась и ждёт в очереди
        # живое нажатие пользователя: хук отменяет активную (= вторую) сессию
        si.cancel_active_replacement()
        release_first.set()
        assert second_done.wait(timeout=2.0)
        second.join(timeout=2.0)
        # вторая сессия отменена ДО Backspace: стёрто только слово первой
        assert bs_calls == [3]
        assert typed == []


class TestReplaceWordFocusGuard:
    """Стирание отменяется, если фокус ушёл после триггера (#38).

    Кликом мышью в другое поле между пробелом/хоткеем и фоновым
    исполнением пользователь переносит каретку: Backspace стирали бы
    чужой текст (Outlook 2016).
    """

    def _patched(self, monkeypatch, current_focus):
        import pswitcher.win.send_input as si

        calls: list[str] = []
        monkeypatch.setattr(si, "send_backspaces", lambda count: calls.append(f"bs{count}"))
        monkeypatch.setattr(si, "send_unicode", lambda text: calls.append(text))
        monkeypatch.setattr(si, "get_focus_context", lambda: current_focus)
        return si, calls

    def test_focus_moved_aborts_before_backspaces(self, monkeypatch) -> None:
        si, calls = self._patched(monkeypatch, current_focus=(77, 0, 0, 16))
        ok = si.replace_word(6, "привет ", expected_focus=(11, 40, 2, 16))
        assert ok is False
        assert calls == []  # ни один Backspace не отправлен

    def test_same_focus_erases_and_types(self, monkeypatch) -> None:
        si, calls = self._patched(monkeypatch, current_focus=(11, 40, 2, 16))
        ok = si.replace_word(6, "привет ", expected_focus=(11, 40, 2, 16))
        assert ok is True
        assert calls == ["bs6", "привет "]

    def test_unknown_expected_focus_disables_guard(self, monkeypatch) -> None:
        si, calls = self._patched(monkeypatch, current_focus=(77, 0, 0, 16))
        ok = si.replace_word(6, "привет ", expected_focus=None)
        assert ok is True
        assert calls == ["bs6", "привет "]

    def test_unknown_current_focus_disables_guard(self, monkeypatch) -> None:
        si, calls = self._patched(monkeypatch, current_focus=None)
        ok = si.replace_word(6, "привет ", expected_focus=(11, 40, 2, 16))
        assert ok is True
        assert calls == ["bs6", "привет "]
