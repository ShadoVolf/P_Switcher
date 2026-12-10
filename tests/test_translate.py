"""Тесты перевода через LLM: направление, промпт, результат, настройки."""

from __future__ import annotations

import httpx
import pytest

from pswitcher.core.ai import AICorrector, AIProfile
from pswitcher.core.settings import Settings
from pswitcher.core.translate import (
    TRANSLATE_SYSTEM_PROMPT,
    AITranslator,
    resolve_target_lang,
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

    def test_auto_opposite(self) -> None:
        assert resolve_target_lang("привет мир", "auto") == "en"
        assert resolve_target_lang("hello world", "auto") == "ru"
        # без букв detect_language отдаёт default "en" -> цель ru
        assert resolve_target_lang("!!!", "auto") == "ru"

    def test_invalid_treated_as_auto(self) -> None:
        assert resolve_target_lang("привет", "de") == "en"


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
        assert "Привет, мир!" in messages[1]["content"]
        assert "английский" in messages[1]["content"]

    def test_auto_direction_by_letters(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("перевод")

        result = AITranslator(_corrector(handler)).translate("some text", "auto")
        assert result.target_lang == "ru"
        assert result.translated == "перевод"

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
    def test_default(self) -> None:
        assert Settings().translate.target_lang == "en"

    def test_roundtrip(self) -> None:
        s = Settings()
        s.translate.target_lang = "auto"
        restored = Settings.from_dict(s.to_dict())
        assert restored.translate.target_lang == "auto"

    def test_invalid_value_falls_back(self) -> None:
        s = Settings.from_dict({"translate": {"target_lang": "de"}})
        assert s.translate.target_lang == "en"

    def test_hotkey_default(self) -> None:
        assert Settings().hotkeys.translate_selection == "Ctrl+Alt+T"
