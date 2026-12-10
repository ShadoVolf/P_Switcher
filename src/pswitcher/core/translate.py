"""Перевод выделенного текста через LLM (OpenAI-совместимые API).

Использует те же подключения, что и AI-коррекция (активный профиль
с основными и запасными моделями), поверх общего входа AICorrector.ask.

Направление: целевой язык в настройках — «en», «ru» или «auto»
(противоположный исходному, определяется по буквам). Системный промпт
жёсткий: только перевод, сохранить форматирование и переносы строк,
без пояснений. Результат вставляется вместо выделенного текста.
"""

from __future__ import annotations

import dataclasses
import logging

from pswitcher.core.ai import AICorrector
from pswitcher.core.spellcheck import detect_language

logger = logging.getLogger(__name__)

TRANSLATE_SYSTEM_PROMPT = (
    "Ты переводчик. Переведи текст пользователя на указанный язык. "
    "Сохрани исходное форматирование: переносы строк, списки, порядок "
    "абзацев. Не добавляй пояснений, комментариев и вариантов перевода. "
    "В ответе должен быть только перевод."
)

_LANG_NAMES: dict[str, str] = {"ru": "русский", "en": "английский"}


@dataclasses.dataclass(frozen=True)
class TranslationResult:
    """Результат перевода: исходный текст, перевод и метаданные."""

    text: str
    translated: str
    source_lang: str
    target_lang: str
    model: str


def resolve_target_lang(text: str, target: str) -> str:
    """Целевой язык запроса: фиксированный (en/ru) или противоположный исходному.

    «auto»: русский текст переводится на английский и наоборот.
    """
    if target in ("ru", "en"):
        return target
    source = detect_language(text)
    return "en" if source == "ru" else "ru"


class AITranslator:
    """Перевод текста через активный AI-профиль."""

    def __init__(self, corrector: AICorrector) -> None:
        self._corrector = corrector

    def translate(self, text: str, target: str = "auto") -> TranslationResult:
        """Перевести текст на целевой язык (target: en/ru/auto).

        Пустой текст возвращается без запроса. Поднимает
        AICorrectionError, если ни одна модель не ответила.
        """
        if not text.strip():
            return TranslationResult(
                text=text, translated=text, source_lang="", target_lang=target,
                model=self._corrector.profile.model,
            )
        target_lang = resolve_target_lang(text, target)
        source = detect_language(text)
        source_name = _LANG_NAMES.get(source, source)
        target_name = _LANG_NAMES.get(target_lang, target_lang)
        user_prompt = (
            f"Переведи с {source_name} на {target_name} "
            f"(язык оригинала мог быть определён неточно — ориентируйся "
            f"по тексту):\n{text}"
        )
        answer, model = self._corrector.ask(TRANSLATE_SYSTEM_PROMPT, user_prompt)
        return TranslationResult(
            text=text,
            translated=answer,
            source_lang=source,
            target_lang=target_lang,
            model=model,
        )
