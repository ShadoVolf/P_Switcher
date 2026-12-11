"""Тесты веб-консоли: API, токен, маскирование ключей (TestClient).

Создание Runtime поднимает встроенные словари — тесты собирают
Runtime с фейковыми портами (как в test_runtime.py), сеть не нужна.
"""

from __future__ import annotations

import logging

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient

from pswitcher import __version__
from pswitcher.core.settings import Settings
from pswitcher.runtime import Runtime
from pswitcher.webconsole import LOG_BUFFER_SIZE, WebConsole, create_app
from test_runtime import (
    FakePorts,
)


def make_client(settings: Settings | None = None) -> tuple[TestClient, Runtime, FakePorts]:
    """Клиент консоли над Runtime с фейковыми портами."""
    fake = FakePorts()
    runtime = Runtime(settings or Settings(), ports=fake.to_ports())
    app = create_app(runtime)
    return TestClient(app), runtime, fake


class TestStatus:
    def test_status_reflects_runtime(self) -> None:
        client, runtime, _fake = make_client()
        data = client.get("/api/status").json()
        assert data["version"] == __version__
        assert data["autoreplace"] is True
        assert data["ai_autoreplace"] is False
        assert data["layout"] == "en"
        assert data["hook_running"] is False
        assert data["ai_profile"] == runtime.settings.ai.active_profile
        assert "Ollama" in data["ai_profiles"]
        # дефолтный профиль Ollama существует — корректор собирается без ключа
        assert data["ai_configured"] == (runtime.ai_corrector is not None)
        assert data["translate_enabled"] is True
        assert data["right_click"] == "off"
        assert data["web"]["enabled"] is False

    def test_status_track_toggles(self) -> None:
        client, runtime, _fake = make_client()
        runtime.toggle_autoreplace()
        assert client.get("/api/status").json()["autoreplace"] is False

    def test_status_track_ai_toggle(self) -> None:
        """Переключатель авто-проверки орфографии (#44) виден в статусе."""
        client, runtime, _fake = make_client()
        runtime.toggle_ai_autoreplace()
        assert client.get("/api/status").json()["ai_autoreplace"] is True


class TestActions:
    def test_autoreplace_enabled_false(self) -> None:
        client, _runtime, _fake = make_client()
        data = client.post("/api/autoreplace", json={"enabled": False}).json()
        assert data["autoreplace"] is False

    def test_autoreplace_invalid_payload_422(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.post("/api/autoreplace", json={"enabled": "да"}).status_code == 422
        assert client.post("/api/autoreplace", json=None).status_code == 422

    def test_layout_switch(self) -> None:
        client, _runtime, fake = make_client()
        data = client.post("/api/layout").json()
        assert data["ok"] is True
        assert fake.switch_calls == ["ru"]

    def test_word_exclude_normalizes(self) -> None:
        client, runtime, _fake = make_client()
        data = client.post("/api/word/exclude", json={"word": " Ghbdtn "}).json()
        assert data["excluded_words"] == ["ghbdtn"]
        assert runtime.settings.excluded_words == ["ghbdtn"]

    def test_word_exclude_invalid_422(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.post("/api/word/exclude", json={"word": "   "}).status_code == 422
        assert client.post("/api/word/exclude", json=None).status_code == 422

    def test_ai_profile_switch(self) -> None:
        settings = Settings()
        from pswitcher.core.settings import AIProfileSettings

        settings.ai.profiles.append(AIProfileSettings(name="Groq"))
        client, runtime, _fake = make_client(settings)
        data = client.post("/api/ai/profile", json={"name": "Groq"}).json()
        assert data["active_profile"] == "Groq"
        assert runtime.settings.ai.active_profile == "Groq"

    def test_ai_profile_unknown_404(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.post("/api/ai/profile", json={"name": "Нет"}).status_code == 404


class TestSettings:
    def test_get_masks_api_key(self) -> None:
        settings = Settings()
        settings.ai.profiles[0].api_key_encrypted = "dpapi-blob"
        client, _runtime, _fake = make_client(settings)
        data = client.get("/api/settings").json()
        assert data["ai"]["profiles"][0]["api_key_encrypted"] == "****"
        assert data["translate"]["right_click"] == "off"

    def test_put_applies_and_preserves_masked_key(self) -> None:
        settings = Settings()
        settings.ai.profiles[0].api_key_encrypted = "dpapi-blob"
        client, runtime, _fake = make_client(settings)
        current = client.get("/api/settings").json()
        current["autoreplace_enabled"] = False
        data = client.put("/api/settings", json=current).json()
        assert data["ok"] is True
        assert runtime.settings.autoreplace_enabled is False
        # маска «****» не перезаписала настоящий DPAPI-блоб
        assert runtime.settings.ai.profiles[0].api_key_encrypted == "dpapi-blob"

    def test_put_roundtrips_web_console_section(self) -> None:
        client, runtime, _fake = make_client()
        payload = runtime.settings.to_dict()
        payload["web_console"] = {
            "enabled": True,
            "host": " 0.0.0.0 ",
            "port": 9000,
            "token": " s3cret ",
        }
        client.put("/api/settings", json=payload)
        wc = runtime.settings.web_console
        assert wc.enabled is True
        assert wc.host == "0.0.0.0"
        assert wc.port == 9000
        assert wc.token == "s3cret"

    def test_put_invalid_body_422(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.put("/api/settings", json="строка").status_code == 422


class TestSettingsKeys:
    """Ключи API из формы консоли: открытый ключ шифруется, блоб хранится."""

    def _client_with_protector(self) -> tuple[TestClient, Runtime, FakePorts]:
        from test_ai import FakeProtector

        settings = Settings()
        runtime = Runtime(
            settings, ports=FakePorts().to_ports(), key_protector=FakeProtector()
        )
        app = create_app(runtime)
        return TestClient(app), runtime, None

    def test_put_plaintext_key_is_encrypted(self) -> None:
        from pswitcher.core.ai import decrypt_api_key

        client, runtime, _fake = self._client_with_protector()
        payload = runtime.settings.to_dict()
        payload["ai"]["profiles"][0]["api_key_encrypted"] = "my-plain-key"
        client.put("/api/settings", json=payload)
        stored = runtime.settings.ai.profiles[0].api_key_encrypted
        assert stored != "my-plain-key"
        assert stored is not None
        # ключ можно вернуть обратно расшифровкой
        assert decrypt_api_key(stored, runtime.key_protector) == "my-plain-key"

    def test_put_stored_blob_kept_as_is(self) -> None:
        from pswitcher.core.ai import encrypt_api_key

        client, runtime, _fake = self._client_with_protector()
        blob = encrypt_api_key("real-key", runtime.key_protector)
        payload = runtime.settings.to_dict()
        payload["ai"]["profiles"][0]["api_key_encrypted"] = blob
        client.put("/api/settings", json=payload)
        assert runtime.settings.ai.profiles[0].api_key_encrypted == blob

    def test_put_mask_still_preserves_key(self) -> None:
        from pswitcher.core.ai import encrypt_api_key

        client, runtime, _fake = self._client_with_protector()
        blob = encrypt_api_key("real-key", runtime.key_protector)
        runtime.settings.ai.profiles[0].api_key_encrypted = blob
        current = client.get("/api/settings").json()
        assert current["ai"]["profiles"][0]["api_key_encrypted"] == "****"
        client.put("/api/settings", json=current)
        assert runtime.settings.ai.profiles[0].api_key_encrypted == blob

    def test_put_autostart_applies_without_registry(self, monkeypatch) -> None:
        """Не Windows: ключа реестра нет, галочка применяется в настройках."""
        client, runtime, _fake = self._client_with_protector()
        payload = runtime.settings.to_dict()
        payload["autostart"] = True
        data = client.put("/api/settings", json=payload)
        assert data.status_code == 200
        assert runtime.settings.autostart is True


class TestWordDict:
    """Слово в словарь через LLM: очередь, статус, валидация."""

    def test_post_starts_job_and_status_done(self, monkeypatch) -> None:
        from pswitcher.core.userdict import WordAddResult

        client, runtime, _fake = make_client()
        calls: list[tuple[str, str]] = []

        def fake_add(word: str, lang: str = "auto") -> WordAddResult:
            calls.append((word, lang))
            return WordAddResult(ok=True, word=word, lang="ru", detail="добавлено")

        monkeypatch.setattr(runtime, "add_word_to_dictionary", fake_add)
        resp = client.post("/api/word/dict", json={"word": "кот", "lang": "ru"})
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "queued": True}
        status = {"state": "pending"}
        import time as _time

        deadline = _time.monotonic() + 3.0
        while _time.monotonic() < deadline:
            status = client.get("/api/word/dict").json()
            if status["state"] == "done":
                break
            _time.sleep(0.05)
        assert status == {
            "state": "done",
            "ok": True,
            "word": "кот",
            "lang": "ru",
            "detail": "добавлено",
        }
        assert calls == [("кот", "ru")]

    def test_post_invalid_payload_422(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.post("/api/word/dict", json={"word": "   "}).status_code == 422
        assert client.post("/api/word/dict", json=None).status_code == 422
        assert client.post(
            "/api/word/dict", json={"word": "кот", "lang": "de"}
        ).status_code == 422

    def test_post_conflict_while_pending(self, monkeypatch) -> None:
        import threading

        client, runtime, _fake = make_client()
        release = threading.Event()

        def slow_add(word: str, lang: str = "auto"):
            release.wait(timeout=3.0)
            from pswitcher.core.userdict import WordAddResult

            return WordAddResult(ok=False, detail="отменено")

        monkeypatch.setattr(runtime, "add_word_to_dictionary", slow_add)
        first = client.post("/api/word/dict", json={"word": "кот"})
        assert first.status_code == 200
        second = client.post("/api/word/dict", json={"word": "пёс"})
        assert second.status_code == 409
        release.set()


class TestMetrics:
    """Монитор ресурсов: эндпоинт и живые метрики в WebSocket."""

    def test_metrics_endpoint_with_fake_provider(self) -> None:
        client, _runtime, _fake = make_client()

        class FakeMetrics:
            def sample(self) -> dict:
                return {
                    "available": True,
                    "process": {"pid": 1, "cpu": 12.5, "rss": 4096, "threads": 3, "uptime_s": 60},
                    "system": {"cpu": 40.0, "ram_used": 8, "ram_total": 16, "ram_percent": 50.0},
                }

        client.app.state.metrics = FakeMetrics()
        data = client.get("/api/metrics").json()
        assert data["available"] is True
        assert data["process"]["cpu"] == 12.5
        assert data["process"]["rss"] == 4096
        assert data["system"]["ram_percent"] == 50.0

    def test_metrics_default_provider_shape(self) -> None:
        """psutil есть (dev-зависимость) - живые метрики этого процесса."""
        pytest.importorskip("psutil")
        client, _runtime, _fake = make_client()
        data = client.get("/api/metrics").json()
        assert data["available"] is True
        assert data["process"]["pid"] > 0
        assert data["process"]["rss"] > 0
        assert data["process"]["threads"] >= 1
        assert data["system"]["ram_total"] > 0

    def test_ws_sends_metrics_messages(self) -> None:
        client, _runtime, _fake = make_client()
        with client as c, c.websocket_connect("/ws") as ws:
            first = ws.receive_json()
            assert first["type"] == "status"
            for _ in range(10):
                msg = ws.receive_json()
                if msg["type"] == "metrics":
                    break
            else:
                pytest.fail("метрики не пришли в WebSocket")
            assert msg["data"]["available"] in (True, False)

    def test_metrics_without_psutil_reports_unavailable(self) -> None:
        from pswitcher.webconsole import MetricsProvider

        provider = MetricsProvider()
        provider._psutil = None  # имитация отсутствия psutil
        assert provider.sample() == {"available": False}


class TestConsoleLifecycle:
    """Жизненный цикл консоли вне HTTP: url для открытия из трея."""

    def test_url_maps_wildcard_host(self) -> None:
        console = WebConsole(Runtime(Settings(), ports=FakePorts().to_ports()))
        assert console.url is None
        console._bound = ("0.0.0.0", 8765)
        assert console.url == "http://127.0.0.1:8765/"
        console._bound = ("127.0.0.1", 9001)
        assert console.url == "http://127.0.0.1:9001/"


class TestLogs:
    def test_log_records_in_buffer(self) -> None:
        client, _runtime, _fake = make_client()
        # эффективный уровень без настроек — WARNING: info не доходит до хендлера
        logging.getLogger("pswitcher.test").warning("запись журнала веб-консоли")
        data = client.get("/api/logs").json()
        assert any("запись журнала веб-консоли" in e["message"] for e in data["logs"])

    def test_limit_bounds(self) -> None:
        client, _runtime, _fake = make_client()
        ok = client.get("/api/logs?limit=5")
        assert ok.status_code == 200 and len(ok.json()["logs"]) <= 5
        assert client.get("/api/logs?limit=0").status_code == 422
        big = LOG_BUFFER_SIZE + 1
        assert client.get(f"/api/logs?limit={big}").status_code == 422


class TestToken:
    def test_open_without_token_in_settings(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.get("/api/status").status_code == 200

    def _with_token(self) -> TestClient:
        settings = Settings()
        settings.web_console.token = "s3cret"
        client, _runtime, _fake = make_client(settings)
        return client

    def test_missing_token_401(self) -> None:
        client = self._with_token()
        assert client.get("/api/status").status_code == 401

    def test_header_token_ok(self) -> None:
        client = self._with_token()
        ok = client.get("/api/status", headers={"X-PSW-Token": "s3cret"})
        assert ok.status_code == 200

    def test_query_token_ok(self) -> None:
        client = self._with_token()
        assert client.get("/api/status?token=s3cret").status_code == 200

    def test_wrong_token_401(self) -> None:
        client = self._with_token()
        bad = client.get("/api/status", headers={"X-PSW-Token": "wrong-token"})
        assert bad.status_code == 401


class TestWebSocket:
    """WS-тесты идут через with: нужен lifespan (привязка цикла, пингер)."""

    def test_ws_first_message_is_status(self) -> None:
        client, _runtime, _fake = make_client()
        with client as c, c.websocket_connect("/ws") as ws:
            msg = ws.receive_json()
        assert msg["type"] == "status"
        assert msg["data"]["version"] == __version__

    def test_ws_bad_token_closed(self) -> None:
        settings = Settings()
        settings.web_console.token = "s3cret"
        client, _runtime, _fake = make_client(settings)
        with (
            client as c,
            # закрытие соединения при неверном токене приходит исключением
            pytest.raises(Exception),  # noqa: B017
            c.websocket_connect("/ws"),
        ):
            pass

    def test_ws_good_token_connects(self) -> None:
        settings = Settings()
        settings.web_console.token = "s3cret"
        client, _runtime, _fake = make_client(settings)
        with client as c, c.websocket_connect("/ws?token=s3cret") as ws:
            msg = ws.receive_json()
        assert msg["type"] == "status"

    def test_ws_receives_log_records(self) -> None:
        client, _runtime, _fake = make_client()
        with client as c, c.websocket_connect("/ws") as ws:
            logging.getLogger("pswitcher.test").warning("живая запись в ws")
            # между событиями приходят периодические статусы: ищем запись
            for _ in range(10):
                msg = ws.receive_json()
                if msg["type"] == "log":
                    assert "живая запись в ws" in msg["record"]["message"]
                    break
            else:
                pytest.fail("запись журнала не пришла в WebSocket")

    def test_ws_receives_periodic_status(self) -> None:
        client, _runtime, _fake = make_client()
        with client as c, c.websocket_connect("/ws") as ws:
            first = ws.receive_json()
            assert first["type"] == "status"
            second = ws.receive_json()  # пингер шлёт статус каждые 2 с
            assert second["type"] == "status"


class TestStatic:
    """Статика webstatic монтируется на / (html=True)."""

    def test_index_served(self) -> None:
        client, _runtime, _fake = make_client()
        response = client.get("/")
        assert response.status_code == 200
        assert "P_Switcher" in response.text
        # только обычная раскладка в видимом тексте: без типографских знаков
        assert "\u2026" not in response.text  # многоточие
        assert "\u2192" not in response.text  # стрелка вправо

    def test_assets_served(self) -> None:
        client, _runtime, _fake = make_client()
        assert client.get("/style.css").status_code == 200
        assert client.get("/app.js").status_code == 200

    def test_api_routes_before_static(self) -> None:
        """Маршруты /api/* не перекрываются статикой."""
        client, _runtime, _fake = make_client()
        assert client.get("/api/status").status_code == 200
        assert client.get("/api/unknown").status_code == 404
