"""Отбор слов для пользовательского словаря через LLM.

Перед добавлением слова в словарь LLM решает: настоящее ли это слово
(не опечатка, не случайный набор букв), к какому языку относится и как
пишется в нижнем регистре. Ответ ожидается строгим JSON; разбор
терпим к обрамлению («{{…}}» внутри пояснений, блоки кода).

Используется общий вход AICorrector.ask — те же подключения и запасные
модели, что и у AI-коррекции.
"""

from __future__ import annotations

import dataclasses
import json
import logging

from pswitcher.core.ai import AICorrectionError, AICorrector
from pswitcher.core.layout import Language
from pswitcher.core.spellcheck import detect_language

logger = logging.getLogger(__name__)

JUDGE_SYSTEM_PROMPT = (
    "Ты лингвист-редактор. Пользователь предлагает слово для добавления "
    "в словарь текстового инструмента. Реши, является ли оно настоящим "
    "словом русского или английского языка: не опечаткой и не случайным "
    "набором букв. Устоявшийся профессиональный жаргон и имена "
    "допустимы. Ответь строго JSON в одну строку, без пояснений и "
    "блоков кода, по схеме: "
    '{"ok": true, "lang": "ru", "word": "слово-в-нижнем-регистре", "reason": ""} '
    "или при отказе: "
    '{"ok": false, "lang": "", "word": "", "reason": "краткое пояснение"}. '
    "Поле lang — «ru» или «en»: к какому словарю отнести слово."
)


@dataclasses.dataclass(frozen=True)
class WordJudgment:
    """Решение LLM по слову-кандидату."""

    ok: bool
    lang: Language
    word: str
    reason: str = ""


class AIWordJudge:
    """Отбор слова для словаря через активный AI-профиль."""

    def __init__(self, corrector: AICorrector) -> None:
        self._corrector = corrector

    def judge(self, word: str, lang: str = "auto") -> WordJudgment:
        """Спросить LLM о слове; lang — подсказка (auto — по буквам).

        Поднимает AICorrectionError, если модели не ответили или ответ
        не удалось разобрать.
        """
        hint = lang if lang in ("ru", "en") else detect_language(word)
        user_prompt = (
            f"Слово-кандидат: {word}\n"
            f"Подсказка о языке (может быть ошибочной): {hint}. "
            "Реши самостоятельно."
        )
        answer, _model = self._corrector.ask(JUDGE_SYSTEM_PROMPT, user_prompt)
        return self._parse(answer, word)

    @staticmethod
    def _parse(answer: str, word: str) -> WordJudgment:
        """Разобрать ответ LLM; JSON ищется между первой { и последней }."""
        start, end = answer.find("{"), answer.rfind("}")
        if start < 0 or end <= start:
            raise AICorrectionError(f"LLM вернул не-JSON ответ: {answer[:80]!r}")
        try:
            data = json.loads(answer[start : end + 1])
        except json.JSONDecodeError as exc:
            raise AICorrectionError(
                f"не удалось разобрать ответ LLM: {answer[:80]!r}"
            ) from exc
        if not isinstance(data, dict) or "ok" not in data:
            raise AICorrectionError(
                f"в ответе LLM нет решения: {answer[:80]!r}"
            )
        ok = bool(data.get("ok"))
        reason = str(data.get("reason", "") or "")
        if not ok:
            return WordJudgment(ok=False, lang="en", word=word, reason=reason)
        lang = data.get("lang")
        if lang not in ("ru", "en"):
            lang = detect_language(word)
        canonical = str(data.get("word", "") or word).strip().lower() or word
        return WordJudgment(ok=True, lang=lang, word=canonical, reason=reason)
