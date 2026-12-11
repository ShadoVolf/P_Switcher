"""Тесты контекста фокуса: детектор смены фокуса/каретки и сравнение (#38)."""

from pswitcher.win.focus import FocusChangeDetector, focus_matches


def ctx(
    hwnd: int = 11, x: int = 0, y: int = 0, height: int = 16
) -> tuple[int, int, int, int]:
    return (hwnd, x, y, height)


class TestFocusChangeDetector:
    def test_first_note_is_not_change(self) -> None:
        detector = FocusChangeDetector()
        assert detector.note(ctx()) is False

    def test_same_context_is_not_change(self) -> None:
        detector = FocusChangeDetector()
        detector.note(ctx())
        assert detector.note(ctx()) is False

    def test_other_hwnd_is_change(self) -> None:
        detector = FocusChangeDetector()
        detector.note(ctx(hwnd=11))
        assert detector.note(ctx(hwnd=77)) is True

    def test_typing_shift_is_not_change(self) -> None:
        """Набор двигает каретку на символ — это не смена фокуса."""
        detector = FocusChangeDetector()
        detector.note(ctx(x=16))
        assert detector.note(ctx(x=24)) is False

    def test_backspace_shift_is_not_change(self) -> None:
        detector = FocusChangeDetector()
        detector.note(ctx(x=24))
        assert detector.note(ctx(x=16)) is False

    def test_far_caret_jump_is_change(self) -> None:
        detector = FocusChangeDetector()
        detector.note(ctx(x=16))
        assert detector.note(ctx(x=200)) is True

    def test_line_change_is_change(self) -> None:
        detector = FocusChangeDetector()
        detector.note(ctx(y=0))
        assert detector.note(ctx(y=20)) is True

    def test_none_resets_state(self) -> None:
        """Недоступный контекст сбрасывает память: следующее чтение — «первое»."""
        detector = FocusChangeDetector()
        detector.note(ctx(hwnd=11))
        assert detector.note(None) is False
        # после None другое окно не считается сменой (мы «не знали» прежнего)
        assert detector.note(ctx(hwnd=77)) is False
        # но теперь помним: новое поле — уже смена
        assert detector.note(ctx(hwnd=90)) is True

    def test_zero_height_uses_minimal_thresholds(self) -> None:
        """Редактор без системной каретки: фиксированные пороги."""
        detector = FocusChangeDetector()
        detector.note(ctx(x=0, height=0))
        # 20px < 24px — не прыжок
        assert detector.note(ctx(x=20, height=0)) is False
        # 30px > 24px — прыжок
        assert detector.note(ctx(x=50, height=0)) is True

    def test_thresholds_scale_with_height(self) -> None:
        """Крупный шрифт: порог растёт вместе с высотой строки."""
        detector = FocusChangeDetector()
        detector.note(ctx(x=0, height=40))
        # 2.5 * 40 = 100: сдвиг 60px — обычный набор нескольких символов
        assert detector.note(ctx(x=60, height=40)) is False
        # сдвиг 120px — прыжок
        assert detector.note(ctx(x=180, height=40)) is True

    def test_dy_threshold_scales(self) -> None:
        detector = FocusChangeDetector()
        detector.note(ctx(y=0, height=40))
        # порог dy = 40 // 2 = 20: смещение на 10 — не прыжок
        assert detector.note(ctx(y=10, height=40)) is False
        assert detector.note(ctx(y=45, height=40)) is True


class TestFocusMatches:
    def test_equal_contexts(self) -> None:
        assert focus_matches(ctx(), ctx()) is True

    def test_different_hwnd(self) -> None:
        assert focus_matches(ctx(hwnd=1), ctx(hwnd=2)) is False

    def test_different_caret(self) -> None:
        assert focus_matches(ctx(x=0), ctx(x=5)) is False

    def test_unknown_expected_allows(self) -> None:
        """Ожидаемого контекста нет (не Windows) — проверка отключена."""
        assert focus_matches(None, ctx()) is True

    def test_unknown_current_allows(self) -> None:
        """Текущий контекст не читается — не блокируем замену."""
        assert focus_matches(ctx(), None) is True

    def test_both_unknown(self) -> None:
        assert focus_matches(None, None) is True
