"""Веб-консоль P_Switcher (FastAPI + uvicorn) по образцу консоли RocketBot.

Управление из браузера: состояние приложения, автозамена, раскладка,
AI-профиль, слова-исключения, настройки config.json (секреты
маскируются), журнал (кольцевой буфер, без текста пользователя) и
живые события по WebSocket.

Сервер поднимается в потоке-демоне внутри процесса приложения
(WebConsole.start) и живёт и в GUI-режиме, и в консольном. Библиотеки
необязательны: без fastapi/uvicorn консоль отключается с понятной
записью в лог, приложение работает как раньше.

Безопасность: по умолчанию привязка 127.0.0.1 (доступ только с этого
ПК) и без токена; для доступа из сети задайте host 0.0.0.0 и токен —
заголовок X-PSW-Token (для WebSocket — параметр ?token=). Ключи API
AI-профилей отдаются маской «****» и не перезаписываются маской при
сохранении: возвращается настоящий DPAPI-блоб из текущих настроек.

API:
  GET  /api/status          — состояние приложения
  POST /api/autoreplace     — вкл/выкл автозамену {"enabled": bool}
  POST /api/layout          — сменить раскладку EN<->RU активного окна
  POST /api/word/exclude    — слово в исключения {"word": str}
  POST /api/ai/profile      — активный AI-профиль {"name": str}
  GET  /api/settings        — настройки (маскированные)
  PUT  /api/settings        — применить настройки (как config.json)
  GET  /api/logs?limit=N    — последние записи журнала (<= 500)
  WS   /ws                  — статус раз в 2 с + новые записи журнала
  GET  /                    — интерфейс консоли (pswitcher/webstatic/)
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated, Any

from fastapi import (
    Body,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.staticfiles import StaticFiles

from pswitcher import __version__
from pswitcher.core.settings import Settings
from pswitcher.runtime import Runtime

logger = logging.getLogger(__name__)

APP_TITLE = "P_Switcher Console"
#: ёмкость кольцевого буфера журнала
LOG_BUFFER_SIZE = 500
#: период статуса в WebSocket (секунды)
WS_STATUS_INTERVAL = 2.0
#: маска секрета в отдаче настроек
MASK = "****"

#: необязательный JSON-объект в теле запроса (синглтон для B008)
JsonBody = Annotated[dict[str, Any] | None, Body()]

#: статика интерфейса (рядом с модулем; отсутствует — без статики)
WEBSTATIC_DIR = Path(__file__).resolve().parent / "webstatic"


class RingLogHandler(logging.Handler):
    """Кольцевой буфер журнала для /api/logs и WebSocket.

    Пишутся записи уровня INFO+ логгера «pswitcher»: правило
    конфиденциальности (#19) — текст пользователя в лог не попадает,
    в буфере только служебные события. Сторонние библиотеки (httpx,
    uvicorn) в буфер не пишут: их уровни/логгеры мимо этого хендлера.
    """

    def __init__(self, capacity: int = LOG_BUFFER_SIZE) -> None:
        super().__init__(level=logging.INFO)
        self._records: deque[dict[str, str]] = deque(maxlen=capacity)
        #: колбэк для живой отсылки записи (поток-безопасный мост)
        self.on_record: Callable[[dict[str, str]], None] | None = None

    def emit(self, record: logging.LogRecord) -> None:
        entry = {
            "time": time.strftime("%H:%M:%S", time.localtime(record.created)),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        self._records.append(entry)
        if self.on_record is not None:
            # живой мост не роняет emit (сбой веб-консоли — не сбой журнала)
            with suppress(Exception):
                self.on_record(entry)

    def tail(self, limit: int) -> list[dict[str, str]]:
        """Последние `limit` записей в хронологическом порядке."""
        if limit <= 0 or limit >= len(self._records):
            return list(self._records)
        return list(self._records)[-limit:]


class Broadcaster:
    """Мост «потоки приложения -> событийный цикл uvicorn» для WS.

    Очередь на каждое подключение; продюсеры (записи журнала из
    произвольных потоков, периодический статус) кладут сообщения,
    отправка — один таск-писатель на соединение (одновременных
    send в один WebSocket нет).
    """

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queues: list[asyncio.Queue[dict[str, Any]]] = []
        self._lock = threading.Lock()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Запомнить цикл сервера (вызывается из lifespan)."""
        self._loop = loop

    def register(self) -> asyncio.Queue[dict[str, Any]]:
        """Очередь нового подключения (поток события)."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        with self._lock:
            self._queues.append(queue)
        return queue

    def unregister(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            if queue in self._queues:
                self._queues.remove(queue)

    def put(self, payload: dict[str, Any]) -> None:
        """Положить сообщение всем подключениям (внутри цикла)."""
        with self._lock:
            queues = list(self._queues)
        for queue in queues:
            # медленный клиент пропускает тик, а не копит хвост
            with suppress(asyncio.QueueFull):
                queue.put_nowait(payload)

    def put_threadsafe(self, payload: dict[str, Any]) -> None:
        """Положить сообщение из любого потока приложения."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        loop.call_soon_threadsafe(self.put, payload)


def _status_payload(runtime: Runtime) -> dict[str, Any]:
    """Снимок состояния приложения (без текста пользователя)."""
    settings = runtime.settings
    return {
        "version": __version__,
        "autoreplace": settings.autoreplace_enabled,
        "ai_autoreplace": settings.ai.autoreplace_llm,
        "layout": runtime.current_layout(),
        "hook_running": runtime.is_running,
        "ai_profile": settings.ai.active_profile,
        "ai_profiles": [p.name for p in settings.ai.profiles],
        "ai_configured": runtime.ai_corrector is not None,
        "translate_enabled": settings.translate.enabled,
        "right_click": settings.translate.right_click,
        "network_local_only": settings.network.local_network_only,
        "settings_path": str(runtime.settings_path) if runtime.settings_path else "",
        "web": {
            "enabled": settings.web_console.enabled,
            "host": settings.web_console.host,
            "port": settings.web_console.port,
            "token_set": bool(settings.web_console.token.strip()),
        },
    }


def _masked_settings(settings: Settings) -> dict[str, Any]:
    """Настройки как config.json, но ключи API под маской."""
    data = settings.to_dict()
    ai = data.get("ai")
    if isinstance(ai, dict):
        profiles = ai.get("profiles")
        if isinstance(profiles, list):
            for profile in profiles:
                if isinstance(profile, dict) and profile.get("api_key_encrypted"):
                    profile["api_key_encrypted"] = MASK
    return data


def _unmask_incoming(incoming: dict[str, Any], current: Settings) -> dict[str, Any]:
    """Маска «****» не ключ: вернуть настоящий DPAPI-блоб из текущих."""
    current_keys = {p.name: p.api_key_encrypted for p in current.ai.profiles}
    ai = incoming.get("ai")
    if isinstance(ai, dict):
        profiles = ai.get("profiles")
        if isinstance(profiles, list):
            for profile in profiles:
                if (
                    isinstance(profile, dict)
                    and profile.get("api_key_encrypted") == MASK
                ):
                    name = profile.get("name")
                    profile["api_key_encrypted"] = (
                        current_keys.get(name) if isinstance(name, str) else None
                    )
    return incoming


def create_app(runtime: Runtime) -> FastAPI:
    """Собрать FastAPI-приложение консоли поверх работающего Runtime."""
    log_handler = RingLogHandler()
    broadcaster = Broadcaster()
    log_handler.on_record = lambda entry: broadcaster.put_threadsafe(
        {"type": "log", "record": entry}
    )
    logging.getLogger("pswitcher").addHandler(log_handler)

    def _require_token(
        request: Request,
        x_psw_token: str | None = Header(default=None, alias="X-PSW-Token"),
    ) -> None:
        """Проверить токен (пустой токен в настройках — проверка off)."""
        expected = (runtime.settings.web_console.token or "").strip()
        if not expected:
            return
        supplied = (x_psw_token or "").strip()
        if not supplied:
            supplied = (request.query_params.get("token") or "").strip()
        # compare_digest требует байты без не-ASCII (токен может быть любым)
        if not supplied or not secrets.compare_digest(
            supplied.encode("utf-8"), expected.encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="неверный токен")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        broadcaster.attach_loop(asyncio.get_running_loop())

        async def pinger() -> None:
            """Периодический статус всем подключениям (из цикла)."""
            try:
                while True:
                    broadcaster.put(
                        {"type": "status", "data": _status_payload(runtime)}
                    )
                    await asyncio.sleep(WS_STATUS_INTERVAL)
            except asyncio.CancelledError:
                pass

        task = asyncio.create_task(pinger())
        try:
            yield
        finally:
            task.cancel()

    app = FastAPI(title=APP_TITLE, version=__version__, lifespan=lifespan)
    app.state.log_handler = log_handler
    app.state.broadcaster = broadcaster

    @app.get("/api/status")
    def get_status(_: None = Depends(_require_token)) -> dict[str, Any]:
        return _status_payload(runtime)

    @app.post("/api/autoreplace")
    def post_autoreplace(
        payload: JsonBody = None,
        _token: None = Depends(_require_token),
    ) -> dict[str, Any]:
        """Вкл/выкл автозамену (как хоткей Ctrl+Alt+Insert: до перезапуска)."""
        enabled = (payload or {}).get("enabled")
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=422, detail='ожидался {"enabled": bool}')
        if runtime.settings.autoreplace_enabled != enabled:
            runtime.toggle_autoreplace()
        return {
            "ok": True,
            "autoreplace": runtime.settings.autoreplace_enabled,
        }

    @app.post("/api/layout")
    def post_layout(_token: None = Depends(_require_token)) -> dict[str, Any]:
        """Сменить раскладку EN<->RU активного окна (как правый Ctrl)."""
        runtime.switch_layout()
        return {"ok": True, "layout": runtime.current_layout()}

    @app.post("/api/word/exclude")
    def post_word_exclude(
        payload: JsonBody = None,
        _token: None = Depends(_require_token),
    ) -> dict[str, Any]:
        """Добавить слово в исключения (как из меню трея)."""
        word = (payload or {}).get("word")
        if not isinstance(word, str) or not word.strip():
            raise HTTPException(status_code=422, detail='ожидался {"word": str}')
        runtime.add_word_to_exclusions(word)
        return {
            "ok": True,
            "excluded_words": list(runtime.settings.excluded_words),
        }

    @app.post("/api/ai/profile")
    def post_ai_profile(
        payload: JsonBody = None,
        _token: None = Depends(_require_token),
    ) -> dict[str, Any]:
        """Активировать AI-профиль (как из меню трея)."""
        name = (payload or {}).get("name")
        if not isinstance(name, str) or not name.strip():
            raise HTTPException(status_code=422, detail='ожидался {"name": str}')
        profiles = [p.name for p in runtime.settings.ai.profiles]
        if name not in profiles:
            raise HTTPException(
                status_code=404,
                detail="профиль не найден; доступно: " + ", ".join(profiles),
            )
        runtime.set_active_ai_profile(name)
        return {"ok": True, "active_profile": runtime.settings.ai.active_profile}

    @app.get("/api/settings")
    def get_settings(_token: None = Depends(_require_token)) -> dict[str, Any]:
        """Настройки как config.json; ключи API под маской «****»."""
        return _masked_settings(runtime.settings)

    @app.put("/api/settings")
    def put_settings(
        payload: JsonBody = None,
        _token: None = Depends(_require_token),
    ) -> dict[str, Any]:
        """Применить настройки без перезапуска (и сохранить в config.json).

        Маска «****» в ключах профиля заменяется настоящим значением из
        текущих настроек — отправить маску назад безопасно.
        """
        if not isinstance(payload, dict):
            raise HTTPException(
                status_code=422, detail="ожидался объект настроек (JSON)"
            )
        incoming = _unmask_incoming(payload, runtime.settings)
        new_settings = Settings.from_dict(incoming)
        runtime.apply_settings(new_settings)
        return {"ok": True, "settings": _masked_settings(runtime.settings)}

    @app.get("/api/logs")
    def get_logs(
        limit: int = Query(default=200, ge=1, le=LOG_BUFFER_SIZE),
        _token: None = Depends(_require_token),
    ) -> dict[str, Any]:
        """Последние записи журнала (хронологический порядок)."""
        return {"logs": log_handler.tail(limit)}

    @app.websocket("/ws")
    async def ws_endpoint(
        websocket: WebSocket, token: str | None = Query(default=None)
    ) -> None:
        """Живые события: {"type": "status"|"log", ...}.

        Браузер не ставит заголовки у WebSocket — токен передаётся
        параметром ?token=. Соединение держится до закрытия клиентом.
        """
        expected = (runtime.settings.web_console.token or "").strip()
        if expected and (
            not token
            or not secrets.compare_digest(token.strip().encode("utf-8"), expected.encode("utf-8"))
        ):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        queue = broadcaster.register()

        async def sender() -> None:
            try:
                await websocket.send_json(
                    {"type": "status", "data": _status_payload(runtime)}
                )
                while True:
                    await websocket.send_json(await queue.get())
            except Exception:
                broadcaster.unregister(queue)

        send_task = asyncio.create_task(sender())
        try:
            while True:
                # держим соединение; отключение клиента ловим здесь
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            broadcaster.unregister(queue)
            send_task.cancel()

    if WEBSTATIC_DIR.is_dir():
        app.mount(
            "/", StaticFiles(directory=str(WEBSTATIC_DIR), html=True), name="webstatic"
        )
    return app


class WebConsole:
    """Жизненный цикл веб-консоли: uvicorn в потоке-демоне.

    start() — поднять сервер по настройкам web_console; sync(settings)
    — применить изменения enabled/host/port без перезапуска приложения
    (перезапуская сервер только при реальной смене привязки); stop()
    — остановка (идемпотентна). Порт занят — запись в лог, приложение
    продолжает работать.
    """

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime
        self._server: Any = None  # uvicorn.Server (импорт в start())
        self._thread: threading.Thread | None = None
        self._app: Any = None  # FastAPI (для снятия log-хендлера)
        self._bound: tuple[str, int] | None = None

    @property
    def is_running(self) -> bool:
        """Сервер жив (поток крутится, старт прошёл)."""
        return (
            self._server is not None
            and getattr(self._server, "started", False)
            and self._thread is not None
            and self._thread.is_alive()
        )

    def sync(self, settings: Settings) -> None:
        """Привести сервер в соответствие с настройками (дёшево)."""
        wc = settings.web_console
        if not wc.enabled:
            self.stop()
            return
        if self.is_running and self._bound == (wc.host, wc.port):
            return
        self.stop()
        self.start()

    def start(self) -> None:
        """Поднять uvicorn в потоке-демоне (идемпотентно)."""
        if self.is_running:
            return
        try:
            import uvicorn
        except ImportError as exc:
            logger.warning(
                "веб-консоль выключена: нет зависимости (%s); "
                "pip install fastapi uvicorn",
                exc,
            )
            return
        wc = self._runtime.settings.web_console
        app = create_app(self._runtime)
        config = uvicorn.Config(
            app,
            host=wc.host,
            port=wc.port,
            log_level="warning",
            access_log=False,
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, name="web-console", daemon=True)
        thread.start()
        # сервер ставит started=True после успешной привязки; занятый
        # порт убивает поток — ждём недолго и фиксируем результат
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if getattr(server, "started", False):
                break
            if not thread.is_alive():
                logger.warning(
                    "веб-консоль не запустилась на %s:%d (порт занят?)",
                    wc.host,
                    wc.port,
                )
                return
            time.sleep(0.05)
        if not getattr(server, "started", False):
            logger.warning("веб-консоль не стартовала за 3 с на %s:%d", wc.host, wc.port)
            server.should_exit = True
            thread.join(timeout=3.0)
            return
        self._server = server
        self._thread = thread
        self._app = app
        self._bound = (wc.host, wc.port)
        logger.info(
            "веб-консоль: http://%s:%d (токен %s)",
            wc.host,
            wc.port,
            "задан" if wc.token.strip() else "не задан",
        )

    def stop(self) -> None:
        """Остановить сервер и снять log-хендлер (идемпотентно)."""
        server, thread, app = self._server, self._thread, self._app
        self._server = self._app = None
        self._thread = None
        self._bound = None
        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        if app is not None:
            handler = getattr(app.state, "log_handler", None)
            if handler is not None:
                logging.getLogger("pswitcher").removeHandler(handler)

    @property
    def bound(self) -> tuple[str, int] | None:
        """Текущая привязка (host, port) или None."""
        return self._bound


def _store_log_handler_on_app(app: FastAPI, handler: RingLogHandler) -> None:
    """Положить хендлер в app.state (для снятия в WebConsole.stop)."""
    app.state.log_handler = handler
