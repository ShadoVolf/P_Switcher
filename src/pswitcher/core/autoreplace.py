"""Автозамена слова по разделителю: детектор + конвертация + регистр.

Платформонезависимый слой: на вход — VK-слово и текущая раскладка,
на выход — решение и строка для печати (или None).
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Literal

from pswitcher.core.detector import Detector
from pswitcher.core.layout import Language, convert
from pswitcher.core.vk_map import vks_to_word

logger = logging.getLogger(__name__)

Action = Literal["none", "convert", "fix_case"]


@dataclasses.dataclass(frozen=True)
class ReplaceResult:
    """Результат разбора набранного слова."""

    action: Action
    #: текст, как его «видит» текущая раскладка
    typed: str
    #: что печатать вместо typed (без разделителя); None если action=none
    replacement: str | None
    #: целевая раскладка после convert (для переключения OS-раскладки)
    target_lang: Language | None = None


def _looks_like_stuck_caps(word: str) -> bool:
    """«ПРивет» при случайном Caps/Shift: смешанный регистр не Title.

    Не трогаем: all-lower, ALL-CAPS, Title (Xxxxx).
    """
    if len(word) < 2:
        return False
    letters = [c for c in word if c.isalpha()]
    if len(letters) < 2:
        return False
    n_upper = sum(1 for c in letters if c.isupper())
    n_lower = len(letters) - n_upper
    if n_lower == 0 or n_upper == 0:
        return False
    # Title: первая upper, остальные lower
    if letters[0].isupper() and all(c.islower() for c in letters[1:]):
        return False
    return True


def _fix_stuck_case(word: str) -> str:
    """ПРивет → Привет; пРИВЕТ → Привет (первая upper, остальные lower)."""
    letters = list(word)
    out: list[str] = []
    first_alpha = True
    for ch in letters:
        if ch.isalpha():
            if first_alpha:
                out.append(ch.upper())
                first_alpha = False
            else:
                out.append(ch.lower())
        else:
            out.append(ch)
    return "".join(out)


def apply_case_from_source(source: str, target: str) -> str:
    """Перенести регистровый шаблон source на target."""
    if not source or not target:
        return target
    if source.isupper():
        return target.upper()
    if source.islower():
        return target.lower()
    if source[0].isupper() and source[1:].islower():
        return target[:1].upper() + target[1:].lower()
    out: list[str] = []
    for i, ch in enumerate(target):
        if i < len(source) and source[i].isupper():
            out.append(ch.upper())
        else:
            out.append(ch.lower())
    return "".join(out)


class AutoReplace:
    """Решает, нужно ли заменить набранное слово, и чем."""

    def __init__(self, detector: Detector, *, enabled: bool = True) -> None:
        self.detector = detector
        self.enabled = enabled

    def evaluate(
        self,
        vks: list[int],
        current: Language,
        *,
        uppers: list[bool] | None = None,
    ) -> ReplaceResult:
        """Разобрать слово из VK при раскладке `current`."""
        typed = vks_to_word(vks, current, uppers=uppers)
        if not typed or not self.enabled:
            return ReplaceResult(action="none", typed=typed, replacement=None)

        # 1) залипший Caps / кривой регистр
        if _looks_like_stuck_caps(typed):
            fixed = _fix_stuck_case(typed)
            if fixed != typed:
                logger.debug("fix_case: %r → %r", typed, fixed)
                return ReplaceResult(
                    action="fix_case",
                    typed=typed,
                    replacement=fixed,
                    target_lang=None,
                )

        # 2) перекладка раскладки
        decision = self.detector.decide(typed, current)
        if decision != "convert":
            return ReplaceResult(action="none", typed=typed, replacement=None)

        target: Language = "ru" if current == "en" else "en"
        converted = convert(typed.lower(), current, target)
        replacement = apply_case_from_source(typed, converted)
        logger.debug("convert: %r → %r (%s→%s)", typed, replacement, current, target)
        return ReplaceResult(
            action="convert",
            typed=typed,
            replacement=replacement,
            target_lang=target,
        )
