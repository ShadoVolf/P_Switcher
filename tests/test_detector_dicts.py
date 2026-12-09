"""Тесты пользовательских частотных словарей (merge_user_frequencies)."""

import tempfile
from pathlib import Path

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
