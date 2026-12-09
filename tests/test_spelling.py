"""Тесты офлайн-проверки опечаток: превет -> привет и др."""

import dataclasses

import pytest

from pswitcher.core.layout import Language
from pswitcher.core.spelling import (
    OfflineTypoCorrector,
    SpellingConfig,
)

# компактные словари для детерминированных тестов ранжирования
FREQ: dict[Language, dict[str, int]] = {
    "en": {"hello": 1000, "help": 500, "hell": 10, "world": 900},
    "ru": {"привет": 1000, "прививка": 5, "право": 700, "мир": 800, "море": 50},
}


@pytest.fixture
def corrector() -> OfflineTypoCorrector:
    return OfflineTypoCorrector(dict(FREQ))


@pytest.fixture
def real_corrector() -> OfflineTypoCorrector:
    """На встроенных словарях (~48 тыс. слов)."""
    return OfflineTypoCorrector()


class TestBundledDictionaries:
    def test_prevet_to_privet(self, real_corrector) -> None:
        """Критерий из issue: превет -> привет."""
        assert real_corrector.correct_word("превет", "ru") == "привет"

    def test_pozhalusta_to_pozhalujsta(self, real_corrector) -> None:
        """Критерий из issue: пожалуста -> пожалуйста."""
        assert real_corrector.correct_word("пожалуста", "ru") == "пожалуйста"

    def test_helo_suggests_dictionary_words(self, real_corrector) -> None:
        """helo: все кандидаты — частотные слова расстояния 1 (help/hell/hello)."""
        words = [s.word for s in real_corrector.suggest("helo", "en", limit=3)]
        assert words
        assert "hello" in words
        assert all(w in ("hello", "help", "hell") for w in words)


class TestEditKinds:
    def test_missing_letter_insert(self, corrector) -> None:
        # пропущена буква: helo -> hello
        assert corrector.correct_word("helo", "en") == "hello"

    def test_extra_letter_delete(self, real_corrector) -> None:
        # лишняя буква: привеет -> привет
        assert real_corrector.correct_word("привеет", "ru") == "привет"

    def test_wrong_letter_substitute(self, corrector) -> None:
        # неверная буква: helbo -> hello (замена b на l)
        assert corrector.correct_word("helbo", "en") == "hello"

    def test_transpose(self, real_corrector) -> None:
        # перестановка: првиет -> привет
        assert real_corrector.correct_word("првиет", "ru") == "привет"


class TestRanking:
    def test_most_frequent_first(self, corrector) -> None:
        # helo: hello(1000), hell(10) — оба на расстоянии 1
        suggestions = corrector.suggest("helo", "en")
        assert suggestions[0].word == "hello"
        assert suggestions[0].frequency == 1000

    def test_rare_known_word_corrected_when_candidate_dominates(self, corrector) -> None:
        # редкое слово словаря исправляется, если кандидат многократно частотнее:
        # hell(10) -> hello(1000)
        assert corrector.correct_word("hell", "en") == "hello"

    def test_limit_suggestions(self, corrector) -> None:
        assert len(corrector.suggest("helo", "en", limit=1)) == 1
        assert len(corrector.suggest("helo", "en")) <= SpellingConfig().max_suggestions

    def test_correct_word_no_suggestions(self, corrector) -> None:
        assert corrector.suggest("hello", "en") == []

    def test_unknown_word_no_suggestions(self, corrector) -> None:
        assert corrector.suggest("zzzzzz", "en") == []

    def test_short_word_skipped(self, corrector) -> None:
        assert corrector.suggest("a", "en") == []

    def test_non_alpha_skipped(self, corrector) -> None:
        assert corrector.suggest("abc123", "en") == []

    def test_case_insensitive(self, corrector) -> None:
        assert corrector.correct_word("HELO", "en") == "hello"


class TestCheckText:
    def test_text_edits(self, corrector) -> None:
        edits = corrector.check_text("helo world", "en")
        assert len(edits) == 1
        assert edits[0].original == "helo"
        assert edits[0].replacement == "hello"

    def test_clean_text_no_edits(self, corrector) -> None:
        assert corrector.check_text("hello мир", "en") == []

    def test_punctuation_preserved(self, corrector) -> None:
        edits = corrector.check_text("helo, world!", "en")
        assert edits[0].original == "helo,"
        assert edits[0].replacement == "hello,"

    def test_case_preserved(self, corrector) -> None:
        edits = corrector.check_text("Helo world", "en")
        assert edits[0].original == "Helo"
        assert edits[0].replacement == "Hello"

    def test_multiple_edits(self, corrector) -> None:
        edits = corrector.check_text("helo wrold", "en")
        assert len(edits) == 2

    def test_apply_edits_and_reject(self, corrector) -> None:
        text = "helo world"
        edits = corrector.check_text(text, "en")
        assert corrector.apply_text(text, edits) == "hello world"
        # отклонённая правка не применяется
        rejected = [dataclasses.replace(e, accepted=False) for e in edits]
        assert corrector.apply_text(text, rejected) == "helo world"

    def test_russian(self, corrector) -> None:
        # правильные слова не трогаются
        assert corrector.check_text("привет мир", "ru") == []


class TestRealDictionary:
    def test_russian_common_typos(self, real_corrector) -> None:
        """Опечатки на расстоянии 1 в частотных словах."""
        assert real_corrector.correct_word("превет", "ru") == "привет"
        assert real_corrector.correct_word("пожалуста", "ru") == "пожалуйста"

    def test_transposition_real(self, real_corrector) -> None:
        # перестановка букв: првиет -> привет
        assert real_corrector.correct_word("првиет", "ru") == "привет"

    def test_extra_letter_real(self, real_corrector) -> None:
        # лишняя буква: привеет -> привет
        assert real_corrector.correct_word("привеет", "ru") == "привет"
