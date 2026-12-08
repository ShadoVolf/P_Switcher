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
