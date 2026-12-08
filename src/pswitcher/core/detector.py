"""Детектор раскладки: стоит ли перекладывать набранное слово.

Решение принимается по встроенным частотным словарям (core/data):
- если слово как набрано -- реальное слово текущей раскладки, не трогаем;
- иначе, если после перекладки получается реальное слово другой раскладки --
  перекладываем;
- во всех остальных случаях не трогаем (имена, жаргон, аббревиатуры,
  слова, одинаковые в обеих раскладках).
"""

from __future__ import annotations

import dataclasses
from importlib import resources
from typing import Literal

from pswitcher.core.layout import Language, convert

Decision = Literal["keep", "convert"]

_DATA_FILES: dict[Language, str] = {"en": "en.txt", "ru": "ru.txt"}


def parse_frequency_text(text: str) -> dict[str, int]:
    """Разобрать текст формата '<слово> <частота>' (одна строка -- одно слово)."""
    result: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        result[parts[0].lower()] = int(parts[1])
    return result


def load_bundled_frequencies(language: Language) -> dict[str, int]:
    """Загрузить встроенный частотный словарь языка из пакета."""
    name = _DATA_FILES[language]
    text = (
        resources.files("pswitcher")
        .joinpath("core/data/" + name)
        .read_text(encoding="utf-8")
    )
    return parse_frequency_text(text)


@dataclasses.dataclass(frozen=True)
class DetectorConfig:
    """Настройки детектора."""

    #: слова короче этого не перекладываются
    min_word_len: int = 2
    #: слова, которые детектор не трогает никогда
    excluded_words: frozenset[str] = frozenset()


class Detector:
    """Решает по набранному слову и текущей раскладке: оставить или перекладывать."""

    def __init__(
        self,
        frequencies: dict[Language, dict[str, int]],
        config: DetectorConfig | None = None,
    ) -> None:
        self._freq = frequencies
        self._config = config if config is not None else DetectorConfig()

    def decide(self, word: str, current: Language) -> Decision:
        """Решение для набранного слова при текущей раскладке `current`.

        Регистр не влияет на решение: проверка и перекладка идут по lower().
        """
        if len(word) < self._config.min_word_len:
            return "keep"
        lower = word.lower()
        if lower in self._config.excluded_words:
            return "keep"
        if lower in self._freq[current]:
            return "keep"
        target: Language = "ru" if current == "en" else "en"
        converted = convert(lower, current, target)
        if converted == lower:
            return "keep"
        if converted in self._freq[target]:
            return "convert"
        return "keep"
