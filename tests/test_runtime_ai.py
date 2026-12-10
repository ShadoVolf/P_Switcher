"""Тесты Runtime: перевод через LLM, слова в словарь, сетевая политика."""

from __future__ import annotations

import json

from pswitcher.core.ai import AIProfile
from pswitcher.core.hotkeys import KEY_NAMES
from pswitcher.core.settings import Settings
from pswitcher.core.spellcheck import (
    LanguageToolClient,
    SpellIssue,
    SpellResult,
    YandexSpellerClient,
)
from pswitcher.runtime import Runtime
from test_runtime import FakePorts, make_runtime


class FakeLLM:
    """AI-корректор-заглушка: ask() возвращает заданный ответ."""

    def __init__(self, answer: str, base_url: str = "http://localhost:11434/v1") -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []
        self.profile = AIProfile(name="Ollama", base_url=base_url, model="llama3.1")

    def ask(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        self.calls.append((system_prompt, user_prompt))
        return self.answer, "llama3.1"

    def check(self, text: str, lang: str = "auto"):
        from pswitcher.core.ai import AICorrection

        return AICorrection(text=text, corrected=self.answer, model="llama3.1")


class FakeSpell:
    """Сервис онлайн-проверки: одна подсказка «правка»."""

    def check(self, text: str, lang: str) -> SpellResult:
        word = text[:6]
        issue = SpellIssue(offset=0, length=len(word), word=word, suggestions=("правка",))
        return SpellResult(text=text, issues=(issue,))


class TestTranslateSelection:
    def _runtime(self, llm: FakeLLM, ports: FakePorts | None = None, **settings_kwargs):
        settings = Settings()
        settings.autoreplace_enabled = False
        for key, value in settings_kwargs.items():
            setattr(settings, key, value)
        fake = ports if ports is not None else FakePorts()
        return Runtime(settings, ports=fake.to_ports(), ai_corrector=llm), fake

    def test_hotkey_translates_selection(self) -> None:
        llm = FakeLLM("hello world")
        runtime, ports = self._runtime(llm)
        ports.copied = ["Привет, мир!"]
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", ord("T"))
        assert llm.calls
        user_prompt = llm.calls[0][1]
        assert "Переведи" in user_prompt
        assert "английский" in user_prompt
        assert ports.pasted == ["hello world"]

    def test_target_ru_setting(self) -> None:
        llm = FakeLLM("перевод")
        runtime, ports = self._runtime(llm)
        runtime.settings.translate.target_lang = "ru"
        ports.copied = ["hello"]
        runtime.translate_selection()
        assert "русский" in llm.calls[0][1]
        assert ports.pasted == ["перевод"]

    def test_no_selection_falls_back_to_last_word(self) -> None:
        llm = FakeLLM("hi")
        runtime, ports = self._runtime(llm)
        ports.copied = [None]
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=[ord(c) for c in "GHBDTN"])
        runtime.translate_selection()
        user_prompt = llm.calls[0][1]
        assert "ghbdtn" in user_prompt
        assert ports.pasted == ["hi"]

    def test_no_text_noop(self) -> None:
        llm = FakeLLM("hi")
        runtime, ports = self._runtime(llm)
        runtime.translate_selection()
        assert llm.calls == []
        assert ports.pasted == []

    def test_no_ai_noop(self) -> None:
        runtime, fake = make_runtime()
        fake.copied = ["привет"]
        runtime.translate_selection()
        assert fake.pasted == []

    def test_empty_translation_not_pasted(self) -> None:
        llm = FakeLLM("   ")
        runtime, ports = self._runtime(llm)
        ports.copied = ["привет"]
        runtime.translate_selection()
        assert ports.pasted == []

    def test_external_profile_blocked_in_local_only(self, caplog) -> None:
        llm = FakeLLM("hello", base_url="https://api.groq.com/openai/v1")
        settings = Settings()
        settings.autoreplace_enabled = False
        settings.network.local_network_only = True
        ports = FakePorts()
        ports.copied = ["привет"]
        runtime = Runtime(settings, ports=ports.to_ports(), ai_corrector=llm)
        with caplog.at_level("WARNING"):
            runtime.translate_selection()
        assert llm.calls == []
        assert ports.pasted == []
        assert "внутренняя сеть" in caplog.text

    def test_local_profile_allowed_in_local_only(self) -> None:
        llm = FakeLLM("hello")
        settings = Settings()
        settings.autoreplace_enabled = False
        settings.network.local_network_only = True
        ports = FakePorts()
        ports.copied = ["привет"]
        runtime = Runtime(settings, ports=ports.to_ports(), ai_corrector=llm)
        runtime.translate_selection()
        assert ports.pasted == ["hello"]


class TestLocalNetworkOnlyPolicy:
    def _runtime_local_only(self, ai=None, spell=None) -> tuple[Runtime, FakePorts]:
        settings = Settings()
        settings.autoreplace_enabled = False
        settings.network.local_network_only = True
        ports = FakePorts()
        return (
            Runtime(settings, ports=ports.to_ports(), ai_corrector=ai, spellchecker=spell),
            ports,
        )

    def test_ai_correct_blocked_for_external_profile(self, caplog) -> None:
        llm = FakeLLM("исправлено", base_url="https://openrouter.ai/api/v1")
        runtime, ports = self._runtime_local_only(ai=llm)
        ports.copied = ["превет"]
        with caplog.at_level("WARNING"):
            runtime.ai_correct()
        assert llm.calls == []
        assert ports.pasted == []
        assert "LLM" in caplog.text

    def test_ai_correct_allowed_for_local_profile(self) -> None:
        llm = FakeLLM("исправлено")
        runtime, ports = self._runtime_local_only(ai=llm)
        ports.copied = ["превет"]
        runtime.ai_correct()
        assert ports.pasted == ["исправлено"]

    def test_yandex_speller_always_blocked(self, caplog) -> None:
        runtime, ports = self._runtime_local_only()  # сервис по умолчанию — Яндекс
        ports.copied = ["превет"]
        with caplog.at_level("WARNING"):
            runtime.check_spelling_online()
        assert ports.pasted == []
        assert "сторонний сервис" in caplog.text

    def test_internal_languagetool_allowed(self) -> None:
        settings = Settings()
        settings.autoreplace_enabled = False
        settings.network.local_network_only = True
        settings.spellcheck.service = "languagetool"
        settings.spellcheck.languagetool_url = "http://10.0.0.5:8010"
        ports = FakePorts()
        ports.copied = ["превет мир"]
        runtime = Runtime(
            settings, ports=ports.to_ports(), spellchecker=FakeSpell()
        )
        runtime.check_spelling_online()
        assert ports.pasted == ["правка мир"]

    def test_policy_property_reflects_settings(self) -> None:
        runtime, _ = self._runtime_local_only()
        assert runtime.network_policy.local_network_only
        runtime, _ = make_runtime()
        assert not runtime.network_policy.local_network_only


class TestAddWordToDictionary:
    def _runtime(self, answer: str, tmp_path, **kwargs) -> tuple[Runtime, FakePorts, FakeLLM]:
        llm = FakeLLM(answer)
        settings = Settings()
        for key, value in kwargs.items():
            setattr(settings, key, value)
        ports = FakePorts()
        runtime = Runtime(settings, ports=ports.to_ports(), ai_corrector=llm)
        runtime.settings_path = tmp_path / "settings.json"
        return runtime, ports, llm

    def test_word_added_and_detector_knows_it(self, tmp_path) -> None:
        runtime, _, _ = self._runtime(
            '{"ok": true, "lang": "ru", "word": "фырдыст"}', tmp_path
        )
        result = runtime.add_word_to_dictionary("Фырдыст")
        assert result.ok
        assert result.lang == "ru"
        dict_file = tmp_path / "dicts" / "ru.txt"
        assert "фырдыст" in dict_file.read_text(encoding="utf-8")
        # настройки сохранили каталог словарей
        data = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
        assert data["dict_dir"] == str(tmp_path / "dicts")
        # детектор пересобран и знает слово
        assert runtime._detector.has_word("фырдыст", "ru")

    def test_rejected_word_not_added(self, tmp_path) -> None:
        runtime, _, llm = self._runtime(
            '{"ok": false, "lang": "", "word": "", "reason": "набор букв"}', tmp_path
        )
        result = runtime.add_word_to_dictionary("asdfgh")
        assert not result.ok
        assert "набор букв" in result.detail
        assert not (tmp_path / "dicts").exists()
        assert llm.calls

    def test_already_known_word_skips_llm(self, tmp_path) -> None:
        runtime, _, llm = self._runtime('{"ok": true, "lang": "ru", "word": "x"}', tmp_path)
        result = runtime.add_word_to_dictionary("привет")
        assert result.ok
        assert result.detail == "слово уже в словаре"
        assert llm.calls == []
        assert not (tmp_path / "dicts").exists()

    def test_no_ai_configured(self, tmp_path) -> None:
        runtime, _fake = make_runtime()
        runtime.settings_path = tmp_path / "settings.json"
        result = runtime.add_word_to_dictionary("фырдыст")
        assert not result.ok
        assert "LLM" in result.detail

    def test_empty_word(self, tmp_path) -> None:
        runtime, _, _ = self._runtime('{"ok": true}', tmp_path)
        result = runtime.add_word_to_dictionary("  ")
        assert not result.ok
        assert result.detail == "пустое слово"

    def test_policy_blocks_external_llm(self, tmp_path) -> None:
        llm = FakeLLM('{"ok": true, "lang": "en", "word": "x"}', base_url="https://api.groq.com/openai/v1")
        settings = Settings()
        settings.network.local_network_only = True
        runtime = Runtime(
            settings, ports=FakePorts().to_ports(), ai_corrector=llm
        )
        runtime.settings_path = tmp_path / "settings.json"
        result = runtime.add_word_to_dictionary("фырдыст")
        assert not result.ok
        assert "внутренняя сеть" in result.detail
        assert llm.calls == []

    def test_llm_failure_reported(self, tmp_path) -> None:
        class _Broken(FakeLLM):
            def ask(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
                from pswitcher.core.ai import AICorrectionError

                raise AICorrectionError("нет ответа")

        runtime = Runtime(
            Settings(), ports=FakePorts().to_ports(), ai_corrector=_Broken("")
        )
        runtime.settings_path = tmp_path / "settings.json"
        result = runtime.add_word_to_dictionary("фырдыст")
        assert not result.ok
        assert "нет ответа" in result.detail

    def test_duplicate_word_second_time(self, tmp_path) -> None:
        runtime, _, _ = self._runtime(
            '{"ok": true, "lang": "ru", "word": "фырдыст"}', tmp_path
        )
        assert runtime.add_word_to_dictionary("фырдыст").ok
        # второе добавление: детектор уже знает слово из пользовательского словаря
        second = runtime.add_word_to_dictionary("фырдыст")
        assert second.ok
        assert "уже в словаре" in second.detail


class TestSpellcheckerRebuild:
    def test_service_switch_applied_without_restart(self) -> None:
        runtime, _ = make_runtime()
        assert isinstance(runtime.spellchecker, YandexSpellerClient)
        new = Settings()
        new.spellcheck.service = "languagetool"
        new.spellcheck.languagetool_url = "http://lt.local:8010"
        runtime.apply_settings(new)
        assert isinstance(runtime.spellchecker, LanguageToolClient)

    def test_external_spellchecker_not_rebuilt(self) -> None:
        fake = FakeSpell()
        runtime, _ = make_runtime()
        runtime2 = Runtime(Settings(), ports=FakePorts().to_ports(), spellchecker=fake)
        assert runtime2.spellchecker is fake
        runtime2.apply_settings(Settings())
        assert runtime2.spellchecker is fake
        assert runtime is not None
