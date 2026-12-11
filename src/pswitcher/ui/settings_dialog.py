"""Окно настроек: хоткеи, автозамена, онлайн-проверка, AI, исключения, словари.

Окно читает копию runtime.settings и при «Сохранить» собирает новый объект
Settings, валидирует его (хоткеи, конфликты) и передаёт в
runtime.apply_settings() — настройки применяются без перезапуска.

Ключи API вводятся в открытом виде, но хранятся только зашифрованными
(DPAPI); существующий ключ в поле не показывается и при сохранении
переносится как есть, если поле не заполнено заново.

Проверка подключения идёт в фоновом потоке (test_connection из core/ai),
результат — через Qt-сигнал.
"""

from __future__ import annotations

import threading
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pswitcher.core.ai import AICorrector, encrypt_api_key
from pswitcher.core.hotkeys import Hotkey, HotkeyError, find_conflicts
from pswitcher.core.settings import (
    AIProfileSettings,
    AISettings,
    HotkeySettings,
    NetworkSettings,
    Settings,
    SpellcheckSettings,
    TranslateSettings,
    WebConsoleSettings,
)
from pswitcher.core.templates import TemplateEntry
from pswitcher.runtime import Runtime
from pswitcher.ui.workers import WordAddWorker, start_daemon

#: подписи действий хоткеев (порядок = порядок в интерфейсе)
ACTION_LABELS: dict[str, str] = {
    "convert_last_word": "Конвертация последнего слова",
    "convert_selection": "Конвертация выделенного текста",
    "switch_layout": "Смена раскладки (EN<->RU)",
    "toggle_autoreplace": "Вкл/выкл автопереключения",
    "check_typos": "Проверка опечаток (офлайн)",
    "check_spelling": "Проверка орфографии онлайн",
    "ai_correct": "AI-коррекция",
    "translate_selection": "Перевод выделенного текста (LLM)",
    "ai_convert_last_word": "AI-исправление последнего слова (LLM)",
    "clipboard_window": "Буфер обмена и шаблоны",
}

#: подписи провайдеров AI
PROVIDER_LABELS: dict[str, str] = {
    "ollama": "Ollama (локально)",
    "openrouter": "OpenRouter",
    "groq": "Groq",
    "custom": "Свой сервер",
}

#: подписи сервисов онлайн-проверки
SERVICE_LABELS: dict[str, str] = {
    "yandex": "Яндекс Спеллер",
    "languagetool": "LanguageTool",
}


class _StringListEditor(QWidget):
    """Список строк: QListWidget + добавление и удаление."""

    def __init__(self, placeholder: str = "", note: str | None = None) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._list = QListWidget()
        layout.addWidget(self._list)
        row = QHBoxLayout()
        self._edit = QLineEdit()
        self._edit.setPlaceholderText(placeholder)
        row.addWidget(self._edit)
        add = QPushButton("Добавить")
        add.clicked.connect(self._add)
        row.addWidget(add)
        remove = QPushButton("Удалить")
        remove.clicked.connect(self._remove)
        row.addWidget(remove)
        layout.addLayout(row)
        if note:
            label = QLabel(note)
            label.setWordWrap(True)
            layout.addWidget(label)

    def _add(self) -> None:
        text = self._edit.text().strip()
        if text and not self._list.findItems(text, Qt.MatchFlag.MatchExactly):
            self._list.addItem(text)
        self._edit.clear()

    def _remove(self) -> None:
        for item in self._list.selectedItems():
            self._list.takeItem(self._list.row(item))

    def set_items(self, items: list[str]) -> None:
        self._list.clear()
        for item in items:
            self._list.addItem(item)

    def items(self) -> list[str]:
        return [self._list.item(i).text() for i in range(self._list.count())]


class ConnectionTester(QObject):
    """Проверка AI-подключения в фоновом потоке (результат сигналом)."""

    finished = Signal(object)

    def __init__(self, corrector: AICorrector) -> None:
        super().__init__()
        self._corrector = corrector

    def run(self) -> None:
        result = self._corrector.test_connection()
        self.finished.emit(result)


class SettingsDialog(QDialog):
    """Диалог настроек; «Сохранить» применяет настройки без перезапуска."""

    def __init__(
        self,
        runtime: Runtime,
        parent: QWidget | None = None,
        *,
        open_connections: Any = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._settings = runtime.settings
        self._open_connections = open_connections
        # рабочая копия AI-профилей (правки до сохранения живут здесь)
        self._profiles: list[AIProfileSettings] = [
            _clone_profile(p) for p in self._settings.ai.profiles
        ]
        self._active_profile = self._settings.ai.active_profile
        # рабочая копия шаблонов
        self._templates: list[TemplateEntry] = [
            TemplateEntry(t.name, t.body, t.hotkey) for t in self._settings.templates
        ]
        # новый ключ, введённый в поле (None — оставить сохранённый)
        self._new_api_key: str | None = None
        #: воркер добавления слова в словарь (пока идёт запрос к LLM)
        self._word_worker: WordAddWorker | None = None

        self.setWindowTitle("Настройки P_Switcher")
        self.setMinimumWidth(640)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        tabs.addTab(self._build_autoreplace_tab(), "Автозамена")
        tabs.addTab(self._build_hotkeys_tab(), "Горячие клавиши")
        tabs.addTab(self._build_spellcheck_tab(), "Онлайн-проверка")
        tabs.addTab(self._build_translate_tab(), "Перевод")
        tabs.addTab(self._build_network_tab(), "Сеть")
        tabs.addTab(self._build_web_tab(), "Веб-консоль")
        tabs.addTab(self._build_ai_tab(), "AI-подключения")
        tabs.addTab(self._build_exclusions_tab(), "Исключения")
        tabs.addTab(self._build_templates_tab(), "Шаблоны")
        tabs.addTab(self._build_dicts_tab(), "Словари")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Сохранить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    # --- вкладки ---

    def _build_autoreplace_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self._enabled_check = QCheckBox("Автопереключение раскладки (по пробелу)")
        self._enabled_check.setChecked(self._settings.autoreplace_enabled)
        layout.addWidget(self._enabled_check)
        self._autostart_check = QCheckBox("Запускать при входе в Windows")
        self._autostart_check.setChecked(self._settings.autostart)
        layout.addWidget(self._autostart_check)
        form = QFormLayout()
        self._min_len_spin = QSpinBox()
        self._min_len_spin.setRange(1, 12)
        self._min_len_spin.setValue(self._settings.min_word_len)
        self._min_len_spin.setToolTip("Слова короче не конвертируются")
        form.addRow("Минимальная длина слова:", self._min_len_spin)
        layout.addLayout(form)
        words = _StringListEditor(
            "слово и Enter", note="Слова-исключения: детектор их никогда не переключает."
        )
        words.set_items(self._settings.excluded_words)
        self._words_editor = words
        group = QGroupBox("Слова-исключения")
        group_layout = QVBoxLayout(group)
        group_layout.addWidget(words)
        layout.addWidget(group)
        layout.addStretch(1)
        return tab

    def _build_hotkeys_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.addWidget(
            QLabel(
                "Формат: «Ctrl+Alt+L», «Shift+Pause». Пусто — действие выключено."
            )
        )
        self._hotkey_edits: dict[str, QLineEdit] = {}
        specs = self._settings.hotkeys.specs()
        form = QFormLayout()
        for action, label in ACTION_LABELS.items():
            edit = QLineEdit()
            spec = specs.get(action)
            edit.setText(spec or "")
            edit.setPlaceholderText("выключено")
            self._hotkey_edits[action] = edit
            form.addRow(label + ":", edit)
        layout.addLayout(form)
        layout.addStretch(1)
        return tab

    def _build_spellcheck_tab(self) -> QWidget:
        tab = QWidget()
        form = QFormLayout(tab)
        sc = self._settings.spellcheck
        self._service_combo = QComboBox()
        for value, label in SERVICE_LABELS.items():
            self._service_combo.addItem(label, value)
        if sc.service in SERVICE_LABELS:
            self._service_combo.setCurrentIndex(
                list(SERVICE_LABELS).index(sc.service)
            )
        form.addRow("Сервис:", self._service_combo)
        self._lt_url_edit = QLineEdit(sc.languagetool_url)
        form.addRow("LanguageTool URL:", self._lt_url_edit)
        self._lt_style_check = QCheckBox("Отключать стилистические правила LanguageTool")
        self._lt_style_check.setChecked(sc.languagetool_disable_style)
        form.addRow("", self._lt_style_check)
        self._lang_combo = QComboBox()
        for value, label in (
            ("auto", "определять по буквам"),
            ("ru", "русский"),
            ("en", "английский"),
        ):
            self._lang_combo.addItem(label, value)
        if sc.language in ("auto", "ru", "en"):
            self._lang_combo.setCurrentIndex(("auto", "ru", "en").index(sc.language))
        form.addRow("Язык проверки:", self._lang_combo)
        return tab

    def _build_translate_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        group = QGroupBox("Смена языка текста через LLM (перевод)")
        group_layout = QFormLayout(group)

        self._translate_enabled_check = QCheckBox(
            "Включить смену языка текста через LLM"
        )
        self._translate_enabled_check.setChecked(self._settings.translate.enabled)
        self._translate_enabled_check.setToolTip(
            "Перевод выделенного текста (или последнего слова) через "
            "активное AI-подключение: хоткей, меню по правой кнопке мыши "
            "и пункт меню трея. Выключено — перевод не запускается, "
            "текст никуда не отправляется."
        )
        group_layout.addRow("", self._translate_enabled_check)

        self._translate_target_combo = QComboBox()
        for value, label in (
            ("en", "на английский"),
            ("ru", "на русский"),
            ("auto", "автоматически (русский <-> английский)"),
        ):
            self._translate_target_combo.addItem(label, value)
        target = self._settings.translate.target_lang
        if target in ("auto", "ru", "en"):
            self._translate_target_combo.setCurrentIndex(
                ("en", "ru", "auto").index(target)
            )
        group_layout.addRow("Переводить:", self._translate_target_combo)

        self._right_click_combo = QComboBox()
        for value, label in (
            ("off", "выключено"),
            ("ctrl_right", "Ctrl + правая кнопка мыши"),
            ("right", "правая кнопка мыши (по выделенному тексту)"),
        ):
            self._right_click_combo.addItem(label, value)
        mode = self._settings.translate.right_click
        if mode in ("off", "ctrl_right", "right"):
            self._right_click_combo.setCurrentIndex(
                ("off", "ctrl_right", "right").index(mode)
            )
        self._right_click_combo.setToolTip(
            "При включении правый клик по выделенному тексту открывает "
            "меню перевода вместо обычного контекстного меню приложения "
            "(пункт «Системное меню» возвращает его). Работает при "
            "настроенном AI-подключении."
        )
        group_layout.addRow("Меню по правой кнопке:", self._right_click_combo)

        hotkey = self._settings.hotkeys.translate_selection or "не назначен"
        note = QLabel(
            f"Горячая клавиша: {hotkey} (меняется на вкладке «Горячие "
            "клавиши»). Перевод выполняется активным AI-подключением: "
            "выделите текст и нажмите сочетание — перевод заменит выделение."
        )
        note.setWordWrap(True)
        group_layout.addRow("", note)
        layout.addWidget(group)
        layout.addStretch(1)
        return tab

    def _build_network_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        group = QGroupBox("Отправка текста на сервисы")
        group_layout = QVBoxLayout(group)
        self._local_only_check = QCheckBox(
            "Только внутренняя сеть — запретить сторонние сервисы"
        )
        self._local_only_check.setChecked(
            self._settings.network.local_network_only
        )
        self._local_only_check.setToolTip(
            "Онлайн-проверка орфографии и запросы к LLM будут работать "
            "только для серверов внутренней сети"
        )
        group_layout.addWidget(self._local_only_check)
        note = QLabel(
            "В этом режиме текст пользователя отправляется только на "
            "localhost и приватные адреса (10.x.x.x, 172.16–31.x.x, "
            "192.168.x.x, домены .local/.lan/.internal). Публичные сервисы "
            "— Яндекс Спеллер, api.languagetool.org, OpenRouter, Groq — "
            "блокируются, пока режим включён. Автопереключение раскладки и "
            "офлайн-проверка опечаток работают без сети в любом режиме."
        )
        note.setWordWrap(True)
        group_layout.addWidget(note)
        if self._open_connections is not None:
            connections_btn = QPushButton("Проверить подключения...")
            connections_btn.clicked.connect(self._open_connections)
            group_layout.addWidget(connections_btn)
        layout.addWidget(group)
        layout.addStretch(1)
        return tab

    def _build_web_tab(self) -> QWidget:
        """Вкладка веб-консоли: вкл/выкл, адрес, порт, токен (#40)."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        group = QGroupBox("Управление из браузера")
        group_layout = QVBoxLayout(group)
        self._web_enabled_check = QCheckBox("Включить веб-консоль")
        self._web_enabled_check.setChecked(self._settings.web_console.enabled)
        self._web_enabled_check.setToolTip(
            "HTTP-сервер в потоке приложения: состояние, автозамена, "
            "раскладка, AI-профиль, исключения, config.json и журнал"
        )
        group_layout.addWidget(self._web_enabled_check)
        addr_row = QHBoxLayout()
        addr_row.addWidget(QLabel("Адрес:"))
        self._web_host_edit = QLineEdit(self._settings.web_console.host)
        addr_row.addWidget(self._web_host_edit)
        addr_row.addWidget(QLabel("Порт:"))
        self._web_port_spin = QSpinBox()
        self._web_port_spin.setRange(1, 65535)
        self._web_port_spin.setValue(self._settings.web_console.port)
        addr_row.addWidget(self._web_port_spin)
        group_layout.addLayout(addr_row)
        token_row = QHBoxLayout()
        token_row.addWidget(QLabel("Токен:"))
        self._web_token_edit = QLineEdit(self._settings.web_console.token)
        self._web_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._web_token_edit.setPlaceholderText("пусто - без авторизации")
        token_row.addWidget(self._web_token_edit)
        group_layout.addLayout(token_row)
        note = QLabel(
            "По умолчанию доступ только с этого ПК (127.0.0.1). Для доступа "
            "из сети укажите адрес 0.0.0.0 и задайте токен: запросы к /api/* "
            "требуют заголовка X-PSW-Token. Изменения применяются на лету: "
            "сервер перезапускается при смене адреса или порта. Ключи AI в "
            "консоли скрыты маской **** и не перезаписываются ею."
        )
        note.setWordWrap(True)
        group_layout.addWidget(note)
        layout.addWidget(group)
        layout.addStretch(1)
        return tab

    def _build_ai_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)

        left = QVBoxLayout()
        self._profile_list = QListWidget()
        self._profile_list.currentRowChanged.connect(self._on_profile_selected)
        left.addWidget(self._profile_list)
        buttons_row = QHBoxLayout()
        add = QPushButton("Добавить")
        add.clicked.connect(self._add_profile)
        buttons_row.addWidget(add)
        remove = QPushButton("Удалить")
        remove.clicked.connect(self._remove_profile)
        buttons_row.addWidget(remove)
        activate = QPushButton("Сделать активным")
        activate.clicked.connect(self._activate_profile)
        buttons_row.addWidget(activate)
        left.addLayout(buttons_row)
        layout.addLayout(left)

        form = QFormLayout()
        self._name_edit = QLineEdit()
        form.addRow("Имя профиля:", self._name_edit)
        self._provider_combo = QComboBox()
        for value, label in PROVIDER_LABELS.items():
            self._provider_combo.addItem(label, value)
        form.addRow("Провайдер:", self._provider_combo)
        self._base_url_edit = QLineEdit()
        self._base_url_edit.setPlaceholderText("пусто — из пресета провайдера")
        form.addRow("Base URL:", self._base_url_edit)
        self._model_edit = QLineEdit()
        self._model_edit.setPlaceholderText("пусто — модель пресета")
        form.addRow("Модель:", self._model_edit)
        self._key_edit = QLineEdit()
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.textChanged.connect(self._on_key_changed)
        form.addRow("Ключ API:", self._key_edit)
        self._key_note = QLabel("хранится только зашифрованной (DPAPI)")
        form.addRow("", self._key_note)
        self._fallback_edit = QLineEdit()
        self._fallback_edit.setPlaceholderText("через запятую")
        form.addRow("Запасные модели:", self._fallback_edit)
        self._timeout_spin = QSpinBox()
        self._timeout_spin.setRange(5, 120)
        self._timeout_spin.setSuffix(" с")
        form.addRow("Таймаут:", self._timeout_spin)
        self._proxy_edit = QLineEdit()
        self._proxy_edit.setPlaceholderText("http://... или socks5://..., пусто — без прокси")
        form.addRow("Прокси:", self._proxy_edit)
        self._log_prompts_check = QCheckBox(
            "Логировать запросы к LLM (промпты и ответы в консоль)"
        )
        self._log_prompts_check.setChecked(self._settings.ai.log_prompts)
        self._log_prompts_check.setToolTip(
            "В лог/консоль пишутся отправленные данные (system- и "
            "user-промпт) и ответ модели — удобно проверять промпт, "
            "который получает LLM. В windowed-exe без консоли вывода "
            "нет; текст запроса виден в логе, когда галочка включена."
        )
        form.addRow("", self._log_prompts_check)
        self._ai_autoreplace_check = QCheckBox(
            "AI-автозамена слова по пробелу (LLM)"
        )
        self._ai_autoreplace_check.setChecked(self._settings.ai.autoreplace_llm)
        self._ai_autoreplace_check.setToolTip(
            "Слово, неизвестное словарю текущего языка, исправляется "
            "через LLM автоматически после пробела (раскладка и опечатки). "
            "Внимание: текст уходит на LLM автоматически, без хоткея — "
            "по умолчанию галочка выключена. Обычные слова не "
            "отправляются: работает и хоткей Ctrl+Pause для ручной "
            "правки последнего слова."
        )
        form.addRow("", self._ai_autoreplace_check)
        test_btn = QPushButton("Проверить подключение")
        test_btn.clicked.connect(self._test_connection)
        form.addRow("", test_btn)
        self._test_status = QLabel("")
        self._test_status.setWordWrap(True)
        form.addRow("", self._test_status)
        layout.addLayout(form)

        self._reload_profile_list()
        return tab

    def _build_exclusions_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        apps = _StringListEditor(
            "имя exe, например wordpad",
            note=(
                "Приложения-исключения: в них не работают ни автозамена, ни хоткеи. "
                "Менеджеры паролей исключены всегда."
            ),
        )
        apps.set_items(self._settings.excluded_apps)
        layout.addWidget(apps)
        self._apps_editor = apps
        return tab

    def _build_templates_tab(self) -> QWidget:
        tab = QWidget()
        layout = QHBoxLayout(tab)
        left = QVBoxLayout()
        self._template_list = QListWidget()
        self._template_list.currentRowChanged.connect(self._on_template_selected)
        left.addWidget(self._template_list)
        row = QHBoxLayout()
        add = QPushButton("Добавить")
        add.clicked.connect(self._add_template)
        row.addWidget(add)
        remove = QPushButton("Удалить")
        remove.clicked.connect(self._remove_template)
        row.addWidget(remove)
        left.addLayout(row)
        layout.addLayout(left)

        form = QFormLayout()
        self._template_name_edit = QLineEdit()
        form.addRow("Имя:", self._template_name_edit)
        self._template_body_edit = QPlainTextEdit()
        self._template_body_edit.setPlaceholderText(
            "Текст; подстановки: {date}, {time}, {datetime}"
        )
        form.addRow("Текст:", self._template_body_edit)
        self._template_hotkey_edit = QLineEdit()
        self._template_hotkey_edit.setPlaceholderText(
            "Например: Ctrl+Alt+D; пусто — без хоткея"
        )
        form.addRow("Хоткей:", self._template_hotkey_edit)
        layout.addLayout(form)

        self._reload_template_list()
        return tab

    def _reload_template_list(self) -> None:
        self._template_list.blockSignals(True)
        self._template_list.clear()
        for template in self._templates:
            hotkey = f" [{template.hotkey}]" if template.hotkey else ""
            self._template_list.addItem(template.name + hotkey)
        self._template_list.blockSignals(False)
        if self._templates:
            self._template_list.setCurrentRow(0)
            self._load_template(self._templates[0])

    def _on_template_selected(self, row: int) -> None:
        if 0 <= row < len(self._templates):
            self._load_template(self._templates[row])

    def _load_template(self, template: TemplateEntry) -> None:
        self._template_name_edit.setText(template.name)
        self._template_body_edit.setPlainText(template.body)
        self._template_hotkey_edit.setText(template.hotkey or "")

    def _stash_current_template(self) -> None:
        """Записать правки полей в текущий выбранный шаблон."""
        row = self._template_list.currentRow()
        if not (0 <= row < len(self._templates)):
            return
        template = self._templates[row]
        template.name = self._template_name_edit.text().strip() or template.name
        template.body = self._template_body_edit.toPlainText()
        hotkey = self._template_hotkey_edit.text().strip()
        template.hotkey = hotkey or None

    def _add_template(self) -> None:
        self._stash_current_template()
        base = "Новый шаблон"
        name = base
        index = 2
        while any(t.name == name for t in self._templates):
            name = f"{base} {index}"
            index += 1
        self._templates.append(TemplateEntry(name=name, body=""))
        self._reload_template_list()

    def _remove_template(self) -> None:
        row = self._template_list.currentRow()
        if 0 <= row < len(self._templates):
            del self._templates[row]
            self._reload_template_list()

    def _build_dicts_tab(self) -> QWidget:
        tab = QWidget()
        outer = QVBoxLayout(tab)
        new_word = QGroupBox("Новое слово (отбор через LLM)")
        form = QFormLayout(new_word)
        self._new_word_edit = QLineEdit()
        self._new_word_edit.setPlaceholderText("слово, например: девопс")
        form.addRow("Слово:", self._new_word_edit)
        self._new_word_lang_combo = QComboBox()
        for value, label in (
            ("auto", "определить через LLM"),
            ("ru", "русский"),
            ("en", "английский"),
        ):
            self._new_word_lang_combo.addItem(label, value)
        form.addRow("Язык:", self._new_word_lang_combo)
        add_word_btn = QPushButton("Проверить и добавить")
        add_word_btn.clicked.connect(self._add_word_to_dictionary)
        form.addRow("", add_word_btn)
        self._new_word_status = QLabel(
            "LLM решает, настоящее ли это слово, и записывает его в словарь."
        )
        self._new_word_status.setWordWrap(True)
        form.addRow("", self._new_word_status)
        outer.addWidget(new_word)

        layout = QFormLayout()
        self._dict_dir_edit = QLineEdit(self._settings.dict_dir)
        browse = QPushButton("Обзор...")
        browse.clicked.connect(self._browse_dict_dir)
        row = QHBoxLayout()
        row.addWidget(self._dict_dir_edit)
        row.addWidget(browse)
        wrap = QWidget()
        wrap.setLayout(row)
        layout.addRow("Каталог словарей:", wrap)
        note = QLabel(
            "Файлы en.txt и ru.txt со строками «<слово> <частота>». "
            "Пользовательские частоты складываются со встроенными."
        )
        note.setWordWrap(True)
        layout.addRow("", note)
        outer.addLayout(layout)
        outer.addStretch(1)
        return tab

    # --- новое слово в словарь (LLM-отбор) ---

    def _add_word_to_dictionary(self) -> None:
        """Запросить LLM-отбор слова и добавить его в пользовательский словарь."""
        word = self._new_word_edit.text().strip()
        if not word:
            self._new_word_status.setText("Введите слово.")
            return
        if self._word_worker is not None:
            return  # предыдущий запрос ещё идёт
        lang = self._new_word_lang_combo.currentData() or "auto"
        worker = WordAddWorker(self._runtime, word, lang)
        self._word_worker = worker
        worker.finished.connect(self._show_word_added)
        start_daemon(worker.run)
        self._new_word_status.setText("LLM проверяет слово...")

    def _show_word_added(self, result: Any) -> None:
        """Результат LLM-отбора (в GUI-потоке): статус и очистка поля."""
        self._word_worker = None
        ok = bool(getattr(result, "ok", False))
        word = getattr(result, "word", "")
        lang = getattr(result, "lang", "")
        detail = getattr(result, "detail", "")
        lang_note = f" ({lang.upper()})" if lang else ""
        if ok:
            self._new_word_status.setText(f"«{word}»{lang_note}: {detail}")
            self._new_word_edit.clear()
            # runtime мог назначить каталог словарей по умолчанию — покажем его
            self._dict_dir_edit.setText(self._runtime.settings.dict_dir)
        else:
            self._new_word_status.setText(f"«{word}» не добавлено: {detail}")

    # --- AI-профили ---

    def _reload_profile_list(self) -> None:
        self._profile_list.blockSignals(True)
        self._profile_list.clear()
        for profile in self._profiles:
            mark = " (активный)" if profile.name == self._active_profile else ""
            self._profile_list.addItem(profile.name + mark)
        self._profile_list.blockSignals(False)
        if self._profiles:
            self._profile_list.setCurrentRow(0)
            self._load_profile(self._profiles[0])

    def _on_profile_selected(self, row: int) -> None:
        if 0 <= row < len(self._profiles):
            self._load_profile(self._profiles[row])

    def _load_profile(self, profile: AIProfileSettings) -> None:
        self._name_edit.setText(profile.name)
        self._provider_combo.setCurrentIndex(
            list(PROVIDER_LABELS).index(profile.provider)
            if profile.provider in PROVIDER_LABELS
            else 0
        )
        self._base_url_edit.setText(profile.base_url)
        self._model_edit.setText(profile.model)
        self._key_edit.blockSignals(True)
        self._key_edit.clear()
        self._key_edit.setPlaceholderText(
            "**** сохранён" if profile.api_key_encrypted else "ключ не задан"
        )
        self._key_edit.blockSignals(False)
        self._new_api_key = None
        self._fallback_edit.setText(", ".join(profile.fallback_models))
        self._timeout_spin.setValue(int(profile.timeout_s))
        self._proxy_edit.setText(profile.proxy or "")

    def _stash_current_profile(self) -> None:
        """Записать правки полей в текущий выбранный профиль."""
        row = self._profile_list.currentRow()
        if not (0 <= row < len(self._profiles)):
            return
        profile = self._profiles[row]
        profile.name = self._name_edit.text().strip() or profile.name
        profile.provider = self._provider_combo.currentData() or profile.provider
        profile.base_url = self._base_url_edit.text().strip()
        profile.model = self._model_edit.text().strip()
        profile.fallback_models = [
            m.strip() for m in self._fallback_edit.text().split(",") if m.strip()
        ]
        profile.timeout_s = float(self._timeout_spin.value())
        proxy = self._proxy_edit.text().strip()
        profile.proxy = proxy or None
        if self._new_api_key is not None:
            profile.api_key_encrypted = self._encrypt_key(self._new_api_key)
            self._new_api_key = None

    def _encrypt_key(self, plain: str) -> str | None:
        try:
            return encrypt_api_key(plain, self._runtime.key_protector)
        except (RuntimeError, OSError) as exc:
            QMessageBox.warning(
                self,
                "Ключ API",
                f"Не удалось зашифровать ключ: {exc}",
            )
            return None

    def _add_profile(self) -> None:
        base = "Новый профиль"
        name = base
        index = 2
        while any(p.name == name for p in self._profiles):
            name = f"{base} {index}"
            index += 1
        self._stash_current_profile()
        self._profiles.append(AIProfileSettings(name=name))
        self._reload_profile_list()

    def _remove_profile(self) -> None:
        row = self._profile_list.currentRow()
        if not (0 <= row < len(self._profiles)) or len(self._profiles) == 1:
            return
        del self._profiles[row]
        if self._active_profile not in [p.name for p in self._profiles]:
            self._active_profile = self._profiles[0].name if self._profiles else ""
        self._reload_profile_list()

    def _activate_profile(self) -> None:
        self._stash_current_profile()
        row = self._profile_list.currentRow()
        if 0 <= row < len(self._profiles):
            self._active_profile = self._profiles[row].name
            self._reload_profile_list()

    def _on_key_changed(self) -> None:
        text = self._key_edit.text()
        self._new_api_key = text if text else None

    def _test_connection(self) -> None:
        """Построить корректор из полей и проверить подключение в потоке."""
        self._stash_current_profile()
        row = self._profile_list.currentRow()
        if not (0 <= row < len(self._profiles)):
            return
        profile = self._profiles[row]
        from pswitcher.core.ai import AIProfile

        ai_profile = AIProfile.from_settings(
            profile.name,
            provider=profile.provider,
            base_url=profile.base_url or None,
            model=profile.model or None,
            api_key_encrypted=profile.api_key_encrypted,
            fallback_models=tuple(profile.fallback_models),
            timeout_s=profile.timeout_s,
            proxy=profile.proxy,
        )
        corrector = AICorrector(ai_profile, key_protector=self._runtime.key_protector)
        tester = ConnectionTester(corrector)
        tester.finished.connect(self._show_test_result)
        threading.Thread(target=tester.run, daemon=True).start()
        self._test_status.setText("Проверяю подключение...")

    def _show_test_result(self, result: Any) -> None:
        ok, detail = bool(getattr(result, "ok", False)), getattr(result, "detail", "")
        model = getattr(result, "model", "")
        if ok:
            self._test_status.setText(f"Подключение ок ({model}): {detail}")
        else:
            self._test_status.setText(f"Ошибка ({model}): {detail}")

    # --- словари ---

    def _browse_dict_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Каталог словарей")
        if path:
            self._dict_dir_edit.setText(path)

    # --- сохранение ---

    def _collect(self) -> Settings | None:
        """Собрать Settings из полей; None — ошибка валидации (сообщение показано)."""
        hotkeys = HotkeySettings()
        for action, edit in self._hotkey_edits.items():
            spec = edit.text().strip()
            setattr(hotkeys, action, spec or None)
        # явная валидация спеков: пользователь должен увидеть опечатку
        for action, spec_value in hotkeys.specs().items():
            if spec_value is None:
                continue
            try:
                Hotkey.parse(spec_value)
            except HotkeyError as exc:
                QMessageBox.warning(
                    self,
                    "Горячие клавиши",
                    f"Невалидный хоткей «{spec_value}» для «{ACTION_LABELS.get(action, action)}»:"
                    f"\n{exc}",
                )
                return None

        sc = SpellcheckSettings(
            service=self._service_combo.currentData() or "yandex",
            languagetool_url=self._lt_url_edit.text().strip(),
            languagetool_disable_style=self._lt_style_check.isChecked(),
            language=self._lang_combo.currentData() or "auto",
        )
        translate = TranslateSettings(
            enabled=self._translate_enabled_check.isChecked(),
            target_lang=self._translate_target_combo.currentData() or "en",
            right_click=self._right_click_combo.currentData() or "off",
        )
        network = NetworkSettings(
            local_network_only=self._local_only_check.isChecked()
        )
        web_console = WebConsoleSettings(
            enabled=self._web_enabled_check.isChecked(),
            host=self._web_host_edit.text().strip() or "127.0.0.1",
            port=self._web_port_spin.value(),
            token=self._web_token_edit.text().strip(),
        )
        self._stash_current_profile()
        ai = AISettings(
            profiles=[_clone_profile(p) for p in self._profiles],
            active_profile=self._active_profile,
            max_edits_warning=self._settings.ai.max_edits_warning,
            log_prompts=self._log_prompts_check.isChecked(),
            autoreplace_llm=self._ai_autoreplace_check.isChecked(),
        )
        # шаблоны: валидация хоткеев и общий конфликт-чек с действиями
        self._stash_current_template()
        templates = [
            TemplateEntry(t.name, t.body, t.hotkey) for t in self._templates
        ]
        combined = hotkeys.parse()
        for template in templates:
            if not template.hotkey:
                continue
            try:
                combined[f"template:{template.name}"] = Hotkey.parse(template.hotkey)
            except HotkeyError as exc:
                QMessageBox.warning(
                    self,
                    "Шаблоны",
                    f"Невалидный хоткей шаблона «{template.name}»:\n{exc}",
                )
                return None
        conflicts = find_conflicts(combined)
        if conflicts:
            detail = "\n".join(f"«{spec}»: {', '.join(acts)}" for spec, acts in conflicts.items())
            QMessageBox.warning(
                self,
                "Горячие клавиши",
                "Конфликт сочетаний (одинаковые у разных действий):\n" + detail,
            )
            return None
        new = Settings()
        new.autoreplace_enabled = self._enabled_check.isChecked()
        new.min_word_len = self._min_len_spin.value()
        new.hotkeys = hotkeys
        new.spellcheck = sc
        new.translate = translate
        new.network = network
        new.web_console = web_console
        new.ai = ai
        new.templates = templates
        new.excluded_apps = self._apps_editor.items()
        new.excluded_words = self._words_editor.items()
        new.dict_dir = self._dict_dir_edit.text().strip()
        new.autostart = self._autostart_check.isChecked()
        return new

    def _on_save(self) -> None:
        new = self._collect()
        if new is None:
            return
        self._runtime.apply_settings(new)
        self._sync_autostart(new.autostart)
        self.accept()

    def _sync_autostart(self, enabled: bool) -> None:
        """Синхронизировать ключ автозапуска (Windows; сбой не блокирует сохранение)."""
        try:
            from pswitcher.win import autostart
        except ImportError:
            return
        try:
            if not autostart.sync(enabled):
                QMessageBox.warning(
                    self,
                    "Автозапуск",
                    "Не удалось обновить запись автозапуска (см. лог).",
                )
        except RuntimeError as exc:
            QMessageBox.warning(self, "Автозапуск", str(exc))


def _clone_profile(profile: AIProfileSettings) -> AIProfileSettings:
    """Независимая копия профиля (список fallback не шарится)."""
    return AIProfileSettings(
        name=profile.name,
        provider=profile.provider,
        base_url=profile.base_url,
        model=profile.model,
        api_key_encrypted=profile.api_key_encrypted,
        fallback_models=list(profile.fallback_models),
        timeout_s=profile.timeout_s,
        proxy=profile.proxy,
    )
