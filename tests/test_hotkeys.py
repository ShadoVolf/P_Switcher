"""Тесты хоткеев: разбор спеков, матчинг событий, конфликты, тогглер."""

import pytest

from pswitcher.core.hotkeys import (
    KEY_NAMES,
    Hotkey,
    HotkeyError,
    HotkeyMatcher,
    SelectionToggler,
    find_conflicts,
    parse_hotkeys,
)


class TestParse:
    def test_plain_key(self) -> None:
        assert Hotkey.parse("Pause") == Hotkey(vk=KEY_NAMES["pause"], modifiers=frozenset())

    def test_case_insensitive(self) -> None:
        assert Hotkey.parse("pause") == Hotkey.parse("PAUSE")

    def test_with_modifiers(self) -> None:
        hk = Hotkey.parse("Ctrl+Alt+Insert")
        assert hk.vk == KEY_NAMES["insert"]
        assert hk.modifiers == {"ctrl", "alt"}
        assert not hk.solo_release

    def test_shift_pause(self) -> None:
        hk = Hotkey.parse("Shift+Pause")
        assert hk.vk == KEY_NAMES["pause"]
        assert hk.modifiers == {"shift"}

    def test_rcontrol_solo(self) -> None:
        hk = Hotkey.parse("RControl")
        assert hk.vk == KEY_NAMES["rcontrol"]
        assert hk.solo_release
        assert hk.modifiers == frozenset()

    @pytest.mark.parametrize(
        "spec",
        ["", "   ", "Pause++", "Unknown", "Ctrl+Wrong", "Pause+Ctrl"],
    )
    def test_invalid(self, spec: str) -> None:
        with pytest.raises(HotkeyError):
            Hotkey.parse(spec)

    def test_to_spec_roundtrip(self) -> None:
        for spec in ("Pause", "Shift+Pause", "Ctrl+Alt+Insert", "RControl"):
            assert Hotkey.parse(spec).to_spec() == spec

    def test_parse_hotkeys_skips_none(self) -> None:
        result = parse_hotkeys({"a": "Pause", "b": None})
        assert "b" not in result
        assert "a" in result


class TestConflicts:
    def test_no_conflicts(self) -> None:
        hotkeys = parse_hotkeys({"a": "Pause", "b": "Shift+Pause", "c": "Insert"})
        assert find_conflicts(hotkeys) == {}

    def test_conflict_detected(self) -> None:
        hotkeys = parse_hotkeys({"first": "Pause", "second": "Pause"})
        conflicts = find_conflicts(hotkeys)
        assert "Pause" in conflicts
        assert sorted(conflicts["Pause"]) == ["first", "second"]

    def test_case_and_space_spec_variants_conflict(self) -> None:
        hotkeys = parse_hotkeys({"a": "Ctrl+Alt+Insert", "b": "ctrl + alt + insert"})
        assert find_conflicts(hotkeys)


def _feed(matcher: HotkeyMatcher, *pairs: tuple[str, int]) -> list[str | None]:
    return [matcher.on_key(kind, vk) for kind, vk in pairs]


def _default_hotkeys() -> dict[str, Hotkey]:
    return parse_hotkeys(
        {
            "convert_last_word": "Pause",
            "convert_selection": "Shift+Pause",
            "switch_layout": "RControl",
            "toggle_autoreplace": "Ctrl+Alt+Insert",
        }
    )


class TestMatcher:
    def test_pause_fires(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["pause"]) == "convert_last_word"

    def test_shift_pause_fires(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["shift"]) is None
        assert m.on_key("down", KEY_NAMES["pause"]) == "convert_selection"

    def test_pause_without_shift_is_last_word(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["pause"]) == "convert_last_word"

    def test_ctrl_alt_insert(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["lctrl"]) is None
        assert m.on_key("down", KEY_NAMES["lalt"]) is None
        assert m.on_key("down", KEY_NAMES["insert"]) == "toggle_autoreplace"

    def test_left_ctrl_insert_not_fires(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["lctrl"]) is None
        assert m.on_key("down", KEY_NAMES["insert"]) is None  # нет alt

    def test_rcontrol_solo_on_release(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["rcontrol"]) is None
        assert m.on_key("up", KEY_NAMES["rcontrol"]) == "switch_layout"

    def test_rcontrol_with_arrow_not_fires(self) -> None:
        """Правый Ctrl + стрелка (навигация по словам) — не переключение."""
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["rcontrol"]) is None
        assert m.on_key("down", KEY_NAMES["left"]) is None
        assert m.on_key("up", KEY_NAMES["rcontrol"]) is None

    def test_rcontrol_with_other_modifier_not_fires(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["rcontrol"]) is None
        assert m.on_key("down", KEY_NAMES["shift"]) is None
        assert m.on_key("up", KEY_NAMES["rcontrol"]) is None
        assert m.on_key("up", KEY_NAMES["shift"]) is None

    def test_keyup_regular_not_fires(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("up", KEY_NAMES["pause"]) is None

    def test_repeated_press(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        assert m.on_key("down", KEY_NAMES["pause"]) == "convert_last_word"
        assert m.on_key("up", KEY_NAMES["pause"]) is None
        assert m.on_key("down", KEY_NAMES["pause"]) == "convert_last_word"

    def test_set_hotkeys_without_restart(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        new = parse_hotkeys({"convert_last_word": "F9"})
        assert m.set_hotkeys(new) == []
        assert m.on_key("down", KEY_NAMES["pause"]) is None
        assert m.on_key("down", KEY_NAMES["f9"]) == "convert_last_word"

    def test_set_hotkeys_reports_conflicts(self) -> None:
        m = HotkeyMatcher(_default_hotkeys())
        new = parse_hotkeys({"a": "Pause", "b": "Pause"})
        assert "Pause" in m.set_hotkeys(new)[0] or m.set_hotkeys(new)


class TestSelectionToggler:
    def test_first_press_converts(self) -> None:
        t = SelectionToggler()
        assert t.convert("ghbdtn", "привет") == "привет"

    def test_second_press_restores(self) -> None:
        t = SelectionToggler()
        assert t.convert("ghbdtn", "привет") == "привет"
        assert t.convert("привет", "ghbdtn") == "ghbdtn"

    def test_third_press_converts_again(self) -> None:
        t = SelectionToggler()
        t.convert("ghbdtn", "привет")
        t.convert("привет", "ghbdtn")
        assert t.convert("ghbdtn", "привет") == "привет"

    def test_other_text_starts_new_cycle(self) -> None:
        t = SelectionToggler()
        t.convert("ghbdtn", "привет")
        assert t.convert("руддщ", "hello") == "hello"

    def test_reset(self) -> None:
        t = SelectionToggler()
        t.convert("ghbdtn", "привет")
        t.reset()
        assert t.convert("ghbdtn", "привет") == "привет"
