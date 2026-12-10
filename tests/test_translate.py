"""Тесты перевода через LLM: направление, промпт, чистка ответа, настройки."""

from __future__ import annotations

import httpx
import pytest

from pswitcher.core.ai import AICorrector, AIProfile, clean_model_text
from pswitcher.core.settings import Settings
from pswitcher.core.translate import (
    TRANSLATE_SYSTEM_PROMPT,
    AITranslator,
    resolve_target_lang,
    translate_user_prompt,
)


def _corrector(handler) -> AICorrector:
    profile = AIProfile(
        name="Ollama",
        base_url="http://localhost:11434/v1",
        model="llama3.1",
    )
    return AICorrector(
        profile, key_protector=None, transport=httpx.MockTransport(handler)
    )


def _chat_response(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"role": "assistant", "content": text}}]},
    )


class TestResolveTargetLang:
    def test_fixed_lang(self) -> None:
        assert resolve_target_lang("привет", "en") == "en"
        assert resolve_target_lang("hello", "ru") == "ru"

    def test_fixed_lang_flips_when_same(self) -> None:
        """Текст уже на целевом языке — направление переворачивается.

        Раньше уходил противоречивый промпт «переведи с английского на
        английский»: модель возвращала исходный текст («перевод не
        работает»).
        """
        assert resolve_target_lang("hello world", "en") == "ru"
        assert resolve_target_lang("привет мир", "ru") == "en"

    def test_auto_opposite(self) -> None:
        assert resolve_target_lang("привет мир", "auto") == "en"
        assert resolve_target_lang("hello world", "auto") == "ru"
        # без букв detect_language отдаёт default "en" -> цель ru
        assert resolve_target_lang("!!!", "auto") == "ru"

    def test_invalid_treated_as_auto(self) -> None:
        assert resolve_target_lang("привет", "de") == "en"


class TestCleanModelText:
    def test_plain_text_untouched(self) -> None:
        assert clean_model_text("hello world") == "hello world"

    def test_markdown_fence_stripped(self) -> None:
        assert clean_model_text("```\nhello world\n```") == "hello world"
        assert clean_model_text("```text\nhello world\n```") == "hello world"

    def test_quotes_stripped(self) -> None:
        assert clean_model_text("«привет»") == "привет"
        assert clean_model_text('"hello"') == "hello"
        assert clean_model_text("\u201chello\u201d") == "hello"

    def test_inner_quotes_kept(self) -> None:
        assert clean_model_text('«сказал "привет" и ушёл»') == (
            '«сказал "привет" и ушёл»'
        )

    def test_label_stripped_single_line(self) -> None:
        assert clean_model_text("Перевод: hello") == "hello"
        assert clean_model_text("Translation: hello") == "hello"

    def test_multiline_label_kept(self) -> None:
        # многострочный ответ с подписью не трогаем (это не подпись)
        assert clean_model_text("Перевод:\nhello\nworld") == (
            "Перевод:\nhello\nworld"
        )

    def test_empty(self) -> None:
        assert clean_model_text("   ") == ""
        assert clean_model_text("") == ""


class TestAITranslator:
    def test_translate_ru_to_en_prompt_and_result(self) -> None:
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            import json

            seen["json"] = json.loads(request.read())
            return _chat_response("hello world")

        result = AITranslator(_corrector(handler)).translate("Привет, мир!", "en")
        assert result.translated == "hello world"
        assert result.target_lang == "en"
        assert result.source_lang == "ru"
        messages = seen["json"]["messages"]
        assert messages[0]["content"] == TRANSLATE_SYSTEM_PROMPT
        user_prompt = messages[1]["content"]
        assert "Привет, мир!" in user_prompt
        assert "английский" in user_prompt
        assert "Переведи этот текст" in user_prompt

    def test_auto_direction_by_letters(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("перевод")

        result = AITranslator(_corrector(handler)).translate("some text", "auto")
        assert result.target_lang == "ru"
        assert result.translated == "перевод"

    def test_answer_wrapped_in_fence_is_cleaned(self) -> None:
        """Модель ответила markdown-забором — вставляется чистый текст."""
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("```\nhello world\n```")

        result = AITranslator(_corrector(handler)).translate("привет мир", "en")
        assert result.translated == "hello world"

    def test_answer_wrapped_in_quotes_is_cleaned(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("«hello world»")

        result = AITranslator(_corrector(handler)).translate("привет мир", "en")
        assert result.translated == "hello world"

    def test_same_language_target_flipped(self) -> None:
        """Русский текст при target_lang=ru переводится на английский."""
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("hello")

        result = AITranslator(_corrector(handler)).translate("привет", "ru")
        assert result.target_lang == "en"
        assert translate_user_prompt("привет", "en") in {
            "Переведи этот текст на английский язык:\n\nпривет"
        }

    def test_model_reported(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("hi")

        result = AITranslator(_corrector(handler)).translate("привет", "en")
        assert result.model == "llama3.1"

    def test_empty_text_no_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("запроса быть не должно")

        result = AITranslator(_corrector(handler)).translate("  ", "en")
        assert result.translated == "  "

    def test_network_error_raises(self) -> None:
        from pswitcher.core.ai import AICorrectionError

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("нет сети")

        with pytest.raises(AICorrectionError):
            AITranslator(_corrector(handler)).translate("привет", "en")


class TestTranslateSettings:
    def test_default_is_auto(self) -> None:
        """Дефолт auto: фиксированный «en» давал противоречивый промпт.

        Английский текст переводился «на английский» — модель вернула
        исходный текст, выглядело как «перевод не работает».
        """
        assert Settings().translate.target_lang == "auto"

    def test_roundtrip(self) -> None:
        s = Settings()
        s.translate.target_lang = "auto"
        restored = Settings.from_dict(s.to_dict())
        assert restored.translate.target_lang == "auto"

    def test_existing_user_setting_kept(self) -> None:
        """У существующих пользователей направление не меняется."""
        restored = Settings.from_dict({"translate": {"target_lang": "ru"}})
        assert restored.translate.target_lang == "ru"

    def test_invalid_value_falls_back(self) -> None:
        s = Settings.from_dict({"translate": {"target_lang": "de"}})
        assert s.translate.target_lang == "auto"

    def test_hotkey_default(self) -> None:
        assert Settings().hotkeys.translate_selection == "Ctrl+Alt+T"
