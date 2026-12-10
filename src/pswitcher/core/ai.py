"""AI-коррекция текста через OpenAI-совместимые API.

Подключения (профили): Ollama (локально), OpenRouter, Groq, свой сервер —
все говорят на /chat/completions. Основная и запасные модели запускаются
параллельно; побеждает первый нормальный ответ.

Системный промпт жёсткий: только орфография, пунктуация и явная
грамматика — без перефразирования и изменения стиля.

Ключи API хранятся только зашифрованными (DPAPI, base64-blob в
настройках); расшифровываются в памяти при запросе. Прокси HTTP/SOCKS5
и таймауты — на профиль. Проверка подключения — из настроек.

Режим log_prompts: отправленные промпты и ответы моделей пишутся
в лог/консоль (logger.info) — «отправленные данные и полученный ответ»;
включается галочкой в настройках (AISettings.log_prompts), закрывает
задачу «проверь промпт, который получает LLM».

Ctrl+Shift+F: проверка выделенного текста; результат — дифф правок
для окна подтверждения, с предупреждением при слишком многих правках.
"""

from __future__ import annotations

import base64
import binascii
import concurrent.futures
import dataclasses
import logging
import re
from typing import Any, Literal, Protocol

import httpx

from pswitcher.core.textops import EditSpan, compute_edits

logger = logging.getLogger(__name__)

#: жёсткий системный промпт: только орфография/пунктуация/явная грамматика
SYSTEM_PROMPT = (
    "Ты корректор текста. Исправляй ТОЛЬКО орфографические ошибки, "
    "пунктуацию и явные грамматические ошибки. "
    "Не перефразируй, не меняй стиль, формулировки и порядок слов, "
    "не добавляй и не удаляй слова и пояснения. "
    "Если ошибок нет — верни текст без изменений. "
    "В ответе должен быть только исправленный текст, без комментариев."
)

#: промпт AI-автозамены слова: неверная раскладка и/или опечатки
AI_FIX_SYSTEM_PROMPT = (
    "Ты исправляешь одно слово или короткую фразу, набранную с ошибкой: "
    "неверная раскладка клавиатуры и/или опечатки. Определи по тексту, "
    "что имелось в виду, и верни исправленный вариант. Если текст набран "
    "не тем алфавитом (выглядит как бессмыслица), переложи его в другую "
    "раскладку. Исправь опечатки в получившемся слове. "
    "В ответе должно быть только исправленное слово, без пояснений, "
    "кавычек и переводов."
)

#: типовые «обёртки», которыми модели обрамляют ответ: заборы markdown,
#: кавычки и подписи вида «Перевод:» — ответ должен быть чистым текстом
_ANSWER_FENCE_RE = re.compile(
    r"^```[a-zA-Z0-9_-]*[ \t]*\r?\n(.*?)\r?\n?```[ \t]*$",
    re.DOTALL,
)
_ANSWER_LABEL_RE = re.compile(
    r"^(?:перевод(?:\s+текста)?|translation)\s*[:(—–-]*\s*",
    re.IGNORECASE,
)
#: пары кавычек для снятия одного уровня обрамления
_ANSWER_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ("\u00ab", "\u00bb"),  # « »
    ("\u201c", "\u201d"),  # “ ”
    ("\u2018", "\u2019"),  # ‘ ’
    ('"', '"'),
    ("'", "'"),
)


def clean_model_text(answer: str) -> str:
    """Очистить ответ модели: markdown-заборы, кавычки, подписи «Перевод:».

    Модели любят отвечать ```...```, обрамлять перевод кавычками или
    добавлять подпись «Перевод: ...» / «Translation: ...» — такой ответ
    при вставке выглядит как «LLM не сработала». Функция снимает
    типовые обёртки; текст без обёрток возвращается как есть.
    """
    text = answer.strip()
    if not text:
        return ""
    # markdown-забор целиком
    fence = _ANSWER_FENCE_RE.match(text)
    if fence:
        text = fence.group(1).strip()
    # подпись «Перевод:» перед однострочным ответом
    if "\n" not in text:
        text = _ANSWER_LABEL_RE.sub("", text, count=1).strip()
    # один уровень окружающих кавычек; внутри не должно быть кавычек —
    # иначе это цитата с речью («сказал "привет" и ушёл»), не трогаем
    quote_chars = {q for pair in _ANSWER_QUOTE_PAIRS for q in pair}
    if len(text) >= 2:
        for left, right in _ANSWER_QUOTE_PAIRS:
            if text.startswith(left) and text.endswith(right):
                inner = text[1:-1].strip()
                if not any(q in inner for q in quote_chars):
                    text = inner
                break
    return text

#: пресеты подключений (base_url и модель по умолчанию)
PROFILE_PRESETS: dict[str, dict[str, str]] = {
    "ollama": {
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.1",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "meta-llama/llama-3.1-8b-instruct:free",
    },
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "llama-3.1-8b-instant",
    },
    "custom": {
        "base_url": "http://localhost:8000/v1",
        "model": "",
    },
}

Provider = Literal["ollama", "openrouter", "groq", "custom"]


class KeyProtector(Protocol):
    """Шифрование ключей (win-реализация: DPAPI; в тестах — подмена)."""

    def protect(self, data: bytes) -> bytes: ...

    def unprotect(self, data: bytes) -> bytes: ...


def encrypt_api_key(api_key: str, protector: KeyProtector) -> str:
    """Зашифровать ключ и закодировать в base64 для хранения в настройках."""
    return base64.b64encode(protector.protect(api_key.encode("utf-8"))).decode("ascii")


def decrypt_api_key(encrypted_b64: str, protector: KeyProtector) -> str:
    """Расшифровать ключ из настроек (base64 DPAPI-blob)."""
    return protector.unprotect(base64.b64decode(encrypted_b64)).decode("utf-8")


@dataclasses.dataclass(frozen=True)
class AIProfile:
    """Подключение к OpenAI-совместимому серверу."""

    name: str
    base_url: str
    model: str
    #: ключ API: base64(DPAPI-blob) — открытый текст не хранится
    api_key_encrypted: str | None = None
    #: запасные модели: параллельный запрос, первый нормальный ответ
    fallback_models: tuple[str, ...] = ()
    timeout_s: float = 30.0
    #: прокси HTTP/SOCKS5 (http://..., socks5://...)
    proxy: str | None = None

    @classmethod
    def from_settings(
        cls,
        name: str,
        *,
        provider: str,
        base_url: str | None = None,
        model: str | None = None,
        **kwargs: Any,
    ) -> AIProfile:
        """Профиль из настроек с пресетом провайдера по умолчанию."""
        preset = PROFILE_PRESETS.get(provider, PROFILE_PRESETS["custom"])
        return cls(
            name=name,
            base_url=base_url or preset["base_url"],
            model=model or preset["model"],
            **kwargs,
        )


@dataclasses.dataclass(frozen=True)
class AIConnectionTest:
    """Результат проверки подключения из настроек."""

    ok: bool
    model: str
    detail: str = ""


@dataclasses.dataclass(frozen=True)
class AICorrection:
    """Результат AI-коррекции: исходный, исправленный текст и дифф правок."""

    text: str
    corrected: str
    model: str
    #: предупреждение: слишком много правок (см. AICorrector.max_edits_warning)
    too_many_edits: bool = False

    def edits(self) -> list[EditSpan]:
        return compute_edits(self.text, self.corrected)


class AICorrector:
    """Коррекция текста через OpenAI-совместимый API выбранного профиля."""

    def __init__(
        self,
        profile: AIProfile,
        *,
        key_protector: KeyProtector | None = None,
        max_edits_warning: int = 10,
        transport: httpx.BaseTransport | None = None,
        log_prompts: bool = False,
    ) -> None:
        self.profile = profile
        self._key_protector = key_protector
        self.max_edits_warning = max_edits_warning
        self._transport = transport
        #: писать отправленные промпты и ответы моделей в лог/консоль
        self.log_prompts = log_prompts

    def _client(self, proxy: str | None) -> httpx.Client:
        return httpx.Client(
            timeout=self.profile.timeout_s,
            proxy=proxy or self.profile.proxy or None,
            transport=self._transport,
        )

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.profile.api_key_encrypted and self._key_protector is not None:
            try:
                api_key = decrypt_api_key(self.profile.api_key_encrypted, self._key_protector)
                headers["Authorization"] = f"Bearer {api_key}"
            except (RuntimeError, ValueError, binascii.Error) as exc:
                logger.warning("не удалось расшифровать ключ API: %s", exc)
        return headers

    def _request_one(self, model: str, system_prompt: str, user_prompt: str) -> str:
        """Один запрос к модели; возвращает текст ответа.

        При log_prompts отправленные данные и ответ выводятся в лог
        (консоль): system-промпт, user-промпт и текст ответа модели.
        Поднимает AICorrectionError при сетевой ошибке или пустом ответе.
        """
        if self.log_prompts:
            logger.info(
                "LLM → %s %s: system=%r user=%r",
                self.profile.name,
                model,
                system_prompt,
                user_prompt,
            )
        payload = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        url = self.profile.base_url.rstrip("/") + "/chat/completions"
        with self._client(None) as client:
            response = client.post(url, json=payload, headers=self._headers())
            response.raise_for_status()
            data = response.json()
        try:
            content = str(data["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as exc:
            if self.log_prompts:
                logger.info(
                    "LLM ← %s %s: неожиданный формат ответа %r",
                    self.profile.name,
                    model,
                    data,
                )
            raise AICorrectionError(f"{model}: неожиданный формат ответа") from exc
        if self.log_prompts:
            logger.info("LLM ← %s %s: %r", self.profile.name, model, content)
        if not content:
            raise AICorrectionError(f"{model}: пустой ответ")
        return content

    def ask(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        """Спросить модели профиля с произвольным промптом.

        Основная и запасные модели запускаются параллельно; побеждает
        первый нормальный ответ. Возвращает (ответ, имя модели).
        Общий вход для коррекции, перевода и отбора слов для словаря.
        """
        models = [self.profile.model, *self.profile.fallback_models]
        models = [m for m in models if m]
        if not models:
            raise AICorrectionError("в профиле не указана ни одна модель")

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(models))
        try:
            futures = {
                pool.submit(self._request_one, model, system_prompt, user_prompt): model
                for model in models
            }
            errors: list[str] = []
            answer: str | None = None
            winner: str | None = None
            for future in concurrent.futures.as_completed(futures):
                model = futures[future]
                try:
                    result = future.result()
                except AICorrectionError as exc:
                    logger.debug("модель %s не ответила: %s", model, exc)
                    errors.append(str(exc))
                    continue
                except httpx.HTTPError as exc:
                    errors.append(f"{model}: {exc}")
                    continue
                # первый нормальный ответ — побеждает
                answer, winner = result, model
                break
            if answer is None:
                raise AICorrectionError(
                    "ни одна модель не ответила: " + "; ".join(errors)
                )
        finally:
            # не ждём остальные модели
            pool.shutdown(wait=False, cancel_futures=True)
        return answer, winner or self.profile.model

    def check(self, text: str, lang: str = "auto") -> AICorrection:
        """Исправить текст: основная и запасные модели параллельно.

        Побеждает первый нормальный ответ (не ошибка, не пустой).
        """
        if not text.strip():
            return AICorrection(text=text, corrected=text, model=self.profile.model)
        corrected, model = self.ask(
            SYSTEM_PROMPT, f"Проверь текст (язык: {lang}):\n{text}"
        )
        edits = compute_edits(text, corrected)
        return AICorrection(
            text=text,
            corrected=corrected,
            model=model,
            too_many_edits=len(edits) >= self.max_edits_warning,
        )

    def test_connection(self) -> AIConnectionTest:
        """Проверка подключения из настроек: короткий запрос «пиши ok»."""
        try:
            reply = self._request_one(
                self.profile.model, SYSTEM_PROMPT, "Проверка подключения: напиши ok."
            )
        except AICorrectionError as exc:
            return AIConnectionTest(ok=False, model=self.profile.model, detail=str(exc))
        except httpx.HTTPError as exc:
            return AIConnectionTest(ok=False, model=self.profile.model, detail=str(exc))
        return AIConnectionTest(
            ok=True, model=self.profile.model, detail=reply[:100]
        )


class AICorrectionError(RuntimeError):
    """Ошибка AI-коррекции (нет моделей, все модели не ответили)."""
