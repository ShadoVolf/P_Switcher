"""Тесты словарей: пользовательские (merge) и расширенные (extra)."""

import tempfile
from importlib import resources
from pathlib import Path
from typing import ClassVar

from pswitcher.core.detector import (
    Detector,
    DetectorConfig,
    merge_user_frequencies,
    parse_frequency_text,
)


def _write_dict(tmp: Path, name: str, lines: list[str]) -> None:
    (tmp / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


class TestMergeUserFrequencies:
    def test_empty_dir_path_is_noop(self) -> None:
        freq = {"en": {"hello": 10}, "ru": {"мир": 5}}
        merge_user_frequencies(freq, "")
        assert freq == {"en": {"hello": 10}, "ru": {"мир": 5}}

    def test_missing_dir_is_noop(self) -> None:
        freq = {"en": {"hello": 10}, "ru": {"мир": 5}}
        merge_user_frequencies(freq, Path(tempfile.gettempdir()) / "no-such-dir-xyz")
        assert freq == {"en": {"hello": 10}, "ru": {"мир": 5}}

    def test_user_words_added_and_merged(self, tmp_path: Path) -> None:
        _write_dict(tmp_path, "en.txt", ["hello 5", "zzip 3"])
        _write_dict(tmp_path, "ru.txt", ["мир 7"])
        freq = {"en": {"hello": 10}, "ru": {"мир": 5}}
        merge_user_frequencies(freq, tmp_path)
        assert freq["en"]["hello"] == 15  # частоты складываются
        assert freq["en"]["zzip"] == 3  # новое слово добавлено
        assert freq["ru"]["мир"] == 12

    def test_broken_file_is_skipped(self, tmp_path: Path) -> None:
        (tmp_path / "en.txt").write_bytes(b"\xff\xfe\x00broken")
        freq = {"en": {"hello": 10}, "ru": {}}
        merge_user_frequencies(freq, tmp_path)
        assert freq["en"]["hello"] == 10

    def test_merged_words_affect_detector(self, tmp_path: Path) -> None:
        # без пользовательского словаря «ghbdtn» перекладывается в «привет»;
        # после добавления в en-словарь детектор его больше не трогает
        _write_dict(tmp_path, "en.txt", ["ghbdtn 100"])
        freq = {"en": {"hello": 100}, "ru": {"привет": 100}}
        merge_user_frequencies(freq, tmp_path)
        detector = Detector(freq, DetectorConfig())
        assert detector.decide("ghbdtn", "en") == "keep"


class TestParseFrequencyTextEdgeCases:
    def test_broken_lines_skipped(self) -> None:
        text = "hello 10\nhello\nhello abc\n  \nworld 20\n"
        assert parse_frequency_text(text) == {"hello": 10, "world": 20}


class TestExtraDictionaries:
    """Расширенные словари *_extra.txt (FrequencyWords, порог 100)."""

    #: границы «настоящего» слова в extra-словарях
    ALPHABETS: ClassVar[dict[str, set[str]]] = {
        "en": set("abcdefghijklmnopqrstuvwxyz"),
        "ru": set("абвгдеёжзийклмнопрстуфхцчшщъыьэюя"),
    }
    MIN_FREQ: ClassVar[int] = 100

    def _read_pairs(self, name: str) -> list[tuple[str, int]]:
        text = (
            resources.files("pswitcher")
            .joinpath("core/data/" + name)
            .read_text(encoding="utf-8")
        )
        pairs = []
        for line in text.splitlines():
            word, freq = line.split()
            pairs.append((word, int(freq)))
        return pairs

    def test_en_extra_purity(self) -> None:
        alpha = self.ALPHABETS["en"]
        for word, freq in self._read_pairs("en_extra.txt"):
            assert len(word) >= 2, word
            assert set(word) <= alpha, word
            assert freq >= self.MIN_FREQ, (word, freq)

    def test_ru_extra_purity(self) -> None:
        alpha = self.ALPHABETS["ru"]
        for word, freq in self._read_pairs("ru_extra.txt"):
            assert len(word) >= 2, word
            assert set(word) <= alpha, word
            assert freq >= self.MIN_FREQ, (word, freq)

    def test_extra_disjoint_from_base(self) -> None:
        # extra — только слова, которых нет в базовом топ-50k
        for lang in ("en", "ru"):
            base = {word for word, _ in self._read_pairs(f"{lang}.txt")}
            extra_words = {word for word, _ in self._read_pairs(f"{lang}_extra.txt")}
            assert extra_words.isdisjoint(base)

    def test_bundled_load_includes_extra(self) -> None:
        # load_bundled_frequencies склеивает базу и extra
        from pswitcher.core.detector import load_bundled_frequencies

        for lang in ("en", "ru"):
            base_only = parse_frequency_text(
                resources.files("pswitcher")
                .joinpath(f"core/data/{lang}.txt")
                .read_text(encoding="utf-8")
            )
            merged = load_bundled_frequencies(lang)
            extra_word = self._read_pairs(f"{lang}_extra.txt")[0][0]
            assert len(merged) > len(base_only)
            assert extra_word in merged

    def test_extra_words_reachable_by_detector(self) -> None:
        # слово из extra-словаря реально влияет на решение детектора
        from pswitcher.core.detector import load_bundled_frequencies
        from pswitcher.core.layout import convert

        freq = {lang: load_bundled_frequencies(lang) for lang in ("en", "ru")}
        detector = Detector(freq, DetectorConfig())
        word = self._read_pairs("ru_extra.txt")[0][0]
        # слово есть в ru-словаре и не является словом en-раскладки
        typed_en = convert(word, "ru", "en")
        assert word in freq["ru"]
        assert typed_en not in freq["en"]
        # набранное в en-раскладке слово перекладывается в ru
        assert detector.decide(typed_en, "en") == "convert"
        # ...а само слово в ru-раскладке не трогается
        assert detector.decide(word, "ru") == "keep"
