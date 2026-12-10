"""Сетевая политика: запрет отправки текста на сторонние сервисы.

Режим «только внутренняя сеть»: текст пользователя уходит лишь на
локальные адреса — localhost, loopback, приватные диапазоны IPv4
(RFC 1918) и IPv6 (ULA fc00::/7, link-local fe80::/10) — либо на
хосты с суффиксами локальной сети (.local, .lan, .internal, .home).
Публичные сервисы (Яндекс Спеллер, api.languagetool.org, OpenRouter,
Groq и любые внешние LLM-серверы) блокируются, пока режим включён.

Политика централизована здесь, а проверяется в Runtime перед каждым
действием, которое отправляет текст наружу: онлайн-проверка, AI-коррекция,
перевод и отбор слов для словаря. Офлайн-функции работают всегда.
"""

from __future__ import annotations

import contextlib
import ipaddress
import logging
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

#: суффиксы доменов, считающиеся внутренней сетью
LOCAL_DOMAIN_SUFFIXES: tuple[str, ...] = (
    ".local",
    ".lan",
    ".internal",
    ".home",
    ".home.arpa",
    ".corp",
)

#: человеческое описание режима (для интерфейсов)
LOCAL_ONLY_DESCRIPTION = (
    "только внутренняя сеть: localhost, приватные адреса "
    "(10.x.x.x, 172.16–31.x.x, 192.168.x.x), домены .local/.lan/.internal"
)


def is_local_hostname(host: str) -> bool:
    """True, если хост — адрес внутренней сети (см. LOCAL_DOMAIN_SUFFIXES)."""
    host = (host or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost":
        return True
    if host.startswith("[") and host.endswith("]"):  # [::1] из urlsplit
        host = host[1:-1]
    # зонный индекс link-local IPv6 (fe80::1%eth0)
    host = host.split("%", 1)[0]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return any(host.endswith(suffix) for suffix in LOCAL_DOMAIN_SUFFIXES)
    if address.version == 6:
        return address.is_loopback or address.is_private or address.is_link_local
    return address.is_private or address.is_loopback or address.is_link_local


def is_local_url(url: str) -> bool:
    """True, если base_url указывает на хост внутренней сети."""
    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        return False
    return is_local_hostname(host or "")


class NetworkPolicy:
    """Политика исходящего трафика с текстом пользователя.

    local_network_only=False (по умолчанию): сторонние сервисы
    разрешены — текст всё равно уходит только по горячей клавише.
    local_network_only=True: разрешены только внутренние адреса.
    """

    def __init__(self, local_network_only: bool = False) -> None:
        self.local_network_only = local_network_only

    def allows_url(self, url: str) -> bool:
        """Разрешён ли запрос на этот URL по текущей политике."""
        if not self.local_network_only:
            return True
        return is_local_url(url)

    def blocked_reason(self, url: str) -> str | None:
        """Причина запрета для URL (None — запрос разрешён)."""
        if self.allows_url(url):
            return None
        host = ""
        with contextlib.suppress(ValueError):
            host = urlsplit(url.strip()).hostname or ""
        return (
            f"«{host or url}» — сторонний сервис; включён режим "
            f"«{LOCAL_ONLY_DESCRIPTION}»"
        )

    def guard(self, url: str, *, what: str) -> bool:
        """Проверить URL перед запросом; при запрете — запись в лог.

        `what` — действие для лога («AI-коррекция», «перевод», …).
        Возвращает True, если запрос разрешён.
        """
        reason = self.blocked_reason(url)
        if reason is not None:
            logger.warning("%s заблокирована сетевой политикой: %s", what, reason)
            return False
        return True
