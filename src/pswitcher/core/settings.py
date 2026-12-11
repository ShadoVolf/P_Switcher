"""Настройки приложения: горячие клавиши, автозамена, персистентность в JSON.

Настройки применяются без перезапуска: Runtime хранит ссылку на объект
Settings и читает его на каждое событие; load() возвращает новый объект,
который передаётся в runtime.apply_settings().
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from pswitcher.core.exclusions import DEFAULT_EXCLUDED_APPS
from pswitcher.core.hotkeys import Hotkey, HotkeyError, find_conflicts, parse_hotkeys
from pswitcher.core.templates import TemplateEntry

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class HotkeySettings:
    """Спеки хоткеев по действиям; None — действие выключено."""

    convert_last_word: str | None = "Pause"
    convert_selection: str | None = "Shift+Pause"
    switch_layout: str | None = "RControl"
    toggle_autoreplace: str | None = "Ctrl+Alt+Insert"
    check_spelling: str | None = "Ctrl+Alt+L"
    ai_correct: str | None = "Ctrl+Shift+F"
    #: офлайн-проверка опечаток (результат в окне подтверждения)
    check_typos: str | None = None
    #: окно истории буфера обмена и шаблонов
    clipboard_window: str | None = "Ctrl+`"
    #: перевод выделенного текста через LLM
    translate_selection: str | None = "Ctrl+Alt+T"
    #: AI-автозамена последнего слова через LLM (опечатки/раскладка)
    ai_convert_last_word: str | None = "Ctrl+Pause"

    def specs(self) -> dict[str, str | None]:
        return {
            "convert_last_word": self.convert_last_word,
            "convert_selection": self.convert_selection,
            "switch_layout": self.switch_layout,
            "toggle_autoreplace": self.toggle_autoreplace,
            "check_spelling": self.check_spelling,
            "ai_correct": self.ai_correct,
            "check_typos": self.check_typos,
            "clipboard_window": self.clipboard_window,
            "translate_selection": self.translate_selection,
            "ai_convert_last_word": self.ai_convert_last_word,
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
class AIProfileSettings:
    """Подключение к OpenAI-совместимому серверу (Ollama/OpenRouter/Groq/свой)."""

    #: имя профиля (для быстрого переключения из трея/хоткеем)
    name: str = "Ollama"
    #: ollama | openrouter | groq | custom
    provider: str = "ollama"
    #: базовый URL (пусто — из пресета провайдера)
    base_url: str = ""
    #: модель по умолчанию (пусто — из пресета)
    model: str = ""
    #: ключ API: base64(DPAPI-blob); открытый текст не хранится
    api_key_encrypted: str | None = None
    #: запасные модели (параллельно, первый нормальный ответ)
    fallback_models: list[str] = dataclasses.field(default_factory=list)
    timeout_s: float = 30.0
    #: прокси HTTP/SOCKS5
    proxy: str | None = None


@dataclasses.dataclass
class AISettings:
    """Настройки AI-коррекции."""

    profiles: list[AIProfileSettings] = dataclasses.field(
        default_factory=lambda: [AIProfileSettings()]
    )
    #: активный профиль (быстрое переключение)
    active_profile: str = "Ollama"
    #: предупреждение при числе правок >= порога
    max_edits_warning: int = 10
    #: писать отправленные промпты и ответы LLM в лог/консоль
    log_prompts: bool = True
    #: AI-автозамена последнего слова по пробелу через LLM (текст
    #: отправляется автоматически — галочка по умолчанию выключена)
    autoreplace_llm: bool = False

    def active(self) -> AIProfileSettings | None:
        for profile in self.profiles:
            if profile.name == self.active_profile:
                return profile
        return self.profiles[0] if self.profiles else None


@dataclasses.dataclass
class NetworkSettings:
    """Сетевая политика отправки текста на внешние сервисы."""

    #: только внутренняя сеть: сторонние сервисы (онлайн-проверка,
    #: внешние LLM) запрещены, разрешены localhost и приватные адреса
    local_network_only: bool = False


@dataclasses.dataclass
class TranslateSettings:
    """Настройки смены языка текста через LLM (перевода)."""

    #: фича включена галочкой в настройках: хоткей Ctrl+Alt+T, меню
    #: перевода по ПКМ и перевод последнего слова работают;
    #: False — смена языка текста через LLM полностью выключена
    enabled: bool = True
    #: целевой язык: auto (авто — противоположный исходному), en или ru.
    #: Дефолт auto: фиксированный «en» переводил английский текст
    #: «на английский» — противоречивый промпт, «перевод не работает»
    target_lang: str = "auto"
    #: меню перевода по правой кнопке мыши:
    #: off — выключено; ctrl_right — Ctrl+ПКМ; right — любая ПКМ
    right_click: str = "off"
    #: не ставить WH_MOUSE_LL в удалённых (RDP) сессиях: LL-хук мыши
    #: добавляет задержку каждому событию мыши, в удалённой сессии
    #: это заметно (#39). Dameware/VNC флаг RDP не ставят — их
    #: обработка: держать меню ПКМ выключенным (тогда хука нет вовсе)
    right_click_remote_off: bool = True


@dataclasses.dataclass
class WebConsoleSettings:
    """Настройки веб-консоли (FastAPI + uvicorn в потоке приложения).

    По образцу веб-консоли RocketBot: статус, автозамена, раскладка,
    AI-профиль, исключения, настройки config.json, журнал, WebSocket.
    Безопасность: по умолчанию доступ только с этого ПК (host
    127.0.0.1) и без токена; для доступа из сети задайте host 0.0.0.0
    и токен (заголовок X-PSW-Token).
    """

    #: консоль включена галочкой (по умолчанию выключена — приватность):
    #: при старте приложения поднимается HTTP-сервер в потоке-демоне
    enabled: bool = False
    #: адрес привязки: 127.0.0.1 — только с этого ПК; 0.0.0.0 — из сети
    host: str = "127.0.0.1"
    #: порт веб-консоли
    port: int = 8765
    #: токен доступа (X-PSW-Token или ?token= для WebSocket); пусто —
    #: без авторизации (допустимо только при host 127.0.0.1)
    token: str = ""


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
    ai: AISettings = dataclasses.field(default_factory=AISettings)
    #: перевод выделенного текста через LLM
    translate: TranslateSettings = dataclasses.field(default_factory=TranslateSettings)
    #: сетевая политика (только внутренняя сеть)
    network: NetworkSettings = dataclasses.field(default_factory=NetworkSettings)
    #: веб-консоль (управление из браузера, по образцу RocketBot)
    web_console: WebConsoleSettings = dataclasses.field(
        default_factory=WebConsoleSettings
    )
    #: каталог с пользовательскими частотными словарями (en.txt / ru.txt)
    dict_dir: str = ""
    #: шаблоны текста ({date}/{time}/{datetime}), хоткей у каждого
    templates: list[TemplateEntry] = dataclasses.field(default_factory=list)
    #: автозапуск с Windows (ключ Run в HKCU)
    autostart: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "autoreplace_enabled": self.autoreplace_enabled,
            "min_word_len": self.min_word_len,
            "hotkeys": dataclasses.asdict(self.hotkeys),
            "excluded_apps": list(self.excluded_apps),
            "excluded_words": list(self.excluded_words),
            "spellcheck": dataclasses.asdict(self.spellcheck),
            "ai": dataclasses.asdict(self.ai),
            "translate": dataclasses.asdict(self.translate),
            "network": dataclasses.asdict(self.network),
            "web_console": dataclasses.asdict(self.web_console),
            "dict_dir": self.dict_dir,
            "templates": [dataclasses.asdict(t) for t in self.templates],
            "autostart": self.autostart,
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
            elif field.name == "translate":
                # секция — словарь; не-словарь игнорируется (тип: TranslateSettings)
                if isinstance(value, dict):
                    tr = TranslateSettings()
                    enabled = value.get("enabled")
                    if isinstance(enabled, bool):
                        tr.enabled = enabled
                    target = value.get("target_lang")
                    if isinstance(target, str) and target in ("auto", "ru", "en"):
                        tr.target_lang = target
                    right_click = value.get("right_click")
                    if isinstance(right_click, str) and right_click in (
                        "off",
                        "ctrl_right",
                        "right",
                    ):
                        tr.right_click = right_click
                    remote_off = value.get("right_click_remote_off")
                    if isinstance(remote_off, bool):
                        tr.right_click_remote_off = remote_off
                    settings.translate = tr
            elif field.name == "network":
                # секция — словарь; не-словарь игнорируется (тип: NetworkSettings)
                if isinstance(value, dict):
                    net = NetworkSettings()
                    local_only = value.get("local_network_only")
                    if isinstance(local_only, bool):
                        net.local_network_only = local_only
                    settings.network = net
            elif field.name == "web_console":
                # секция — словарь; не-словарь игнорируется (WebConsoleSettings)
                if isinstance(value, dict):
                    wc = WebConsoleSettings()
                    enabled = value.get("enabled")
                    if isinstance(enabled, bool):
                        wc.enabled = enabled
                    host = value.get("host")
                    if isinstance(host, str) and host.strip():
                        wc.host = host.strip()
                    port = value.get("port")
                    if (
                        isinstance(port, int)
                        and not isinstance(port, bool)
                        and 1 <= port <= 65535
                    ):
                        wc.port = port
                    token = value.get("token")
                    if isinstance(token, str):
                        wc.token = token.strip()
                    settings.web_console = wc
            elif field.name == "ai" and isinstance(value, dict):
                ai = AISettings()
                active = value.get("active_profile")
                if isinstance(active, str):
                    ai.active_profile = active
                warn = value.get("max_edits_warning")
                if isinstance(warn, int) and not isinstance(warn, bool):
                    ai.max_edits_warning = warn
                log_prompts = value.get("log_prompts")
                if isinstance(log_prompts, bool):
                    ai.log_prompts = log_prompts
                autoreplace_llm = value.get("autoreplace_llm")
                if isinstance(autoreplace_llm, bool):
                    ai.autoreplace_llm = autoreplace_llm
                profiles = value.get("profiles")
                if isinstance(profiles, list):
                    parsed: list[AIProfileSettings] = []
                    for item in profiles:
                        if not isinstance(item, dict):
                            continue
                        p = AIProfileSettings()
                        for k, v in item.items():
                            if k == "fallback_models" and isinstance(v, list):
                                p.fallback_models = [str(m) for m in v]
                            elif (
                                k == "timeout_s"
                                and isinstance(v, (int, float))
                                and not isinstance(v, bool)
                            ):
                                p.timeout_s = float(v)
                            elif isinstance(v, str) and hasattr(p, k):
                                setattr(p, k, v)
                        parsed.append(p)
                    if parsed:
                        ai.profiles = parsed
                settings.ai = ai
            elif field.name in ("excluded_apps", "excluded_words") and isinstance(value, list):
                setattr(settings, field.name, [str(v) for v in value])
            elif field.name == "templates" and isinstance(value, list):
                parsed_templates: list[TemplateEntry] = []
                for item in value:
                    if not isinstance(item, dict):
                        continue
                    t = TemplateEntry()
                    if isinstance(item.get("name"), str):
                        t.name = item["name"]
                    if isinstance(item.get("body"), str):
                        t.body = item["body"]
                    hotkey = item.get("hotkey")
                    t.hotkey = hotkey if isinstance(hotkey, str) else None
                    parsed_templates.append(t)
                settings.templates = parsed_templates
            elif isinstance(value, type(getattr(settings, field.name))):
                setattr(settings, field.name, value)
        return settings

    def save(self, path: Path | str) -> None:
        """Сохранить настройки в JSON (атомарно: временный файл + replace).

        Атомарная запись защищает config.json от повреждения при обрыве
        (portable-файл рядом с exe может лежать и на флешке): во время
        замены старая версия всегда остаётся целой. Временный файл —
        с суффиксом потока: сохранения из разных потоков приложения
        (переключение автозамены из потока хука и PUT /api/settings из
        потока веб-консоли, #43) пишут в разные файлы и не сталкиваются
        на одном *.tmp.
        """
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"
        tmp = p.with_name(f"{p.name}.{threading.get_ident()}.tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, p)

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
