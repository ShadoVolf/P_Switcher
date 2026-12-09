"""Тесты карты раскладок и конвертации строк."""

from pswitcher.core.layout import EN_RU_MAP, RU_EN_MAP, convert


class TestWords:
    def test_ghbdtn_to_privet(self) -> None:
        assert convert("ghbdtn", "en", "ru") == "привет"

    def test_privet_to_ghbdtn(self) -> None:
        assert convert("привет", "ru", "en") == "ghbdtn"

    def test_uppercase(self) -> None:
        assert convert("GHBDTN", "en", "ru") == "ПРИВЕТ"

    def test_mixed_case(self) -> None:
        assert convert("ПРивет", "ru", "en") == "GHbdtn"

    def test_foreign_alphabet_passthrough(self) -> None:
        # латиница конвертируется, кириллица внутри "английского" текста остаётся
        assert convert("pРИВЕТ", "en", "ru") == "зРИВЕТ"


class TestSymbols:
    def test_shifted_digits_en_ru(self) -> None:
        assert convert("@#$%^&*", "en", "ru") == '"№;%:?*'

    def test_shifted_digits_ru_en(self) -> None:
        assert convert('"№;%:?', "ru", "en") == "@#$%^&"

    def test_brackets(self) -> None:
        assert convert("[{}]", "en", "ru") == "хХЪъ"

    def test_letters_brackets_ru_en(self) -> None:
        # хъ = [] (без Shift), ХЪ = {} (с Shift)
        assert convert("хъХЪ", "ru", "en") == "[]{}"

    def test_digits_unchanged(self) -> None:
        assert convert("1234567890-=", "en", "ru") == "1234567890-="

    def test_unknown_passthrough(self) -> None:
        assert convert("øü§", "en", "ru") == "øü§"

    def test_space_and_newline_unchanged(self) -> None:
        assert convert("gh bd\ntn", "en", "ru") == "пр ив\nет"


class TestRoundtrip:
    def test_every_mapped_char_roundtrips(self) -> None:
        for en, ru in EN_RU_MAP.items():
            assert convert(en, "en", "ru") == ru
            assert convert(ru, "ru", "en") == en

    def test_reverse_map_is_inverse(self) -> None:
        assert RU_EN_MAP == {v: k for k, v in EN_RU_MAP.items()}  # noqa: SIM300

    def test_same_language_identity(self) -> None:
        text = "abc ABC 123 !@# привет ПРИВЕТ"
        assert convert(text, "en", "en") == text
        assert convert(text, "ru", "ru") == text


class TestHelpers:
    def test_convert_to_russian(self) -> None:
        from pswitcher.core.layout import convert_to_russian

        assert convert_to_russian("ghbdtn") == "привет"
        # символы вне карты переносятся как есть
        assert convert_to_russian("привет 123") == "привет 123"

    def test_convert_to_english(self) -> None:
        from pswitcher.core.layout import convert_to_english

        assert convert_to_english("руддщ") == "hello"
        assert convert_to_english("hello 456") == "hello 456"
