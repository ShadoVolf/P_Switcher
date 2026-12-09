"""Настройки приложения: горячие клавиши, автозамена, персистентность в JSON.

Настройки применяются без перезапуска: Runtime хранит ссылку на объект
Settings и читает его на каждое событие; load() возвращает новый объект,
который передаётся в runtime.apply_settings().
"""

from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path
from typing import Any

from pswitcher.core.exclusions import DEFAULT_EXCLUDED_APPS
from pswitcher.core.hotkeys import Hotkey, HotkeyError, find_conflicts, parse_hotkeys

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class HotkeySettings:
    """Спеки хоткеев по действиям; None — действие выключено."""

    convert_last_word: str | None = "Pause"
    convert_selection: str | None = "Shift+Pause"
    switch_layout: str | None = "RControl"
    toggle_autoreplace: str | None = "Ctrl+Alt+Insert"
    check_spelling: str | None = "Ctrl+Alt+L"

    def specs(self) -> dict[str, str | None]:
        return {
            "convert_last_word": self.convert_last_word,
            "convert_selection": self.convert_selection,
            "switch_layout": self.switch_layout,
            "toggle_autoreplace": self.toggle_autoreplace,
            "check_spelling": self.check_spelling,
        }

    def parse(self) -> dict[str, Hotkey]:
        """Разобрать спеки в Hotkey; невалидные заменяются дефолтом с логом."""
        defaults = HotkeySettings()
        result: dict[str, Hotkey] = {}
        for action, spec in self.specs().items():
            if spec is None:
                continue
            try:
                hk = Hotkey.parse(spec)
            except HotkeyError as exc:
                fallback = getattr(defaults, action)
                logger.warning(
                    "невалидный хоткей %r для %s (%s); использую %r",
                    spec,
                    action,
                    exc,
                    fallback,
                )
                if fallback is not None:
                    result[action] = Hotkey.parse(fallback)
                continue
            result[action] = hk
        return result


@dataclasses.dataclass
class SpellcheckSettings:
    """Настройки онлайн-проверки орфографии."""

    #: сервис: LanguageTool или Яндекс Спеллер
    service: str = "yandex"
    #: базовый URL LanguageTool (свой сервер)
    languagetool_url: str = "https://api.languagetool.org"
    #: отключать стилистические правила LanguageTool
    languagetool_disable_style: bool = True
    #: язык: auto — по буквам, иначе ru/en
    language: str = "auto"


@dataclasses.dataclass
class Settings:
    """Настройки P_Switcher (разделы добавляются по этапам плана)."""

    autoreplace_enabled: bool = True
    min_word_len: int = 2
    hotkeys: HotkeySettings = dataclasses.field(default_factory=HotkeySettings)
    #: приложения-исключения (имена exe, lower, без .exe)
    excluded_apps: list[str] = dataclasses.field(
        default_factory=lambda: sorted(DEFAULT_EXCLUDED_APPS)
    )
    #: слова-исключения: детектор их не переключает
    excluded_words: list[str] = dataclasses.field(default_factory=list)
    spellcheck: SpellcheckSettings = dataclasses.field(default_factory=SpellcheckSettings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "autoreplace_enabled": self.autoreplace_enabled,
            "min_word_len": self.min_word_len,
            "hotkeys": dataclasses.asdict(self.hotkeys),
            "excluded_apps": list(self.excluded_apps),
            "excluded_words": list(self.excluded_words),
            "spellcheck": dataclasses.asdict(self.spellcheck),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> Settings:
        """Собрать настройки из словаря; неизвестные ключи игнорируются."""
        settings = cls()
        if not isinstance(data, dict):
            return settings
        for field in dataclasses.fields(cls):
            if field.name not in data:
                continue
            value = data[field.name]
            if field.name == "hotkeys" and isinstance(value, dict):
                hk = HotkeySettings()
                for k, v in value.items():
                    if hasattr(hk, k):
                        setattr(hk, k, v)
                settings.hotkeys = hk
            elif field.name == "spellcheck" and isinstance(value, dict):
                sc = SpellcheckSettings()
                for k, v in value.items():
                    if hasattr(sc, k) and isinstance(v, type(getattr(sc, k))):
                        setattr(sc, k, v)
                settings.spellcheck = sc
            elif field.name in ("excluded_apps", "excluded_words") and isinstance(value, list):
                setattr(settings, field.name, [str(v) for v in value])
            elif isinstance(value, type(getattr(settings, field.name))):
                setattr(settings, field.name, value)
        return settings

    def save(self, path: Path | str) -> None:
        """Сохранить настройки в JSON."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path | str) -> Settings:
        """Загрузить настройки; при отсутствии/повреждении — дефолтные."""
        p = Path(path)
        if not p.exists():
            return cls()
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.warning("настройки %s повреждены, использую дефолтные", p)
            return cls()
        return cls.from_dict(data)


def hotkey_conflicts(settings: Settings) -> dict[str, list[str]]:
    """Конфликты хоткеев текущих настроек (для проверки перед сохранением)."""
    return find_conflicts(parse_hotkeys(settings.hotkeys.specs()))
