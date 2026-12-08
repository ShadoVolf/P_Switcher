"""Тесты текстовых операций: регистр, транслит, дифф."""

from pswitcher.core.textops import (
    EditSpan,
    apply_edits,
    change_case,
    compute_edits,
    layout_convert_auto,
    transliterate,
)


class TestChangeCase:
    def test_upper(self) -> None:
        assert change_case("Привет Мир", "upper") == "ПРИВЕТ МИР"

    def test_lower(self) -> None:
        assert change_case("ПРИВЕТ Мир", "lower") == "привет мир"

    def test_invert(self) -> None:
        assert change_case("ПрИвЕт", "invert") == "пРиВеТ"

    def test_title(self) -> None:
        assert change_case("привет мир", "title") == "Привет Мир"
        assert change_case("hello world", "title") == "Hello World"

    def test_sentence(self) -> None:
        assert change_case("привет. мир! да", "sentence") == "Привет. Мир! Да"
        assert change_case("HELLO. WORLD", "sentence") == "Hello. World"


class TestTransliterate:
    def test_ru_to_en(self) -> None:
        assert transliterate("привет", "ru_en") == "privet"
        assert transliterate("Москва", "ru_en") == "Moskva"

    def test_en_to_ru(self) -> None:
        assert transliterate("privet", "en_ru") == "привет"
        assert transliterate("shh", "en_ru") == "щ"
        assert transliterate("sh", "en_ru") == "ш"
        assert transliterate("ch", "en_ru") == "ч"
        assert transliterate("zh", "en_ru") == "ж"

    def test_auto_direction(self) -> None:
        assert transliterate("привет") == "privet"
        assert transliterate("privet") == "привет"

    def test_mixed_passthrough(self) -> None:
        assert transliterate("hello 123", "ru_en") == "hello 123"


class TestLayoutConvertAuto:
    def test_en_to_ru(self) -> None:
        assert layout_convert_auto("ghbdtn") == "привет"

    def test_ru_to_en(self) -> None:
        assert layout_convert_auto("руддщ") == "hello"


class TestDiff:
    def test_identical(self) -> None:
        assert compute_edits("hello", "hello") == []

    def test_single_word(self) -> None:
        edits = compute_edits("превет", "привет")
        assert len(edits) == 1
        assert edits[0].original == "превет"
        assert edits[0].replacement == "привет"

    def test_apply_accepted(self) -> None:
        original = "превет мир"
        edits = compute_edits(original, "привет мир")
        assert apply_edits(original, edits) == "привет мир"

    def test_reject_edit(self) -> None:
        original = "превет мир"
        edits = [
            EditSpan(0, 6, "превет", "привет", accepted=False),
            EditSpan(7, 10, "мир", "мир", accepted=True),
        ]
        assert apply_edits(original, edits) == "превет мир"

    def test_multi_word(self) -> None:
        edits = compute_edits("a b c", "a x c")
        assert len(edits) == 1
        assert edits[0].original == "b"
        assert edits[0].replacement == "x"
