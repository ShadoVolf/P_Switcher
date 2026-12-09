"""Онлайн-проверка орфографии: LanguageTool и Яндекс Спеллер.

Оба сервиса подключаются на одну горячую клавишу (Ctrl+Alt+L), выбор —
в настройках. Ядро знает про HTTP только через httpx; тесты подменяют
транспорт (httpx.MockTransport).

- LanguageTool: публичный лимит 20 запросов в минуту — RateLimiter со
  счётчиком ожидания; свой сервер (base_url) и отключение стилистических
  правил.
- Яндекс Спеллер: до 10 000 символов на запрос — длинный текст режется
  на части по границам слов.
- Из каждого замечания берётся первая подсказка; межалфавитные замены
  (кириллица <-> латиница — результат переключенной раскладки) отбрасываются.
- Язык: автоопределение по буквам или из настроек.

Запросы уходят только по горячей клавише, никогда автоматически.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from collections import deque
from collections.abc import Callable
from typing import Any, Final, Protocol

import httpx

from pswitcher.core.layout import Language
from pswitcher.core.textops import EditSpan

logger = logging.getLogger(__name__)

#: LanguageTool: до 20 запросов в минуту на публичный API
LT_RATE_LIMIT = 20
LT_RATE_WINDOW = 60.0
#: LanguageTool: тело запроса до 75 КБ — режем с запасом
LT_MAX_BYTES = 70_000
#: Яндекс Спеллер: до 10 000 символов на запрос
YANDEX_MAX_CHARS = 10_000

DEFAULT_LT_URL = "https://api.languagetool.org"
DEFAULT_YANDEX_URL = "https://speller.yandex.net/services/spellservice.json/checkText"

_LT_LANGS: Final[dict[Language, str]] = {"ru": "ru-RU", "en": "en-US"}


class SpellcheckError(RuntimeError):
    """Ошибка онлайн-проверки (сеть, лимиты, формат ответа)."""


class RateLimitError(SpellcheckError):
    """Лимит запросов исчерпан и не освободился за timeout."""


def detect_language(text: str, default: Language = "en") -> Language:
    """Язык по буквам: преобладание кириллицы/латиницы."""
    ru = sum(1 for ch in text.lower() if "а" <= ch <= "я" or ch == "ё")
    en = sum(1 for ch in text.lower() if "a" <= ch <= "z")
    return "ru" if ru > en else "en" if en > 0 else default


def is_cross_alphabet(word: str, replacement: str) -> bool:
    """True, если замена переводит слово в другой алфавит (межалфавитная).

    «привет» -> «ghbdtn» — результат неверно набранной раскладки; такая
    подсказка отбрасывается. Смешанные и безбуквенные замены не трогаем.
    """
    def _alpha_kind(s: str) -> set[str]:
        kinds: set[str] = set()
        for ch in s.lower():
            if "а" <= ch <= "я" or ch == "ё":
                kinds.add("ru")
            elif "a" <= ch <= "z":
                kinds.add("en")
        return kinds

    src = _alpha_kind(word)
    dst = _alpha_kind(replacement)
    if not src or not dst:
        return False  # пунктуация/цифры — алфавит не меняется
    return src != dst


@dataclasses.dataclass(frozen=True)
class SpellIssue:
    """Одно замечание сервиса: слово и подсказки к нему."""

    offset: int  # смещение в проверяемом тексте
    length: int
    word: str
    suggestions: tuple[str, ...]

    @property
    def first_suggestion(self) -> str | None:
        return self.suggestions[0] if self.suggestions else None

    def to_edit(self) -> EditSpan | None:
        """Правка для окна подтверждения; None — подсказок не осталось."""
        if not self.suggestions:
            return None
        return EditSpan(
            start=self.offset,
            end=self.offset + self.length,
            original=self.word,
            replacement=self.suggestions[0],
        )


@dataclasses.dataclass(frozen=True)
class SpellResult:
    """Результат проверки текста."""

    text: str
    issues: tuple[SpellIssue, ...]

    def edits(self) -> list[EditSpan]:
        """Все правки с подсказками (для окна подтверждения)."""
        return [e for issue in self.issues if (e := issue.to_edit()) is not None]

    def corrected_text(self) -> str:
        """Текст с применённой первой подсказкой каждого замечания."""
        result = self.text
        for edit in sorted(self.edits(), key=lambda e: e.start, reverse=True):
            result = result[: edit.start] + edit.replacement + result[edit.end :]
        return result


class SpellChecker(Protocol):
    """Интерфейс сервиса проверки (для runtime и тестов)."""

    def check(self, text: str, lang: Language) -> SpellResult:
        ...


class RateLimiter:
    """Скользящее окно: не более `limit` событий за `window` секунд.

    Часы и сон подменяются в тестах.
    """

    def __init__(
        self,
        limit: int = LT_RATE_LIMIT,
        window: float = LT_RATE_WINDOW,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._events: deque[float] = deque()

    def _drop_expired(self, now: float) -> None:
        while self._events and now - self._events[0] >= self.window:
            self._events.popleft()

    def wait_seconds(self) -> float:
        """Сколько ждать до свободного слота (0 — слот свободен)."""
        now = self._clock()
        self._drop_expired(now)
        if len(self._events) < self.limit:
            return 0.0
        return self.window - (now - self._events[0])

    def acquire(
        self,
        *,
        timeout: float = 30.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> bool:
        """Занять слот; при занятых — подождать (счётчик ожидания).

        Возвращает False, если за `timeout` секунд слот не освободился.
        """
        deadline = self._clock() + timeout
        while True:
            wait = self.wait_seconds()
            if wait <= 0:
                self._events.append(self._clock())
                return True
            if self._clock() + wait > deadline:
                return False
            sleep(min(wait, deadline - self._clock()))


def _filter_cross_alphabet(issues: list[SpellIssue]) -> list[SpellIssue]:
    """Убрать межалфавитные подсказки; замечания без подсказок выпадают."""
    filtered: list[SpellIssue] = []
    for issue in issues:
        suggestions = tuple(
            s for s in issue.suggestions if not is_cross_alphabet(issue.word, s)
        )
        if suggestions:
            filtered.append(
                dataclasses.replace(issue, suggestions=suggestions)
            )
    return filtered


class LanguageToolClient:
    """LanguageTool (https://languagetool.org, свой сервер — base_url).

    Публичный API: 20 запросов в минуту; счётчик-ограничитель встроен.
    Стилистические правила (категория STYLE) отключаются по умолчанию.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_LT_URL,
        *,
        timeout: float = 10.0,
        disable_style: bool = True,
        limiter: RateLimiter | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + "/v2/check"
        self._disable_style = disable_style
        self._limiter = limiter if limiter is not None else RateLimiter()
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def check(self, text: str, lang: Language) -> SpellResult:
        """Проверить текст (до LT_MAX_BYTES). Блокируется до свободного слота."""
        if not text.strip():
            return SpellResult(text=text, issues=())
        encoded = text.encode("utf-8")
        if len(encoded) > LT_MAX_BYTES:
            logger.warning(
                "LanguageTool: текст %d байт обрезан до лимита %d",
                len(encoded),
                LT_MAX_BYTES,
            )
            text = encoded[:LT_MAX_BYTES].decode("utf-8", errors="ignore")
        if not self._limiter.acquire():
            raise RateLimitError(
                "LanguageTool: лимит запросов не освободился за время ожидания"
            )
        data = {"text": text, "language": _LT_LANGS[lang]}
        if self._disable_style:
            data["disabledCategories"] = "STYLE"
        try:
            response = self._client.post(self._url, data=data)
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as exc:
            raise SpellcheckError(f"LanguageTool: сетевая ошибка: {exc}") from exc
        issues = self._parse(payload, text)
        return SpellResult(text=text, issues=tuple(issues))

    @staticmethod
    def _parse(payload: dict[str, Any], text: str) -> list[SpellIssue]:
        issues: list[SpellIssue] = []
        for match in payload.get("matches", []):
            offset = int(match.get("offset", 0))
            length = int(match.get("length", 0))
            if length <= 0 or offset + length > len(text):
                continue
            suggestions = tuple(
                str(r["value"])
                for r in match.get("replacements", [])
                if isinstance(r, dict) and "value" in r
            )
            issues.append(
                SpellIssue(
                    offset=offset,
                    length=length,
                    word=text[offset : offset + length],
                    suggestions=suggestions,
                )
            )
        return _filter_cross_alphabet(issues)


class YandexSpellerClient:
    """Яндекс Спеллер: до 10 000 символов на запрос, длинные тексты режутся."""

    def __init__(
        self,
        base_url: str = DEFAULT_YANDEX_URL,
        *,
        timeout: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = base_url
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def check(self, text: str, lang: Language) -> SpellResult:
        if not text.strip():
            return SpellResult(text=text, issues=())
        issues: list[SpellIssue] = []
        for chunk, base_offset in _split_chunks(text, YANDEX_MAX_CHARS):
            try:
                response = self._client.get(
                    self._url, params={"text": chunk, "lang": lang, "format": "plain"}
                )
                response.raise_for_status()
                payload = response.json()
            except httpx.HTTPError as exc:
                raise SpellcheckError(f"Яндекс Спеллер: сетевая ошибка: {exc}") from exc
            issues.extend(self._parse_chunk(payload, chunk, base_offset))
        return SpellResult(text=text, issues=tuple(_filter_cross_alphabet(issues)))

    @staticmethod
    def _parse_chunk(payload: list[Any], chunk: str, base_offset: int) -> list[SpellIssue]:
        issues: list[SpellIssue] = []
        for item in payload if isinstance(payload, list) else []:
            pos = int(item.get("pos", 0))
            length = int(item.get("len", 0))
            if length <= 0 or pos + length > len(chunk):
                continue
            issues.append(
                SpellIssue(
                    offset=base_offset + pos,
                    length=length,
                    word=chunk[pos : pos + length],
                    suggestions=tuple(str(s) for s in item.get("s", [])),
                )
            )
        return issues


def _split_chunks(text: str, max_chars: int) -> list[tuple[str, int]]:
    """Разрезать текст на части по границам слов: [(часть, смещение)]."""
    if len(text) <= max_chars:
        return [(text, 0)]
    chunks: list[tuple[str, int]] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            # отступить к границе слова, чтобы замечания не резались
            boundary = max(text.rfind(" ", start, end), start + 1)
            end = boundary
        chunks.append((text[start:end], start))
        start = end
    return chunks


def make_spellchecker(
    service: str,
    *,
    languagetool_url: str = DEFAULT_LT_URL,
    disable_style: bool = True,
    transport: httpx.BaseTransport | None = None,
) -> SpellChecker:
    """Собрать клиент выбранного сервиса (выбор в настройках).

    `service` проверяется во время выполнения: значения из настроек — str.
    """
    if service == "languagetool":
        return LanguageToolClient(
            languagetool_url, disable_style=disable_style, transport=transport
        )
    if service == "yandex":
        return YandexSpellerClient(transport=transport)
    raise ValueError(f"неизвестный сервис проверки: {service!r}")
