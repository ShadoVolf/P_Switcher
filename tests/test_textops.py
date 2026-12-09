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


class TestEdgeCases:
    def test_unknown_case_mode_raises(self) -> None:
        import pytest

        from pswitcher.core.textops import change_case

        with pytest.raises(ValueError):
            change_case("текст", "unknown")  # type: ignore[arg-type]

    def test_title_case_non_alpha_chunk(self) -> None:
        from pswitcher.core.textops import change_case

        # чанк без букв (цифры/знаки) переносится без изменений
        assert change_case("123 привет", "title") == "123 Привет"

    def test_translit_unmapped_chars_kept(self) -> None:
        from pswitcher.core.textops import transliterate

        # цифры и знаки вне таблицы — без изменений
        assert transliterate("привет 2026!", "ru_en") == "privet 2026!"
        assert transliterate("privet 2026!", "en_ru") == "привет 2026!"

    def test_diff_whitespace_only(self) -> None:
        from pswitcher.core.textops import compute_edits

        edits = compute_edits("a  b", "a b")
        assert len(edits) == 1
        assert edits[0].original == "  "
        assert edits[0].replacement == " "

    def test_diff_tail_insert_and_delete(self) -> None:
        from pswitcher.core.textops import apply_edits, compute_edits

        # вставка в конец: привязка к концу original
        edits = compute_edits("конец", "конец текста")
        assert edits and all(e.original == "" for e in edits)
        assert apply_edits("конец", edits) == "конец текста"

        # удаление хвоста
        edits2 = compute_edits("конец текста", "конец")
        assert edits2 and all(e.replacement == "" for e in edits2)
        assert apply_edits("конец текста", edits2) == "конец"

    def test_apply_edits_skips_rejected(self) -> None:
        from pswitcher.core.textops import EditSpan, apply_edits

        result = apply_edits(
            "abcd",
            [
                EditSpan(0, 2, "ab", "AB", accepted=True),
                EditSpan(2, 4, "cd", "CD", accepted=False),
            ],
        )
        assert result == "ABcd"


class TestVkMapGaps:
    def test_unknown_vk_none(self) -> None:
        from pswitcher.core.vk_map import vk_to_char

        # VK вне таблиц (OEM 102 в en/ru нет) — None
        assert vk_to_char(0xE4, "en") is None
        assert vk_to_char(0xE4, "ru") is None

    def test_upper_digit(self) -> None:
        from pswitcher.core.vk_map import vk_to_char

        # цифра: без Shift — цифра; upper в en-таблице нет пары для цифры
        assert vk_to_char(0x30, "en") == "0"
