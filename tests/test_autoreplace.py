"""Тесты vk_map и AutoReplace."""

from pswitcher.core.autoreplace import AutoReplace, _fix_stuck_case, _looks_like_stuck_caps
from pswitcher.core.detector import Detector, DetectorConfig, load_bundled_frequencies
from pswitcher.core.vk_map import vk_to_char, vks_to_word


def _detector() -> Detector:
    freq = {
        "en": load_bundled_frequencies("en"),
        "ru": load_bundled_frequencies("ru"),
    }
    return Detector(freq, DetectorConfig(min_word_len=2))


class TestVkMap:
    def test_en_letters(self) -> None:
        assert vk_to_char(ord("g"), "en") == "g"
        assert vk_to_char(ord("g"), "en", upper=True) == "G"

    def test_ru_letters(self) -> None:
        # physical G → п in Russian
        assert vk_to_char(ord("g"), "ru") == "п"
        assert vk_to_char(ord("h"), "ru") == "р"

    def test_ghbdtn(self) -> None:
        vks = [ord(c) for c in "GHBDTN"]
        assert vks_to_word(vks, "en") == "ghbdtn"
        assert vks_to_word(vks, "ru") == "привет"


class TestStuckCaps:
    def test_detect(self) -> None:
        assert _looks_like_stuck_caps("ПРивет")
        assert not _looks_like_stuck_caps("Привет")
        assert not _looks_like_stuck_caps("привет")
        assert not _looks_like_stuck_caps("ПРИВЕТ")

    def test_fix(self) -> None:
        assert _fix_stuck_case("ПРивет") == "Привет"


class TestAutoReplace:
    def test_convert_ghbdtn(self) -> None:
        ar = AutoReplace(_detector())
        vks = [ord(c) for c in "GHBDTN"]
        r = ar.evaluate(vks, "en")
        assert r.action == "convert"
        assert r.typed == "ghbdtn"
        assert r.replacement == "привет"
        assert r.target_lang == "ru"

    def test_keep_real_word(self) -> None:
        ar = AutoReplace(_detector())
        vks = [ord(c) for c in "HELLO"]
        r = ar.evaluate(vks, "en")
        assert r.action == "none"

    def test_disabled(self) -> None:
        ar = AutoReplace(_detector(), enabled=False)
        vks = [ord(c) for c in "GHBDTN"]
        r = ar.evaluate(vks, "en")
        assert r.action == "none"

    def test_case_preserved(self) -> None:
        ar = AutoReplace(_detector())
        # VK букв всегда 0x41..0x5A; регистр — отдельно
        vks = [ord(c) for c in "GHBDTN"]
        uppers = [True, False, False, False, False, False]
        r = ar.evaluate(vks, "en", uppers=uppers)
        assert r.action == "convert"
        assert r.replacement == "Привет"


class TestStuckCapsEdges:
    def test_short_words_not_stuck(self) -> None:
        assert not _looks_like_stuck_caps("П")
        assert not _looks_like_stuck_caps("Я1")  # одна буква

    def test_non_alpha_kept_in_fix(self) -> None:
        # цифры и знаки не меняются, буквы приводятся к «Первая заглавная»
        assert _fix_stuck_case("пР1веТ9") == "Пр1вет9"


class TestApplyCaseFromSource:
    def test_empty_source_or_target(self) -> None:
        from pswitcher.core.autoreplace import apply_case_from_source

        assert apply_case_from_source("", "привет") == "привет"
        assert apply_case_from_source("Привет", "") == ""

    def test_mixed_pattern(self) -> None:
        from pswitcher.core.autoreplace import apply_case_from_source

        # иНВЕРТИРОВАННЫЙ шаблон: регистр по позициям source
        assert apply_case_from_source("пРивет", "пока") == "пОка"
        # «Первая заглавная» — короткий путь
        assert apply_case_from_source("Привет", "ПОКА") == "Пока"


class TestAutoReplaceEvaluate:
    def test_fix_case_action(self) -> None:
        # «ПРивет» — залипший Caps: фиксируется без смены раскладки
        ar = AutoReplace(_detector())
        vks = [ord(c) for c in "GHBDTN"]
        uppers = [True, True, False, False, False, False]
        r = ar.evaluate(vks, "ru", uppers=uppers)
        assert r.action == "fix_case"
        assert r.replacement == "Привет"
        assert r.target_lang is None

    def test_empty_vks_none(self) -> None:
        ar = AutoReplace(_detector())
        assert ar.evaluate([], "en").action == "none"

    def test_word_shorter_than_min_kept(self) -> None:
        ar = AutoReplace(_detector())
        r = ar.evaluate([ord("A")], "en")
        assert r.action == "none"
