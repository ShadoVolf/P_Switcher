"""Тесты сетевой политики: классификация хостов, режим «только внутренняя сеть»."""

from __future__ import annotations

import logging

from pswitcher.core.netpolicy import (
    LOCAL_ONLY_DESCRIPTION,
    NetworkPolicy,
    is_local_hostname,
    is_local_url,
)
from pswitcher.core.settings import NetworkSettings, Settings


class TestIsLocalHostname:
    def test_localhost_names(self) -> None:
        for host in ("localhost", "LOCALHOST", "localhost."):
            assert is_local_hostname(host)

    def test_loopback_ipv4(self) -> None:
        for host in ("127.0.0.1", "127.1.2.3"):
            assert is_local_hostname(host)

    def test_private_ipv4(self) -> None:
        for host in (
            "10.0.0.5",
            "10.255.255.255",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.1.10",
            "169.254.7.7",
        ):
            assert is_local_hostname(host)

    def test_public_ipv4_is_external(self) -> None:
        for host in ("8.8.8.8", "172.32.0.1", "172.15.255.255", "1.1.1.1", "93.184.216.34"):
            assert not is_local_hostname(host)

    def test_ipv6(self) -> None:
        for host in ("::1", "fe80::1", "fd00::1234", "fc00::abcd", "fe80::1%eth0"):
            assert is_local_hostname(host)
        assert not is_local_hostname("2607:f8b0:4004:800::200e")

    def test_local_domain_suffixes(self) -> None:
        for host in ("server.local", "llm.lan", "api.internal", "myhost.home"):
            assert is_local_hostname(host)
        for host in ("evil.com", "local.com", "api.lan.example.com", "internal"):
            assert not is_local_hostname(host)

    def test_empty_host(self) -> None:
        assert not is_local_hostname("")
        assert not is_local_hostname("   ")


class TestIsLocalUrl:
    def test_urls(self) -> None:
        assert is_local_url("http://localhost:11434/v1")
        assert is_local_url("http://10.0.0.3:8000/v1")
        assert is_local_url("https://llm.internal.corp/v1")
        assert not is_local_url("https://openrouter.ai/api/v1")
        assert not is_local_url("https://api.groq.com/openai/v1")
        assert not is_local_url("")

    def test_invalid_url_is_external(self) -> None:
        # битая строка трактуется консервативно: как сторонний адрес
        assert not is_local_url("http://[::broken")
        assert not is_local_url("not a url")


class TestNetworkPolicy:
    def test_default_allows_everything(self) -> None:
        policy = NetworkPolicy()
        assert policy.allows_url("https://api.groq.com/openai/v1")
        assert policy.blocked_reason("https://api.groq.com/openai/v1") is None

    def test_local_only_blocks_external(self) -> None:
        policy = NetworkPolicy(local_network_only=True)
        assert not policy.allows_url("https://openrouter.ai/api/v1")
        reason = policy.blocked_reason("https://openrouter.ai/api/v1")
        assert reason is not None
        assert "сторонний сервис" in reason

    def test_local_only_allows_private(self) -> None:
        policy = NetworkPolicy(local_network_only=True)
        assert policy.allows_url("http://localhost:11434/v1")
        assert policy.allows_url("http://192.168.1.50:8000/v1")
        assert policy.allows_url("http://llm.lan/v1")

    def test_guard_logs_blocked(self, caplog) -> None:
        policy = NetworkPolicy(local_network_only=True)
        with caplog.at_level(logging.WARNING):
            assert not policy.guard("https://api.groq.com/openai/v1", what="Перевод")
        assert "Перевод" in caplog.text
        assert policy.guard("http://localhost:11434/v1", what="Перевод")


class TestNetworkSettings:
    def test_default_off(self) -> None:
        assert not Settings().network.local_network_only
        assert not NetworkSettings().local_network_only

    def test_roundtrip(self) -> None:
        s = Settings()
        s.network.local_network_only = True
        restored = Settings.from_dict(s.to_dict())
        assert restored.network.local_network_only

    def test_from_dict_ignores_garbage(self) -> None:
        s = Settings.from_dict({"network": {"local_network_only": "да"}})
        assert not s.network.local_network_only  # не-bool отброшен
        s = Settings.from_dict({"network": True})
        assert not s.network.local_network_only  # не-словарь отброшен

    def test_description_mention(self) -> None:
        assert "внутренняя" in LOCAL_ONLY_DESCRIPTION
