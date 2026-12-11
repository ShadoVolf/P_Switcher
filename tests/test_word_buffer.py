"""Тесты WordBuffer (платформонезависимая часть хука)."""

from pswitcher.win.keyboard_hook import (
    VK_BACK,
    VK_LCONTROL,
    VK_LEFT,
    VK_LMENU,
    VK_RETURN,
    VK_SHIFT,
    VK_SPACE,
    KeyboardHook,
    SpaceSwallowTracker,
    WordBuffer,
    WordChunk,
)


class TestWordBuffer:
    def test_push_letters(self) -> None:
        # VK for A-Z: 0x41..
        buf = WordBuffer()
        for vk in (0x47, 0x48, 0x42, 0x44, 0x54, 0x4E):  # G H B D T N
            buf.push(vk)
        assert buf.vks == [0x47, 0x48, 0x42, 0x44, 0x54, 0x4E]
        assert buf.length == 6

    def test_backspace(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(0x42)
        buf.push(VK_BACK)
        assert buf.vks == [0x41]

    def test_breaker_returns_and_clears(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(0x42)
        word = buf.on_breaker()
        assert word == WordChunk(vks=[0x41, 0x42], uppers=[False, False])
        assert buf.length == 0

    def test_modifiers_ignored(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(VK_SHIFT)
        buf.push(0x42)
        assert buf.vks == [0x41, 0x42]

    def test_arrow_clears(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(VK_LEFT)
        assert buf.length == 0

    def test_max_len(self) -> None:
        buf = WordBuffer(max_len=3)
        for vk in (0x41, 0x42, 0x43, 0x44):
            buf.push(vk)
        assert buf.vks == [0x42, 0x43, 0x44]

    def test_space_is_breaker_not_pushed(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        # push не добавляет breaker
        buf.push(VK_SPACE)
        assert buf.vks == [0x41]
        word = buf.on_breaker()
        assert word == WordChunk(vks=[0x41], uppers=[False])


class TestFeedBuffer:
    """KeyboardHook._feed_buffer: Ctrl/Alt-сочетания — команды, не слова."""

    def _hook(self) -> KeyboardHook:
        return KeyboardHook()

    def test_plain_typing_fills_buffer(self) -> None:
        hook = self._hook()
        for vk in (0x47, 0x48, 0x42):  # G H B
            assert hook._feed_buffer("down", vk) is None
        assert hook.buffer.vks == [0x47, 0x48, 0x42]

    def test_breaker_returns_word(self) -> None:
        hook = self._hook()
        hook._feed_buffer("down", 0x41)
        assert hook._feed_buffer("down", VK_SPACE) == WordChunk([0x41], [False])
        assert hook.buffer.length == 0

    def test_ctrl_letter_clears_buffer(self) -> None:
        """Ctrl+C посреди слова — команда: слово сбрасывается."""
        hook = self._hook()
        hook._feed_buffer("down", 0x41)
        hook._feed_buffer("down", 0x42)
        hook._feed_buffer("down", VK_LCONTROL)
        assert hook._feed_buffer("down", ord("C")) is None
        assert hook.buffer.length == 0
        hook._feed_buffer("up", VK_LCONTROL)

    def test_ctrl_alt_hotkey_clears_buffer(self) -> None:
        """Ctrl+Alt+L: буква L в буфер не попадает."""
        hook = self._hook()
        hook._feed_buffer("down", 0x41)
        hook._feed_buffer("down", VK_LCONTROL)
        hook._feed_buffer("down", VK_LMENU)
        assert hook._feed_buffer("down", ord("L")) is None
        assert hook.buffer.length == 0
        hook._feed_buffer("up", VK_LCONTROL)
        hook._feed_buffer("up", VK_LMENU)

    def test_shift_typing_kept(self) -> None:
        """Shift+буква — заглавная буква слова, не команда."""
        hook = self._hook()
        hook._feed_buffer("down", VK_SHIFT)
        assert hook._feed_buffer("down", 0x41) is None
        assert hook.buffer.vks == [0x41]
        hook._feed_buffer("up", VK_SHIFT)

    def test_modifiers_released(self) -> None:
        hook = self._hook()
        hook._feed_buffer("down", VK_LCONTROL)
        hook._feed_buffer("up", VK_LCONTROL)
        hook._feed_buffer("down", 0x41)
        assert hook.buffer.vks == [0x41]

    def test_up_events_do_not_fill(self) -> None:
        hook = self._hook()
        assert hook._feed_buffer("up", VK_RETURN) is None
        assert hook.buffer.length == 0


class TestSpaceSwallowTracker:
    """Проглатывание пробела-инициатора автозамены (#24).

    Keydown пробела, запустивший замену, не отдаётся приложению; парный
    keyup тоже проглатывается, чтобы не пришёл «сиротский» WM_KEYUP.
    """

    def _tracker(self) -> SpaceSwallowTracker:
        return SpaceSwallowTracker()

    def test_requested_swallow_passes_through(self) -> None:
        assert self._tracker().decide("down", VK_SPACE, requested=True) is True

    def test_not_requested_passes_through(self) -> None:
        assert self._tracker().decide("down", VK_SPACE, requested=False) is False

    def test_paired_space_up_swallowed(self) -> None:
        t = self._tracker()
        assert t.decide("down", VK_SPACE, requested=True) is True
        # keyup без запроса — проглочен, потому что keydown был проглочен
        assert t.decide("up", VK_SPACE, requested=False) is True
        # ровно один раз: следующий keyup проходит как обычно
        assert t.decide("up", VK_SPACE, requested=False) is False

    def test_other_keys_unaffected(self) -> None:
        t = self._tracker()
        assert t.decide("down", VK_SPACE, requested=True) is True
        # чужие клавиши не глотаются и не сбрасывают ожидание keyup
        assert t.decide("down", 0x41, requested=False) is False
        assert t.decide("up", 0x41, requested=False) is False
        assert t.decide("up", VK_RETURN, requested=False) is False
        assert t.decide("up", VK_SPACE, requested=False) is True

    def test_requested_non_space_not_tracked(self) -> None:
        # запрошенное проглатывание чужой клавиши не включает ожидание keyup
        t = self._tracker()
        assert t.decide("down", VK_RETURN, requested=True) is True
        assert t.decide("up", VK_RETURN, requested=False) is False

    def test_typing_after_swallowed_space(self) -> None:
        """Печать сразу после проглоченного пробела: keyup ждёт своё."""
        t = self._tracker()
        t.decide("down", VK_SPACE, requested=True)
        t.decide("down", 0x47, requested=False)
        t.decide("up", 0x47, requested=False)
        assert t.decide("up", VK_SPACE, requested=False) is True

    def test_autorepeat_downs_swallowed_until_keyup(self) -> None:
        """Autorepeat-keydown удержанного пробела не доходит до приложения.

        Иначе редактор получал повторы нажатия, чей первый keydown съеден:
        состояние клавиши у приложения ломается (#36).
        """
        t = self._tracker()
        assert t.decide("down", VK_SPACE, requested=True) is True
        # удержание: повторы
        assert t.decide("down", VK_SPACE, requested=False) is True
        assert t.decide("down", VK_SPACE, requested=False) is True
        assert t.decide("up", VK_SPACE, requested=False) is True
        # ожидание закрыто: следующее нажатие живёт обычной жизнью
        assert t.decide("down", VK_SPACE, requested=False) is False
        assert t.decide("up", VK_SPACE, requested=False) is False

    def test_lost_keyup_self_heals_on_next_press(self) -> None:
        """Keyup потерялся (система перевесила хук) — следующее нажатие
        пробела закрывает ожидание: застрявший флаг не глотает ввод вечно."""
        t = self._tracker()
        t.decide("down", VK_SPACE, requested=True)  # keyup потерялся
        # пользователь жмёт пробел снова (без автозамены)
        assert t.decide("down", VK_SPACE, requested=False) is True  # застрявшее ожидание
        assert t.decide("up", VK_SPACE, requested=False) is True  # закрылось
        # всё чисто: дальше пробелы проходят как обычно
        assert t.decide("down", VK_SPACE, requested=False) is False
        assert t.decide("up", VK_SPACE, requested=False) is False


class TestFocusAwareBuffer:
    """Сброс буфера слова по смене фокуса/прыжку каретки (#38)."""

    def test_field_switch_clears_buffer(self) -> None:
        """Клик в другое поле: в слове только символы после клика."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), (11, 0, 0, 16))
        hook._feed_buffer("down", ord("B"), (11, 8, 0, 16))
        # клик в поле «Тема» — другой hwnd фокуса
        hook._feed_buffer("down", ord("C"), (77, 0, 0, 16))
        word = hook._feed_buffer("down", VK_SPACE, (77, 8, 0, 16))
        assert word == WordChunk([ord("C")], [False])

    def test_breaker_right_after_click_returns_no_word(self) -> None:
        """Пробел сразу после клика не отдаёт слово «до клика»."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), (11, 0, 0, 16))
        word = hook._feed_buffer("down", VK_SPACE, (77, 0, 0, 16))
        assert word is None  # буфер сброшен, on_breaker вернул пусто

    def test_caret_jump_inside_same_field_clears_buffer(self) -> None:
        """Клик внутри того же поля: каретка прыгнула — буфер сброшен."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), (11, 0, 0, 16))
        hook._feed_buffer("down", ord("B"), (11, 8, 0, 16))
        # клик на 200px правее/другой строкой — прыжок каретки
        hook._feed_buffer("down", ord("C"), (11, 200, 40, 16))
        word = hook._feed_buffer("down", VK_SPACE, (11, 208, 40, 16))
        assert word == WordChunk([ord("C")], [False])

    def test_typing_shift_does_not_clear_buffer(self) -> None:
        """Обычный набор (каретка ползёт на символ) буфер не трогает."""
        hook = KeyboardHook()
        for i, vk in enumerate([ord("A"), ord("B"), ord("C")]):
            hook._feed_buffer("down", vk, (11, i * 8, 0, 16))
        word = hook._feed_buffer("down", VK_SPACE, (11, 24, 0, 16))
        assert word == WordChunk([ord("A"), ord("B"), ord("C")], [False, False, False])

    def test_backspace_shift_does_not_clear_buffer(self) -> None:
        """Backspace двигает каретку назад на символ — это не «прыжок»."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), (11, 16, 0, 16))
        hook._feed_buffer("down", ord("B"), (11, 24, 0, 16))
        hook._feed_buffer("down", VK_BACK, (11, 16, 0, 16))
        hook._feed_buffer("down", ord("C"), (11, 24, 0, 16))
        word = hook._feed_buffer("down", VK_SPACE, (11, 32, 0, 16))
        assert word == WordChunk([ord("A"), ord("C")], [False, False])

    def test_unknown_focus_keeps_buffer(self) -> None:
        """Контекст недоступен (не Windows) — буфер живёт как раньше."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), (11, 0, 0, 16))
        hook._feed_buffer("down", ord("B"), None)
        hook._feed_buffer("down", ord("C"), (11, 16, 0, 16))
        word = hook._feed_buffer("down", VK_SPACE, (11, 24, 0, 16))
        assert word == WordChunk([ord("A"), ord("B"), ord("C")], [False, False, False])

    def test_none_then_context_is_first_note(self) -> None:
        """После «неизвестно» первое успешное чтение — не смена фокуса."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), None)
        hook._feed_buffer("down", ord("B"), (11, 0, 0, 16))
        word = hook._feed_buffer("down", VK_SPACE, (11, 8, 0, 16))
        assert word == WordChunk([ord("A"), ord("B")], [False, False])

    def test_line_change_without_enter_clears_buffer(self) -> None:
        """Клик на другую строку без Enter — буфер сброшен."""
        hook = KeyboardHook()
        hook._feed_buffer("down", ord("A"), (11, 0, 0, 16))
        hook._feed_buffer("down", ord("B"), (11, 8, 20, 16))
        word = hook._feed_buffer("down", VK_SPACE, (11, 16, 20, 16))
        assert word == WordChunk([ord("B")], [False])


class TestCaseAwareBuffer:
    """Регистр каждой буквы (Shift/Caps) живёт в слове рядом с VK (#42).

    Без него автозамена видела слово в нижнем регистре и печатала замену
    строчными буквами: «Привет» -> «привет», «ПРИВЕТ» -> «привет».
    """

    def test_push_upper_flag_tracked(self) -> None:
        buf = WordBuffer()
        buf.push(0x41, upper=True)
        buf.push(0x42)
        chunk = buf.on_breaker()
        assert chunk == WordChunk(vks=[0x41, 0x42], uppers=[True, False])

    def test_backspace_pops_flag(self) -> None:
        buf = WordBuffer()
        buf.push(0x41, upper=True)
        buf.push(0x42)
        buf.push(VK_BACK)
        assert buf.on_breaker() == WordChunk(vks=[0x41], uppers=[True])

    def test_max_len_trims_flag(self) -> None:
        buf = WordBuffer(max_len=2)
        buf.push(0x41, upper=True)
        buf.push(0x42)
        buf.push(0x43)
        assert buf.on_breaker() == WordChunk(vks=[0x42, 0x43], uppers=[False, False])

    def test_uppers_property_copies(self) -> None:
        buf = WordBuffer()
        buf.push(0x41, upper=True)
        uppers = buf.uppers
        uppers.append(False)
        assert buf.uppers == [True]

    def test_feed_buffer_shift_marks_upper(self) -> None:
        hook = self._hook()
        hook._feed_buffer("down", VK_SHIFT)
        hook._feed_buffer("down", 0x41)
        hook._feed_buffer("up", VK_SHIFT)
        hook._feed_buffer("down", 0x42)
        assert hook._feed_buffer("down", VK_SPACE) == WordChunk(
            vks=[0x41, 0x42], uppers=[True, False]
        )

    def test_feed_buffer_caps_marks_upper(self) -> None:
        """CapsLock без Shift: буквы заглавные (тумблер подменён в тестах)."""
        hook = KeyboardHook(caps_query=lambda: True)
        hook._feed_buffer("down", 0x41)
        hook._feed_buffer("down", 0x42)
        assert hook._feed_buffer("down", VK_SPACE) == WordChunk(
            vks=[0x41, 0x42], uppers=[True, True]
        )

    def test_feed_buffer_caps_with_shift_is_lower(self) -> None:
        """Shift XOR Caps: при включённом Caps и зажатом Shift — строчные."""
        hook = KeyboardHook(caps_query=lambda: True)
        hook._feed_buffer("down", VK_SHIFT)
        hook._feed_buffer("down", 0x41)
        assert hook._feed_buffer("down", VK_SPACE) == WordChunk(
            vks=[0x41], uppers=[False]
        )

    def test_feed_buffer_caps_released_mid_word(self) -> None:
        """Caps выключили посреди слова: буквы после — строчные."""
        state = {"caps": True}
        hook = KeyboardHook(caps_query=lambda: state["caps"])
        hook._feed_buffer("down", 0x41)
        state["caps"] = False
        hook._feed_buffer("down", 0x42)
        assert hook._feed_buffer("down", VK_SPACE) == WordChunk(
            vks=[0x41, 0x42], uppers=[True, False]
        )

    def _hook(self) -> KeyboardHook:
        return KeyboardHook()
