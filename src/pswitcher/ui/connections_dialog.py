"""Окно «Проверка подключений»: статус сервисов и LLM-профилей.

Открывается из трея и из настроек. Проверяются: активный сервис
онлайн-проверки орфографии (LanguageTool / Яндекс Спеллер) и все
AI-подключения. Проверки идут в фоновом потоке — окно не блокируется,
результаты приходят сигналом построчно.

Режим «только внутренняя сеть» помечает сторонние сервисы как
заблокированные без отправки запроса.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from pswitcher.core.ai import AICorrector, AIProfile
from pswitcher.core.settings import AIProfileSettings
from pswitcher.core.spellcheck import SpellcheckError
from pswitcher.runtime import Runtime

#: статусы строк
STATUS_CHECKING = "проверяю..."
STATUS_OK = "работает"
STATUS_BLOCKED = "заблокировано (только внутренняя сеть)"
STATUS_NOT_CONFIGURED = "не настроено"

#: подписи провайдеров (совпадают с окном настроек)
PROVIDER_LABELS: dict[str, str] = {
    "ollama": "Ollama",
    "openrouter": "OpenRouter",
    "groq": "Groq",
    "custom": "свой сервер",
}

#: подписи сервисов онлайн-проверки
SERVICE_LABELS: dict[str, str] = {
    "yandex": "Яндекс Спеллер",
    "languagetool": "LanguageTool",
}


@dataclasses.dataclass(frozen=True)
class ConnectionCheck:
    """Одна строка окна: заголовок, подзаголовок и проверка.

    url — адрес, к которому уйдёт текст (для сетевой политики);
    func — сетевая проверка; None — подключение не настроено.
    """

    title: str
    subtitle: str
    url: str
    func: Callable[[], str] | None


class ConnectionsWorker(QObject):
    """Все проверки в одном фоновом потоке; результат — построчно.

    Каждой проверке сопоставлена её строка таблицы (может отличаться
    от индекса: заблокированные строки не проверяются).
    """

    row_finished = Signal(int, bool, str)  # строка таблицы, успех, статус
    all_finished = Signal()

    def __init__(self, checks: list[tuple[int, ConnectionCheck]]) -> None:
        super().__init__()
        self._checks = checks

    def run(self) -> None:
        for row, check in self._checks:
            if check.func is None:
                self.row_finished.emit(row, False, STATUS_NOT_CONFIGURED)
                continue
            try:
                detail = check.func()
            except Exception as exc:
                self.row_finished.emit(row, False, f"ошибка: {exc}")
                continue
            self.row_finished.emit(row, True, detail)
        self.all_finished.emit()


class ConnectionsDialog(QDialog):
    """Окно со списком подключений и их статусами."""

    def __init__(self, runtime: Runtime, parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._runtime = runtime
        self._worker: ConnectionsWorker | None = None
        self._checks: list[ConnectionCheck] = []

        self.setWindowTitle("Проверка подключений — P_Switcher")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)

        self._policy_label = QLabel("")
        self._policy_label.setWordWrap(True)
        layout.addWidget(self._policy_label)

        self._tree = QTreeWidget()
        self._tree.setColumnCount(2)
        self._tree.setHeaderLabels(["Подключение", "Статус"])
        self._tree.setRootIsDecorated(False)
        self._tree.setColumnWidth(0, 320)
        layout.addWidget(self._tree)

        buttons = QHBoxLayout()
        self._refresh_btn = QPushButton("Проверить снова")
        self._refresh_btn.clicked.connect(self.start_checks)
        buttons.addStretch(1)
        buttons.addWidget(self._refresh_btn)
        close_btn = QPushButton("Закрыть")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

        self.start_checks()

    # --- сборка списка проверок ---

    def _policy_text(self) -> str:
        if self._runtime.network_policy.local_network_only:
            return (
                "Режим сети: только внутренняя сеть — сторонние сервисы "
                "заблокированы, текст отправляется лишь на localhost и "
                "приватные адреса."
            )
        return (
            "Режим сети: все сервисы разрешены. Текст уходит наружу "
            "только по горячей клавише."
        )

    def _build_checks(self) -> list[ConnectionCheck]:
        checks: list[ConnectionCheck] = []
        settings = self._runtime.settings

        # активный сервис онлайн-проверки орфографии
        if settings.spellcheck.service == "languagetool":
            subtitle = f"LanguageTool: {settings.spellcheck.languagetool_url}"
        else:
            subtitle = "Яндекс Спеллер (внешний сервис)"
        checks.append(
            ConnectionCheck(
                title="Онлайн-проверка орфографии",
                subtitle=subtitle,
                url=self._runtime.spellcheck_url(),
                func=self._make_spellcheck_func(),
            )
        )

        # AI-подключения (все профили; активный помечен)
        active = settings.ai.active_profile
        for profile in settings.ai.profiles:
            checks.append(self._make_ai_check(profile, profile.name == active))
        return checks

    def _make_spellcheck_func(self) -> Callable[[], str]:
        checker = self._runtime.spellchecker
        service_label = SERVICE_LABELS.get(
            self._runtime.settings.spellcheck.service, "сервис"
        )

        def run() -> str:
            if checker is None:
                raise RuntimeError("сервис не выбран")
            try:
                checker.check("тест", "ru")
            except SpellcheckError as exc:
                raise RuntimeError(str(exc)) from exc
            return f"{service_label} ответил"

        return run

    def _make_ai_check(
        self, profile: AIProfileSettings, is_active: bool
    ) -> ConnectionCheck:
        title = "LLM: " + profile.name + (" (активный)" if is_active else "")
        provider = PROVIDER_LABELS.get(profile.provider, profile.provider)
        ai_profile = AIProfile.from_settings(
            profile.name,
            provider=profile.provider,
            base_url=profile.base_url or None,
            model=profile.model or None,
        )
        subtitle = f"{provider}, модель {profile.model or ai_profile.model or '—'}"

        def run() -> str:
            corrector = AICorrector(
                ai_profile, key_protector=self._runtime.key_protector
            )
            result = corrector.test_connection()
            if not result.ok:
                raise RuntimeError(result.detail or "нет ответа")
            return f"модель {result.model} ответила"

        return ConnectionCheck(
            title=title, subtitle=subtitle, url=ai_profile.base_url, func=run
        )

    # --- запуск ---

    def start_checks(self) -> None:
        """Заполнить таблицу и запустить проверки в фоновом потоке."""
        self._policy_label.setText(self._policy_text())
        self._checks = self._build_checks()
        self._tree.clear()
        policy = self._runtime.network_policy
        immediate: list[int] = []
        for row, check in enumerate(self._checks):
            item = QTreeWidgetItem([check.title, STATUS_CHECKING])
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignLeft)
            item.setToolTip(0, f"{check.title}\n{check.subtitle}")
            item.setToolTip(1, check.subtitle)
            self._tree.addTopLevelItem(item)
            reason = policy.blocked_reason(check.url)
            if reason is not None or check.func is None:
                immediate.append(row)
        self._tree.resizeColumnToContents(0)
        # заблокированные/не настроенные строки известны сразу — без потока
        for row in immediate:
            check = self._checks[row]
            if policy.blocked_reason(check.url) is not None:
                self._set_row(row, False, STATUS_BLOCKED)
            else:
                self._set_row(row, False, STATUS_NOT_CONFIGURED)
        runnable_rows = [
            (row, check)
            for row, check in enumerate(self._checks)
            if row not in immediate
        ]
        if not runnable_rows:
            return
        worker = ConnectionsWorker(runnable_rows)
        self._worker = worker
        worker.row_finished.connect(
            lambda row, ok, status: self._set_row(row, ok, status)
        )
        worker.all_finished.connect(self._on_all_finished)
        self._refresh_btn.setEnabled(False)
        from pswitcher.ui.workers import start_daemon

        start_daemon(worker.run)

    def _set_row(self, row: int, ok: bool, status: str) -> None:
        item = self._tree.topLevelItem(row)
        if item is not None:
            item.setText(1, ("+ " if ok else "- ") + status)

    def _on_all_finished(self) -> None:
        self._refresh_btn.setEnabled(True)
        self._worker = None
