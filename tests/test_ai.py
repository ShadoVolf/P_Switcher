"""Тесты AI-коррекции: профили, промпт, параллельные модели, ключи DPAPI."""

from __future__ import annotations

import base64
import logging
import time

import httpx
import pytest

from pswitcher.core.ai import (
    PROFILE_PRESETS,
    SYSTEM_PROMPT,
    AICorrectionError,
    AICorrector,
    AIProfile,
    decrypt_api_key,
    encrypt_api_key,
)
from pswitcher.core.settings import AIProfileSettings, Settings
from pswitcher.core.textops import compute_edits
from pswitcher.runtime import Runtime, RuntimePorts


class FakeProtector:
    """Простой протектор для тестов (xor)."""

    def protect(self, data: bytes) -> bytes:
        return bytes(b ^ 0x5A for b in data)

    def unprotect(self, data: bytes) -> bytes:
        return bytes(b ^ 0x5A for b in data)


def _profile(**kwargs) -> AIProfile:
    defaults = {
        "name": "Ollama",
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.1",
    }
    defaults.update(kwargs)
    return AIProfile(**defaults)


def _chat_response(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"role": "assistant", "content": text}}]},
    )


class TestKeys:
    def test_encrypt_decrypt_roundtrip(self) -> None:
        protector = FakeProtector()
        encrypted = encrypt_api_key("sk-secret-123", protector)
        assert encrypted != "sk-secret-123"
        assert "sk-secret-123" not in encrypted
        assert decrypt_api_key(encrypted, protector) == "sk-secret-123"

    def test_plaintext_key_never_in_settings(self) -> None:
        protector = FakeProtector()
        s = Settings()
        s.ai.profiles[0].api_key_encrypted = encrypt_api_key("sk-secret-123", protector)
        dumped = str(s.to_dict())
        assert "sk-secret-123" not in dumped
        assert s.ai.profiles[0].api_key_encrypted


class TestProfile:
    def test_presets(self) -> None:
        assert PROFILE_PRESETS["ollama"]["base_url"].startswith("http://localhost:11434")
        assert "openrouter" in PROFILE_PRESETS
        assert "groq" in PROFILE_PRESETS
        assert "custom" in PROFILE_PRESETS

    def test_from_settings_uses_preset(self) -> None:
        profile = AIProfile.from_settings("Groq", provider="groq")
        assert profile.base_url == PROFILE_PRESETS["groq"]["base_url"]
        assert profile.model == PROFILE_PRESETS["groq"]["model"]

    def test_from_settings_override(self) -> None:
        profile = AIProfile.from_settings(
            "Свой", provider="custom", base_url="http://my-server/v1", model="qwen"
        )
        assert profile.base_url == "http://my-server/v1"
        assert profile.model == "qwen"


class TestAICorrector:
    def _corrector(self, handler, **kwargs) -> AICorrector:
        transport = httpx.MockTransport(handler)
        return AICorrector(_profile(**kwargs), key_protector=FakeProtector(), transport=transport)

    def test_system_prompt_sent(self) -> None:
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            body = request.read()
            seen["json"] = __import__("json").loads(body)
            return _chat_response("текст")

        self._corrector(handler).check("текст", "ru")
        messages = seen["json"]["messages"]
        assert messages[0]["role"] == "system"
        assert messages[0]["content"] == SYSTEM_PROMPT
        assert "только" in SYSTEM_PROMPT.lower() or "ТОЛЬКО" in SYSTEM_PROMPT
        assert seen["json"]["temperature"] == 0

    def test_corrected_and_edits(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("привет мир")

        correction = self._corrector(handler).check("превет мир", "ru")
        assert correction.corrected == "привет мир"
        edits = correction.edits()
        assert edits == compute_edits("превет мир", "привет мир")

    def test_authorization_header(self) -> None:
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["auth"] = request.headers.get("Authorization")
            return _chat_response("ok")

        corrector = AICorrector(
            _profile(api_key_encrypted=encrypt_api_key("sk-test", FakeProtector())),
            key_protector=FakeProtector(),
            transport=httpx.MockTransport(handler),
        )
        corrector.check("текст", "ru")
        assert seen["auth"] == "Bearer sk-test"

    def test_bad_key_does_not_crash(self) -> None:
        class _BrokenProtector(FakeProtector):
            def unprotect(self, data: bytes) -> bytes:
                raise RuntimeError("DPAPI не смог расшифровать")

        def handler(request: httpx.Request) -> httpx.Response:
            assert "Authorization" not in request.headers
            return _chat_response("ok")

        corrector = AICorrector(
            _profile(api_key_encrypted=base64.b64encode(b"garbage").decode()),
            key_protector=_BrokenProtector(),
            transport=httpx.MockTransport(handler),
        )
        corrector.check("текст", "ru")  # ключ не расшифровался — запрос без него

    def test_fallback_model_wins_when_primary_fails(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = __import__("json").loads(request.read())
            if body["model"] == "bad-model":
                return httpx.Response(500, text="boom")
            return _chat_response("исправлено")

        corrector = self._corrector(
            handler, model="bad-model", fallback_models=("good-model",)
        )
        correction = corrector.check("текст", "ru")
        assert correction.corrected == "исправлено"
        assert correction.model == "good-model"

    def test_first_valid_response_wins(self) -> None:
        """Медленная основная модель проигрывает быстрой запасной."""
        seen_models: list[str] = []

        def handler(request: httpx.Request) -> httpx.Request:
            body = __import__("json").loads(request.read())
            seen_models.append(body["model"])
            if body["model"] == "slow-model":
                time.sleep(0.3)
                return _chat_response("медленно")
            return _chat_response("быстро")

        corrector = self._corrector(
            handler, model="slow-model", fallback_models=("fast-model",)
        )
        start = time.monotonic()
        correction = corrector.check("текст", "ru")
        elapsed = time.monotonic() - start
        assert correction.model == "fast-model"
        assert elapsed < 0.25  # не ждали медленную модель

    def test_all_models_failed(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("нет сети")

        corrector = self._corrector(
            handler, model="a", fallback_models=("b",)
        )
        with pytest.raises(AICorrectionError, match="ни одна модель"):
            corrector.check("текст", "ru")

    def test_empty_reply_is_not_valid(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("   ")

        with pytest.raises(AICorrectionError):
            self._corrector(handler).check("текст", "ru")

    def test_no_models(self) -> None:
        corrector = self._corrector(lambda r: _chat_response("x"), model="")
        with pytest.raises(AICorrectionError, match="ни одна модель"):
            corrector.check("текст", "ru")

    def test_empty_text_shortcut(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("запроса быть не должно")

        correction = self._corrector(handler).check("  ", "ru")
        assert correction.corrected == "  "

    def test_too_many_edits_warning(self) -> None:
        words = [f"слов{i}" for i in range(15)]
        fixed = [f"слон{i}" for i in range(15)]

        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response(" ".join(fixed))

        corrector = self._corrector(handler)
        corrector.max_edits_warning = 10
        correction = corrector.check(" ".join(words), "ru")
        assert correction.too_many_edits
        assert len(correction.edits()) >= 10

    def test_few_edits_no_warning(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("привет")

        correction = self._corrector(handler).check("превет", "ru")
        assert not correction.too_many_edits

    def test_test_connection_ok(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("ok")

        result = self._corrector(handler).test_connection()
        assert result.ok
        assert result.model == "llama3.1"

    def test_test_connection_failure(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("нет сети")

        result = self._corrector(handler).test_connection()
        assert not result.ok
        assert result.detail  # причина указана


class TestSettingsAI:
    def test_default_profile(self) -> None:
        ai = Settings().ai
        assert len(ai.profiles) == 1
        assert ai.profiles[0].provider == "ollama"
        assert ai.active_profile == "Ollama"
        assert ai.active() is ai.profiles[0]

    def test_roundtrip_multiple_profiles(self) -> None:
        s = Settings()
        s.ai.profiles = [
            AIProfileSettings(name="Ollama", provider="ollama"),
            AIProfileSettings(
                name="Groq",
                provider="groq",
                api_key_encrypted="enc-blob",
                fallback_models=["llama-3.1-70b"],
                timeout_s=15.0,
                proxy="socks5://127.0.0.1:1080",
            ),
        ]
        s.ai.active_profile = "Groq"
        s.ai.max_edits_warning = 5
        restored = Settings.from_dict(s.to_dict())
        assert restored == s
        assert restored.ai.active().name == "Groq"
        assert restored.ai.active().proxy == "socks5://127.0.0.1:1080"
        assert restored.ai.active().fallback_models == ["llama-3.1-70b"]

    def test_ai_hotkey_default(self) -> None:
        assert Settings().hotkeys.ai_correct == "Ctrl+Shift+F"

    def test_invalid_profiles_fallback_to_default(self) -> None:
        data = Settings().to_dict()
        data["ai"]["profiles"] = [{"provider": 123}, "мусор"]
        ai = Settings.from_dict(data).ai
        # не-словарь пропущен, битое поле заменено дефолтом
        assert len(ai.profiles) == 1
        assert ai.profiles[0].provider == "ollama"
        assert ai.active().name == "Ollama"


class TestDPAPI:
    def test_non_windows_raises(self) -> None:
        import sys

        if sys.platform == "win32":
            pytest.skip("только для не-Windows")
        from pswitcher.win.dpapi import protect, unprotect

        with pytest.raises(RuntimeError):
            protect(b"data")
        with pytest.raises(RuntimeError):
            unprotect(b"data")

    def test_windows_roundtrip(self) -> None:
        import sys

        if sys.platform != "win32":
            pytest.skip("только для Windows")
        from pswitcher.win.dpapi import protect, unprotect

        blob = protect(b"sk-secret")
        assert b"sk-secret" not in blob
        assert unprotect(blob) == b"sk-secret"


class TestLogPrompts:
    """Логирование промптов LLM (#26): отправленные данные и ответ в консоль."""

    def _corrector(self, handler, log_prompts: bool) -> AICorrector:
        transport = httpx.MockTransport(handler)
        return AICorrector(
            _profile(),
            key_protector=FakeProtector(),
            transport=transport,
            log_prompts=log_prompts,
        )

    def test_prompts_and_answer_logged_when_enabled(self, caplog) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("привет мир")

        with caplog.at_level(logging.INFO, logger="pswitcher.core.ai"):
            self._corrector(handler, log_prompts=True).check("превет мир", "ru")
        assert "LLM →" in caplog.text
        # отправленные данные: system- и user-промпт целиком
        assert "system=" in caplog.text
        assert "Ты корректор текста" in caplog.text
        assert "user=" in caplog.text
        assert "превет мир" in caplog.text
        # полученный от LLM ответ
        assert "LLM ←" in caplog.text
        assert "привет мир" in caplog.text

    def test_prompts_not_logged_when_disabled(self, caplog) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response("привет")

        with caplog.at_level(logging.INFO, logger="pswitcher.core.ai"):
            self._corrector(handler, log_prompts=False).check("превет", "ru")
        assert "LLM →" not in caplog.text
        assert "LLM ←" not in caplog.text
        assert "превет" not in caplog.text

    def test_off_by_default_in_direct_construction(self) -> None:
        # прямой конструктор молчит (совместимость со старым поведением);
        # включается из настроек: AISettings.log_prompts
        assert not AICorrector(_profile()).log_prompts
        assert Settings().ai.log_prompts is True

    def test_runtime_passes_flag_to_corrector(self) -> None:
        settings = Settings()
        settings.ai.log_prompts = False
        runtime = Runtime(settings, ports=FakeRuntimePorts())
        assert runtime.ai_corrector is not None
        assert runtime.ai_corrector.log_prompts is False

    def test_settings_roundtrip(self) -> None:
        s = Settings()
        s.ai.log_prompts = False
        restored = Settings.from_dict(s.to_dict())
        assert restored.ai.log_prompts is False
        assert restored == s


def FakeRuntimePorts() -> RuntimePorts:
    """Порты-заглушки для сборки Runtime с настройками AI."""

    return RuntimePorts(
        switch_layout=lambda lang: True,
        get_current_layout=lambda: "en",
        replace_word=lambda count, text, expected_focus=None: True,
        copy_selection=lambda: None,
        paste_text=lambda text: True,
        get_foreground_process=lambda: None,
    )
