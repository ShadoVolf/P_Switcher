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
from pathlib import Path
from typing import Literal

from pswitcher.core.layout import Language, convert

Decision = Literal["keep", "convert"]

_DATA_FILES: dict[Language, str] = {"en": "en.txt", "ru": "ru.txt"}

#: расширенные словари (FrequencyWords, частота >= 100; см. data/SOURCES.md);
#: файлы необязательны — отсутствие не ошибка, базовые слова важнее
_EXTRA_FILES: dict[Language, str] = {"en": "en_extra.txt", "ru": "ru_extra.txt"}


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
    """Загрузить встроенный частотный словарь языка из пакета.

    Базовый словарь (топ-50k OpenSubtitles) дополняется расширенным
    (en_extra.txt / ru_extra.txt), если тот есть в пакете; слово,
    встречающееся в обоих, получает максимум частот.
    """
    name = _DATA_FILES[language]
    text = (
        resources.files("pswitcher")
        .joinpath("core/data/" + name)
        .read_text(encoding="utf-8")
    )
    frequencies = parse_frequency_text(text)

    extra_name = _EXTRA_FILES[language]
    extra_path = resources.files("pswitcher").joinpath("core/data/" + extra_name)
    if extra_path.is_file():
        extra = parse_frequency_text(
            extra_path.read_text(encoding="utf-8")
        )
        for word, count in extra.items():
            frequencies[word] = max(frequencies.get(word, 0), count)
    return frequencies


def merge_user_frequencies(
    frequencies: dict[Language, dict[str, int]], dict_dir: str | Path
) -> None:
    """Дополнить частотные словари пользовательскими из каталога.

    В каталоге ищутся en.txt и ru.txt (формат «<слово> <частота>»);
    частоты слова складываются со встроенными. Каталог пустой/отсутствует
    или файл не читается — пропускается без ошибки.
    """
    if not dict_dir:
        return
    base = Path(dict_dir)
    if not base.is_dir():
        return
    for lang, name in _DATA_FILES.items():
        try:
            text = (base / name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for word, count in parse_frequency_text(text).items():
            frequencies[lang][word] = frequencies[lang].get(word, 0) + count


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

    def has_word(self, word: str, lang: Language) -> bool:
        """Слово (в любом регистре) известно словарю языка."""
        return word.lower() in self._freq[lang]
