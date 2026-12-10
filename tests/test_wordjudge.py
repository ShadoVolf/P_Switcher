"""Тесты отбора слов для словаря через LLM и пользовательского словаря."""

from __future__ import annotations

import httpx
import pytest

from pswitcher.core.ai import AICorrectionError, AICorrector, AIProfile
from pswitcher.core.userdict import (
    NEW_WORD_FREQUENCY,
    WordAddResult,
    add_word,
    default_dict_dir,
    list_words,
)
from pswitcher.core.wordjudge import JUDGE_SYSTEM_PROMPT, AIWordJudge, WordJudgment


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


class TestWordJudgeParse:
    def _judge(self, answer: str) -> WordJudgment:
        def handler(request: httpx.Request) -> httpx.Response:
            return _chat_response(answer)

        return AIWordJudge(_corrector(handler)).judge("тест", "ru")

    def test_ok_ru(self) -> None:
        judgment = self._judge('{"ok": true, "lang": "ru", "word": "тест"}')
        assert judgment.ok
        assert judgment.lang == "ru"
        assert judgment.word == "тест"

    def test_rejected_with_reason(self) -> None:
        judgment = self._judge(
            '{"ok": false, "lang": "", "word": "", "reason": "опечатка"}'
        )
        assert not judgment.ok
        assert judgment.reason == "опечатка"

    def test_json_inside_prose(self) -> None:
        judgment = self._judge(
            'Вот решение: {"ok": true, "lang": "en", "word": "standup"} как-то так'
        )
        assert judgment.ok
        assert judgment.lang == "en"
        assert judgment.word == "standup"

    def test_lowercase_canonical(self) -> None:
        judgment = self._judge('{"ok": true, "lang": "en", "word": "DevOps"}')
        assert judgment.word == "devops"

    def test_invalid_lang_derived_from_word(self) -> None:
        judgment = self._judge('{"ok": true, "lang": "de", "word": "привет"}')
        assert judgment.lang == "ru"

    def test_empty_word_falls_back_to_input(self) -> None:
        judgment = self._judge('{"ok": true, "lang": "en", "word": ""}')
        assert judgment.word == "тест"

    def test_not_json_raises(self) -> None:
        with pytest.raises(AICorrectionError, match="не-JSON"):
            self._judge("не думаю, что это слово")

    def test_broken_json_raises(self) -> None:
        with pytest.raises(AICorrectionError, match="разобрать"):
            self._judge('{"ok": true, "lang": }')

    def test_no_decision_raises(self) -> None:
        with pytest.raises(AICorrectionError, match="нет решения"):
            self._judge('{"answer": 42}')

    def test_prompt_contains_schema(self) -> None:
        assert '"ok"' in JUDGE_SYSTEM_PROMPT
        assert '"ru"' in JUDGE_SYSTEM_PROMPT


class TestUserDict:
    def test_add_new_word(self, tmp_path) -> None:
        assert add_word(tmp_path, "ru", "Здорово")
        text = (tmp_path / "ru.txt").read_text(encoding="utf-8")
        assert f"здорово {NEW_WORD_FREQUENCY}" in text

    def test_duplicate_not_added(self, tmp_path) -> None:
        add_word(tmp_path, "en", "devops")
        add_word(tmp_path, "en", "DevOps")
        assert len(list_words(tmp_path, "en")) == 1

    def test_empty_word_rejected(self, tmp_path) -> None:
        assert not add_word(tmp_path, "en", "  ")
        assert not (tmp_path / "en.txt").exists()

    def test_unreadable_file_not_overwritten(self, tmp_path) -> None:
        import os
        import sys

        path = tmp_path / "ru.txt"
        path.write_text("старое 10\n", encoding="utf-8")
        os.chmod(path, 0o000)
        try:
            # под root chmod не блокирует чтение — проверка теряет смысл
            try:
                path.read_text(encoding="utf-8")
            except OSError:
                pass
            else:
                pytest.skip("только для не-root")
            if sys.platform == "win32":
                pytest.skip("ACL Windows отличаются")
            assert not add_word(tmp_path, "ru", "новое")
        finally:
            os.chmod(path, 0o644)
        assert path.read_text(encoding="utf-8") == "старое 10\n"

    def test_list_words_missing_file(self, tmp_path) -> None:
        assert list_words(tmp_path, "en") == []

    def test_default_dict_dir_next_to_settings(self, tmp_path) -> None:
        assert default_dict_dir(tmp_path / "settings.json") == tmp_path / "dicts"
        assert default_dict_dir(None).name == "dicts"


class TestWordAddResult:
    def test_defaults(self) -> None:
        result = WordAddResult(ok=False)
        assert result.word == ""
        assert result.detail == ""
