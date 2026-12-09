"""Офлайн-проверка опечаток по словарю: без интернета, мгновенно.

Кандидаты — все слова на расстоянии одной правки (редакционное
расстояние 1): пропущенная буква (вставка), лишняя (удаление),
неверная (замена), перестановка соседних. Кандидаты фильтруются
по частотному словарю и ранжируются по частоте: самый частотный —
первый. Результат уходит в окно подтверждения (EditSpan, дифф из
textops.compute_edits), редкое слово можно отклонить.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Final, Literal

from pswitcher.core.autoreplace import apply_case_from_source
from pswitcher.core.detector import load_bundled_frequencies
from pswitcher.core.layout import Language
from pswitcher.core.textops import EditSpan, apply_edits, compute_edits

EditKind = Literal["insert", "delete", "substitute", "transpose"]

_ALPHABETS: Final[dict[Language, str]] = {
    "en": "abcdefghijklmnopqrstuvwxyz",
    "ru": "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
}


@dataclasses.dataclass(frozen=True)
class TypoSuggestion:
    """Кандидат исправления слова."""

    word: str  # слово из словаря (lowercase)
    frequency: int
    edit: EditKind


@dataclasses.dataclass(frozen=True)
class SpellingConfig:
    """Настройки офлайн-проверки."""

    #: слова короче не проверяются
    min_word_len: int = 2
    #: сколько кандидатов возвращать
    max_suggestions: int = 3
    #: кандидат предлагается, только если он в `dominance` раз частотнее
    #: набранного слова: в частотных словарях субтитров опечатки тоже
    #: встречаются («пожалуста»), а редкое правильное слово трогать нельзя
    dominance: int = 10


def _candidates(word: str, lang: Language) -> dict[str, EditKind]:
    """Все слова на расстоянии одной правки от `word` (lowercase)."""
    result: dict[str, EditKind] = {}
    alphabet = _ALPHABETS[lang]

    # удаление: лишняя буква
    for i in range(len(word)):
        cand = word[:i] + word[i + 1 :]
        result.setdefault(cand, "delete")

    # перестановка соседних букв
    for i in range(len(word) - 1):
        if word[i] != word[i + 1]:
            cand = word[:i] + word[i + 1] + word[i] + word[i + 2 :]
            result.setdefault(cand, "transpose")

    # замена: неверная буква
    for i in range(len(word)):
        for ch in alphabet:
            if ch != word[i]:
                cand = word[:i] + ch + word[i + 1 :]
                result.setdefault(cand, "substitute")

    # вставка: пропущенная буква
    for i in range(len(word) + 1):
        for ch in alphabet:
            cand = word[:i] + ch + word[i:]
            result.setdefault(cand, "insert")

    result.pop(word, None)  # само слово (после удаления дубля) не кандидат
    return result


class OfflineTypoCorrector:
    """Исправление опечаток по встроенным частотным словарям."""

    def __init__(
        self,
        frequencies: dict[Language, dict[str, int]] | None = None,
        config: SpellingConfig | None = None,
    ) -> None:
        self._freq = frequencies if frequencies is not None else {
            lang: load_bundled_frequencies(lang) for lang in ("en", "ru")
        }
        self._config = config if config is not None else SpellingConfig()

    def is_known(self, word: str, lang: Language) -> bool:
        """Слово есть в словаре (ошибки в нём не ищем)."""
        return word.lower() in self._freq[lang]

    def suggest(
        self, word: str, lang: Language, *, limit: int | None = None
    ) -> list[TypoSuggestion]:
        """Кандидаты исправления, начиная с самого частотного.

        Если набранное слово само есть в словаре (пусть и редкое — опечатки
        в субтитрах тоже частотны), кандидат предлагается только при явном
        превосходстве по частоте (SpellingConfig.dominance).
        """
        limit = limit if limit is not None else self._config.max_suggestions
        lower = word.lower().strip()
        if len(lower) < self._config.min_word_len or not lower.isalpha():
            return []
        freq = self._freq[lang]
        known_freq = freq.get(lower, 0)
        min_freq = known_freq * self._config.dominance
        found: list[TypoSuggestion] = [
            TypoSuggestion(word=cand, frequency=f, edit=edit)
            for cand, edit in _candidates(lower, lang).items()
            if (f := freq.get(cand)) is not None and f >= max(min_freq, 1)
        ]
        found.sort(key=lambda s: (-s.frequency, s.word))
        return found[:limit]

    def correct_word(self, word: str, lang: Language) -> str | None:
        """Лучший кандидат или None (проверка без изменений)."""
        suggestions = self.suggest(word, lang, limit=1)
        return suggestions[0].word if suggestions else None

    def check_text(self, text: str, lang: Language) -> list[EditSpan]:
        """Проверить текст: дифф правок для окна подтверждения."""
        corrected = self._corrected_text(text, lang)
        if corrected is None:
            return []
        return compute_edits(text, corrected)

    def apply_text(self, text: str, edits: list[EditSpan]) -> str:
        """Применить отмеченные правки (галочки окна подтверждения)."""
        return apply_edits(text, edits)

    def _corrected_text(self, text: str, lang: Language) -> str | None:
        """Текст с заменёнными опечатками; None — если замен нет."""

        def replace_token(m: re.Match[str]) -> str:
            token = m.group()
            prefix, core, suffix = _split_token(token)
            if not core or len(core) < self._config.min_word_len:
                return token
            fixed = self.correct_word(core, lang)
            if fixed is None:
                return token
            return prefix + apply_case_from_source(core, fixed) + suffix

        corrected = re.sub(r"\S+", replace_token, text)
        return corrected if corrected != text else None


def _split_token(token: str) -> tuple[str, str, str]:
    """Разбить токен: (не-буквенный префикс, буквенное ядро, не-буквенный суффикс)."""
    start = 0
    end = len(token)
    while start < end and not token[start].isalpha():
        start += 1
    while end > start and not token[end - 1].isalpha():
        end -= 1
    return token[:start], token[start:end], token[end:]
