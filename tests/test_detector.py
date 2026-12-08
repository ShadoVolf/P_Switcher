"""Тесты детектора раскладки."""

from pswitcher.core.detector import Detector, DetectorConfig, load_bundled_frequencies

FREQ = {
    "en": {"hello": 100, "world": 90, "the": 1000},
    "ru": {"привет": 100, "мир": 90, "пока": 50, "но": 500},
}


def make_detector(**kwargs: object) -> Detector:
    config = DetectorConfig(**kwargs)  # type: ignore[arg-type]
    return Detector(FREQ, config)


class TestDecide:
    def test_wrong_layout_converts(self) -> None:
        assert make_detector().decide("ghbdtn", "en") == "convert"

    def test_wrong_layout_converts_ru(self) -> None:
        assert make_detector().decide("руддщ", "ru") == "convert"

    def test_correct_word_kept(self) -> None:
        assert make_detector().decide("hello", "en") == "keep"

    def test_correct_word_kept_ru(self) -> None:
        assert make_detector().decide("привет", "ru") == "keep"

    def test_unknown_word_kept(self) -> None:
        assert make_detector().decide("qqqq", "en") == "keep"

    def test_short_word_kept(self) -> None:
        assert make_detector().decide("ы", "ru") == "keep"

    def test_case_insensitive_convert(self) -> None:
        assert make_detector().decide("Ghbdtn", "en") == "convert"

    def test_mixed_case_real_word_kept(self) -> None:
        assert make_detector().decide("ПРивет", "ru") == "keep"

    def test_excluded_word_kept(self) -> None:
        assert make_detector(excluded_words=frozenset({"ghbdtn"})).decide("ghbdtn", "en") == "keep"

    def test_identical_after_convert_kept(self) -> None:
        # слово, которое после перекладки не меняется, не трогаем
        assert make_detector().decide("но", "ru") == "keep"

    def test_word_of_other_language_as_is_kept(self) -> None:
        # "мир" набрано в en: as-is не в en-словаре, но и перекладка ("вir") не слово
        assert make_detector().decide("мир", "en") == "keep"


class TestBundledData:
    def test_ru_dictionary_loaded(self) -> None:
        freq = load_bundled_frequencies("ru")
        assert len(freq) >= 40_000
        assert "привет" in freq

    def test_en_dictionary_loaded(self) -> None:
        freq = load_bundled_frequencies("en")
        assert len(freq) >= 40_000
        assert "hello" in freq

    def test_real_detector_converts_ghbdtn(self) -> None:
        d = Detector({lang: load_bundled_frequencies(lang) for lang in ("en", "ru")})
        assert d.decide("ghbdtn", "en") == "convert"
        assert d.decide("Ghbdtn", "en") == "convert"
        assert d.decide("привет", "ru") == "keep"
        assert d.decide("ПРивет", "ru") == "keep"
