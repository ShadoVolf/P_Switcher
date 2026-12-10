"""Перевод выделенного текста через LLM (OpenAI-совместимые API).

Использует те же подключения, что и AI-коррекция (активный профиль
с основными и запасными моделями), поверх общего входа AICorrector.ask.

Направление: целевой язык в настройках — «en», «ru» или «auto»
(противоположный исходному, определяется по буквам). Если указанный
целевой язык совпадает с языком текста, направление переворачивается:
противоречивый промпт («переведи с английского на английский») —
типовая причина «перевод не работает».

Системный промпт жёсткий: только перевод, сохранить форматирование и
переносы строк, без пояснений, кавычек и подписей. Ответ модели
очищается от типовых обёрток (markdown-заборы, «Перевод:», кавычки)
через clean_model_text. Результат вставляется вместо выделенного текста.
"""

from __future__ import annotations

import dataclasses
import logging

from pswitcher.core.ai import AICorrector, clean_model_text
from pswitcher.core.spellcheck import detect_language

logger = logging.getLogger(__name__)

TRANSLATE_SYSTEM_PROMPT = (
    "Ты переводчик. Переведи текст пользователя на целевой язык, "
    "указанный в запросе; исходный язык определи по самому тексту. "
    "Переводи точно и естественно, сохрани исходное форматирование: "
    "переносы строк, списки, порядок абзацев и регистр первого слова. "
    "Не добавляй пояснений, комментариев, транскрипции и вариантов "
    "перевода, не обрамляй ответ кавычками. "
    "В ответе должен быть только переведённый текст."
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
    Фиксированный язык, совпавший с языком текста, переворачивается:
    переводить английский текст «на английский» нельзя — модель получает
    противоречивое задание и возвращает исходный текст (выглядит как
    «перевод не работает»).
    """
    source = detect_language(text)
    if target in ("ru", "en"):
        if source == target:
            flipped = "en" if target == "ru" else "ru"
            logger.info(
                "текст уже на целевом языке (%s): переворачиваю направление на %s",
                target,
                flipped,
            )
            return flipped
        return target
    return "en" if source == "ru" else "ru"


def translate_user_prompt(text: str, target_lang: str) -> str:
    """User-промпт перевода: направление + текст, без противоречий."""
    target_name = _LANG_NAMES.get(target_lang, target_lang)
    return f"Переведи этот текст на {target_name} язык:\n\n{text}"


class AITranslator:
    """Перевод текста через активный AI-профиль."""

    def __init__(self, corrector: AICorrector) -> None:
        self._corrector = corrector

    def translate(self, text: str, target: str = "auto") -> TranslationResult:
        """Перевести текст на целевой язык (target: en/ru/auto).

        Пустой текст возвращается без запроса. Ответ модели очищается
        от обёрток (markdown-забор, кавычки, подпись «Перевод:»).
        Поднимает AICorrectionError, если ни одна модель не ответила.
        """
        if not text.strip():
            return TranslationResult(
                text=text, translated=text, source_lang="", target_lang=target,
                model=self._corrector.profile.model,
            )
        target_lang = resolve_target_lang(text, target)
        source = detect_language(text)
        answer, model = self._corrector.ask(
            TRANSLATE_SYSTEM_PROMPT, translate_user_prompt(text, target_lang)
        )
        cleaned = clean_model_text(answer)
        if not cleaned:
            logger.warning(
                "перевод: ответ модели %s после чистки пуст (%r)",
                model,
                answer[:80],
            )
            cleaned = answer.strip()
        if cleaned == text:
            logger.warning(
                "перевод: модель %s вернула исходный текст — проверьте промпт "
                "и направление (log_prompts показывает, что именно ушло в LLM)",
                model,
            )
        return TranslationResult(
            text=text,
            translated=cleaned,
            source_lang=source,
            target_lang=target_lang,
            model=model,
        )
