"""Исключения: приложения (по exe) и слова, которые не трогает автоопределение.

Приложение-исключение (по умолчанию — менеджеры паролей): в нём нет никаких
вмешательств — ни автозамены, ни ручных операций над текстом. Слово-исключение
(например, ник или аббревиатура): детектор раскладки его не переключает.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from typing import Final


def normalize_app_name(name: str) -> str:
    """Нормализовать имя процесса: lower, без .exe."""
    name = name.strip().lower()
    if name.endswith(".exe"):
        name = name[:-4]
    return name


def normalize_word(word: str) -> str:
    """Нормализовать слово-исключение: lower, без пробелов."""
    return word.strip().lower()


#: приложения-исключения по умолчанию: менеджеры паролей
DEFAULT_EXCLUDED_APPS: Final[frozenset[str]] = frozenset(
    {
        "keepass",
        "keepassxc",
        "keepassxc-proxy",
        "1password",
        "bitwarden",
        "lastpass",
        "dashlane",
        "enpass",
        "roboform",
        "passwordsafe",
        "pwsafe",
        "authenticator",
        "authy",
    }
)


@dataclasses.dataclass
class Exclusions:
    """Активный набор исключений (собирается из настроек)."""

    apps: frozenset[str] = dataclasses.field(default_factory=lambda: DEFAULT_EXCLUDED_APPS)
    words: frozenset[str] = dataclasses.field(default_factory=frozenset)

    @classmethod
    def from_settings(
        cls, excluded_apps: Iterable[str], excluded_words: Iterable[str]
    ) -> Exclusions:
        """Собрать исключения из списков настроек (дубль-имена допустимы)."""
        apps = frozenset(DEFAULT_EXCLUDED_APPS | {normalize_app_name(a) for a in excluded_apps})
        words = frozenset({normalize_word(w) for w in excluded_words if w.strip()})
        return cls(apps=apps, words=words)

    def is_app_excluded(self, process_name: str | None) -> bool:
        """True, если процесс (имя exe) в исключениях."""
        if not process_name:
            return False
        return normalize_app_name(process_name) in self.apps

    def is_word_excluded(self, word: str) -> bool:
        """True, если слово (в любом регистре) в исключениях."""
        return normalize_word(word) in self.words
