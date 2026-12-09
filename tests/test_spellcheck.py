"""Тесты онлайн-проверки: LanguageTool, Яндекс Спеллер, лимиты, runtime."""

from __future__ import annotations

import httpx
import pytest

from pswitcher.core.hotkeys import KEY_NAMES, Hotkey
from pswitcher.core.settings import Settings
from pswitcher.core.spellcheck import (
    DEFAULT_LT_URL,
    LanguageToolClient,
    RateLimiter,
    RateLimitError,
    SpellcheckError,
    SpellIssue,
    SpellResult,
    YandexSpellerClient,
    detect_language,
    is_cross_alphabet,
    make_spellchecker,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class TestRateLimiter:
    def test_under_limit_immediate(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(limit=20, window=60.0, clock=clock)
        for _ in range(20):
            assert limiter.acquire(timeout=0.0, sleep=lambda s: None)

    def test_over_limit_requires_wait(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(limit=3, window=60.0, clock=clock)
        for _ in range(3):
            assert limiter.acquire(timeout=0.0, sleep=lambda s: None)
        # слотов нет: ждать почти всё окно
        assert 0 < limiter.wait_seconds() <= 60.0

    def test_acquire_fails_on_timeout(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(limit=1, window=60.0, clock=clock)
        assert limiter.acquire(timeout=0.0, sleep=lambda s: None)
        # время не движется — слот не освобождается
        assert not limiter.acquire(timeout=0.0, sleep=lambda s: None)

    def test_acquire_waits_until_free(self) -> None:
        clock = FakeClock()
        sleeps: list[float] = []

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            clock.now += seconds  # время идёт только когда спим

        limiter = RateLimiter(limit=2, window=60.0, clock=clock)
        assert limiter.acquire(timeout=10.0, sleep=fake_sleep)
        assert limiter.acquire(timeout=10.0, sleep=fake_sleep)
        # третий запрос ждёт освобождения окна и проходит
        assert limiter.acquire(timeout=120.0, sleep=fake_sleep)
        assert sleeps


def _lt_response(matches: list[dict]) -> httpx.Response:
    return httpx.Response(200, json={"matches": matches})


class TestLanguageTool:
    def _client(self, handler, **kwargs) -> LanguageToolClient:
        transport = httpx.MockTransport(handler)
        return LanguageToolClient(
            kwargs.pop("base_url", DEFAULT_LT_URL),
            limiter=RateLimiter(clock=FakeClock()),
            transport=transport,
            **kwargs,
        )

    def test_parse_matches(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _lt_response(
                [
                    {
                        "offset": 0,
                        "length": 6,
                        "replacements": [{"value": "привет"}, {"value": "превет2"}],
                        "rule": {"id": "MORFOLOGIK_RULE"},
                    }
                ]
            )

        client = self._client(handler)
        result = client.check("превет мир", "ru")
        assert len(result.issues) == 1
        issue = result.issues[0]
        assert issue.word == "превет"
        assert issue.suggestions == ("привет", "превет2")
        assert issue.first_suggestion == "привет"
        assert result.corrected_text() == "привет мир"

    def test_style_disabled_by_default(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["body"] = request.read().decode()
            return _lt_response([])

        client = self._client(handler)
        client.check("текст", "ru")
        assert "STYLE" in seen["body"]
        assert "disabledCategories=STYLE" in seen["body"]

    def test_style_kept_when_enabled(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert "STYLE" not in request.read().decode()
            return _lt_response([])

        client = self._client(handler, disable_style=False)
        client.check("текст", "ru")

    def test_custom_server_url(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.host == "my-lt.local"
            assert request.url.path == "/v2/check"
            return _lt_response([])

        client = self._client(handler, base_url="http://my-lt.local")
        client.check("текст", "ru")

    def test_rate_limit_raises(self) -> None:
        limiter = RateLimiter(limit=1, window=60.0, clock=FakeClock())
        transport = httpx.MockTransport(lambda r: _lt_response([]))
        client = LanguageToolClient(limiter=limiter, transport=transport)
        client.check("один", "ru")
        with pytest.raises(RateLimitError):
            client.check("два", "ru")

    def test_network_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("нет сети")

        client = self._client(handler)
        with pytest.raises(SpellcheckError):
            client.check("текст", "ru")

    def test_empty_text_no_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("запроса быть не должно")

        client = self._client(handler)
        assert client.check("   ", "ru").issues == ()

    def test_cross_alphabet_filtered(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _lt_response(
                [
                    {
                        "offset": 0,
                        "length": 6,
                        "replacements": [{"value": "ghbdtn"}, {"value": "привет"}],
                    }
                ]
            )

        client = self._client(handler)
        result = client.check("превет", "ru")
        # межалфавитная подсказка ghbdtn отброшена, привет остался
        assert result.issues[0].suggestions == ("привет",)

    def test_all_cross_alphabet_drops_issue(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return _lt_response(
                [{"offset": 0, "length": 6, "replacements": [{"value": "ghbdtn"}]}]
            )

        client = self._client(handler)
        result = client.check("превет", "ru")
        assert result.issues == ()
        assert result.corrected_text() == "превет"


class TestYandexSpeller:
    def _client(self, handler) -> YandexSpellerClient:
        return YandexSpellerClient(transport=httpx.MockTransport(handler))

    def test_parse_response(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.params["lang"] == "ru"
            return httpx.Response(
                200,
                json=[
                    {"code": 1, "pos": 0, "len": 6, "word": "превет", "s": ["привет"]}
                ],
            )

        client = self._client(handler)
        result = client.check("превет мир", "ru")
        assert result.issues[0].word == "превет"
        assert result.issues[0].suggestions == ("привет",)
        assert result.corrected_text() == "привет мир"

    def test_chunking_long_text(self) -> None:
        """Текст длиннее 10 000 символов режется на несколько запросов."""
        requests: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            chunk = str(request.url.params["text"])
            requests.append(chunk)
            # каждое «словоо» в чанке — опечатка: словоо -> слово
            issues = []
            idx = chunk.find("словоо")
            while idx != -1:
                issues.append(
                    {"code": 1, "pos": idx, "len": 6, "word": "словоо", "s": ["слово"]}
                )
                idx = chunk.find("словоо", idx + 1)
            return httpx.Response(200, json=issues)

        # 15 слов по ~800 символов = ~12000 символов -> 2 части
        words = ["словоо" + "а" * 794 for _ in range(15)]
        text = " ".join(words)
        assert len(text) > 10_000

        client = self._client(handler)
        result = client.check(text, "ru")
        assert len(requests) == 2
        assert all(len(chunk) <= 10_000 for chunk in requests)
        assert "".join(requests) == text
        # смещения выпрямлены: все 15 замечаний на местах
        assert len(result.issues) == 15
        offsets = sorted(i.offset for i in result.issues)
        assert offsets[0] == 0
        for off in offsets:
            assert text[off : off + 6] == "словоо"
        assert result.corrected_text().count("словоо") == 0

    def test_network_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("нет сети")

        client = self._client(handler)
        with pytest.raises(SpellcheckError):
            client.check("текст", "ru")

    def test_cross_alphabet_filtered(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json=[{"code": 1, "pos": 0, "len": 6, "word": "превет", "s": ["ghbdtn"]}],
            )

        client = self._client(handler)
        assert client.check("превет", "ru").issues == ()


class TestHelpers:
    def test_detect_language(self) -> None:
        assert detect_language("привет мир") == "ru"
        assert detect_language("hello world") == "en"
        assert detect_language("123") == "en"  # без букв — дефолт
        assert detect_language("123", default="ru") == "ru"

    def test_is_cross_alphabet(self) -> None:
        assert is_cross_alphabet("привет", "ghbdtn")
        assert is_cross_alphabet("hello", "руддщ")
        assert not is_cross_alphabet("превет", "привет")
        assert not is_cross_alphabet("текст", "текст,")  # пунктуация
        assert not is_cross_alphabet("abc123", "abc")  # цифры

    def test_spell_result_edits(self) -> None:
        result = SpellResult(
            text="превет мир",
            issues=(
                SpellIssue(0, 6, "превет", ("привет",)),
                SpellIssue(7, 3, "мир", ()),  # без подсказок — не даёт правку
            ),
        )
        edits = result.edits()
        assert len(edits) == 1
        assert edits[0].replacement == "привет"

    def test_make_spellchecker(self) -> None:
        assert isinstance(make_spellchecker("languagetool"), LanguageToolClient)
        assert isinstance(make_spellchecker("yandex"), YandexSpellerClient)
        with pytest.raises(ValueError):
            make_spellchecker("unknown")  # type: ignore[arg-type]

    def test_default_hotkey_ctrl_alt_l(self) -> None:
        assert Settings().hotkeys.check_spelling == "Ctrl+Alt+L"
        assert Hotkey.parse("Ctrl+Alt+L").vk == KEY_NAMES["l"]


class TestSettingsSpellcheck:
    def test_roundtrip(self) -> None:
        s = Settings()
        s.spellcheck.service = "languagetool"
        s.spellcheck.languagetool_url = "http://my-lt.local"
        s.spellcheck.language = "ru"
        restored = Settings.from_dict(s.to_dict())
        assert restored == s

    def test_defaults(self) -> None:
        sc = Settings().spellcheck
        assert sc.service == "yandex"
        assert sc.languagetool_disable_style
        assert sc.language == "auto"

    def test_invalid_values_ignored(self) -> None:
        data = Settings().to_dict()
        data["spellcheck"]["service"] = 123  # неверный тип — дефолт
        data["spellcheck"]["unknown"] = "x"
        sc = Settings.from_dict(data).spellcheck
        assert sc.service == "yandex"


class _FakeSpellchecker:
    def __init__(self, result: SpellResult | None = None, error: Exception | None = None):
        self.calls: list[tuple[str, str]] = []
        self.result = result
        self.error = error

    def check(self, text: str, lang: str):
        self.calls.append((text, lang))
        if self.error is not None:
            raise self.error
        return self.result or SpellResult(text=text, issues=())


class TestRuntimeSpellcheck:
    def _runtime(self, spellchecker, copied: list[str | None]):
        import os
        import sys

        sys.path.insert(0, os.path.dirname(__file__))
        from test_runtime import FakePorts

        ports = FakePorts()
        ports.copied = copied
        settings = Settings()
        settings.autoreplace_enabled = False
        from pswitcher.runtime import Runtime

        return Runtime(settings, ports=ports.to_ports(), spellchecker=spellchecker), ports

    def test_hotkey_fires_check(self) -> None:
        result = SpellResult(
            text="превет мир",
            issues=(SpellIssue(0, 6, "превет", ("привет",)),),
        )
        fake = _FakeSpellchecker(result)
        runtime, ports = self._runtime(fake, copied=["превет мир"])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["l"])
        assert fake.calls == [("превет мир", "ru")]  # язык по буквам
        assert ports.pasted == ["привет мир"]

    def test_language_from_settings(self) -> None:
        fake = _FakeSpellchecker()
        runtime, _ = self._runtime(fake, copied=["hello world"])
        runtime.settings.spellcheck.language = "ru"
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["l"])
        assert fake.calls[0][1] == "ru"

    def test_no_selection_noop(self) -> None:
        fake = _FakeSpellchecker()
        runtime, ports = self._runtime(fake, copied=[None])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["l"])
        assert fake.calls == []
        assert ports.pasted == []

    def test_error_no_paste(self) -> None:
        fake = _FakeSpellchecker(error=SpellcheckError("сеть"))
        runtime, ports = self._runtime(fake, copied=["превет"])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["l"])
        assert ports.pasted == []

    def test_no_changes_no_paste(self) -> None:
        fake = _FakeSpellchecker()  # пустой результат
        runtime, ports = self._runtime(fake, copied=["чистый текст"])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["l"])
        assert ports.pasted == []
