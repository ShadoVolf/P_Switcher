"""Сборка ядра в работающее приложение: события хука -> действия.

Runtime держит настройки, детектор, автозамену и матчер хоткеев, обрабатывает
клавиатурные события и вызывает платформенные операции через порты
(RuntimePorts). Логика решений — целиком в core; win-слой только исполняет.

Порты подменяются в тестах, поэтому сам Runtime платформонезависим.
"""

from __future__ import annotations

import dataclasses
import logging
import os
import shutil
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from pswitcher.core import userdict
from pswitcher.core.ai import (
    AI_FIX_SYSTEM_PROMPT,
    AICorrectionError,
    AICorrector,
    AIProfile,
    KeyProtector,
    clean_model_text,
)
from pswitcher.core.autoreplace import AutoReplace, apply_case_from_source
from pswitcher.core.detector import (
    Detector,
    DetectorConfig,
    load_bundled_frequencies,
    merge_user_frequencies,
)
from pswitcher.core.exclusions import Exclusions, normalize_word
from pswitcher.core.hotkeys import (
    KEY_NAMES,
    VK_PAUSE,
    VK_SPACE,
    Hotkey,
    HotkeyError,
    HotkeyMatcher,
    SelectionToggler,
)
from pswitcher.core.layout import Language
from pswitcher.core.netpolicy import NetworkPolicy
from pswitcher.core.settings import Settings
from pswitcher.core.spellcheck import (
    DEFAULT_YANDEX_URL,
    SpellChecker,
    SpellcheckError,
    detect_language,
    make_spellchecker,
)
from pswitcher.core.spelling import OfflineTypoCorrector, SpellingConfig
from pswitcher.core.templates import (
    TemplateEntry,
    parse_template_action,
    render_template_body,
    template_action,
)
from pswitcher.core.textops import EditSpan, layout_convert_auto
from pswitcher.core.translate import AITranslator
from pswitcher.core.userdict import WordAddResult, default_dict_dir
from pswitcher.core.vk_map import vks_to_word
from pswitcher.core.wordjudge import AIWordJudge
from pswitcher.win.focus import FocusChangeDetector, FocusContext
from pswitcher.win.keyboard_hook import KeyboardHook

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class RuntimePorts:
    """Платформенные операции (в тестах подменяются фейками)."""

    #: переключить раскладку ОС на язык
    switch_layout: Callable[[Language], bool]
    #: текущая раскладка активного окна (None — неизвестна)
    get_current_layout: Callable[[], Language | None]
    #: стереть char_count символов Backspace и напечатать text;
    #: keyword-аргумент expected_focus — контекст фокуса в момент
    #: триггера: не совпал перед стиранием — замена отменяется (#38)
    replace_word: Callable[..., bool]
    #: Ctrl+C и чтение выделенного (None — выделения нет)
    copy_selection: Callable[[], str | None]
    #: заменить выделение вставкой text (Ctrl+V)
    paste_text: Callable[[str], bool]
    #: имя exe активного окна (None — не определено)
    get_foreground_process: Callable[[], str | None] = lambda: None
    #: контекст фокуса активного окна (hwnd фокуса + каретка); None —
    #: недоступен (не Windows): проверки фокуса молча выключаются
    get_focus_context: Callable[[], FocusContext] = lambda: None
    #: уведомление UI об изменении состояния (вкл/выкл автозамены)
    on_state_changed: Callable[[], None] | None = None
    #: показать окно подтверждения правок (асинхронно, из любого потока):
    #: (исходный текст, правки EditSpan, признак «слишком много правок»)
    show_confirmation: Callable[[str, list[EditSpan], bool], None] | None = None
    #: открыть окно буфера обмена и шаблонов (асинхронно, из потока хука)
    show_clipboard: Callable[[], None] | None = None
    #: выполнить сетевое действие вне потока хука (поток-демон).
    #: LLM-запросы длятся секундами: синхронный вызов из LL-хука приводит
    #: к его снятию системой (LowLevelHooksTimeout) и задержке ввода.
    #: None — выполнять в текущем потоке (консольный режим, тесты)
    run_async: Callable[[Callable[[], None]], None] | None = None


def get_foreground_layout_process() -> Callable[[], str | None]:
    """Порт имени процесса активного окна, безопасный на любой платформе."""
    from pswitcher.win.clipboard import get_foreground_process_name

    def _process() -> str | None:
        try:
            return get_foreground_process_name()
        except RuntimeError:
            return None

    return _process


def default_key_protector() -> KeyProtector:
    """Протектор ключей: DPAPI на Windows (на других ОС вызовы поднимут ошибку)."""
    from pswitcher.win.dpapi import DPAPIKeyProtector

    return DPAPIKeyProtector()


def default_ports() -> RuntimePorts:
    """Порты для Windows; на других платформах вызовы поднимут RuntimeError."""
    from pswitcher.win import manual_ops
    from pswitcher.win.focus import get_focus_context
    from pswitcher.win.keyboard_hook import get_foreground_layout_lang
    from pswitcher.win.layout_switch import switch_layout
    from pswitcher.win.send_input import replace_word

    def _switch(lang: Language) -> bool:
        return switch_layout(lang)

    def _current() -> Language | None:
        return get_foreground_layout_lang()

    def _replace(char_count: int, text: str, expected_focus: FocusContext = None) -> bool:
        return replace_word(char_count, text, expected_focus=expected_focus)

    return RuntimePorts(
        switch_layout=_switch,
        get_current_layout=_current,
        replace_word=_replace,
        copy_selection=manual_ops.copy_selection,
        paste_text=manual_ops.paste_text,
        get_foreground_process=get_foreground_layout_process(),
        get_focus_context=get_focus_context,
    )


#: имя файла настроек (portable-режим: рядом с программой, где exe)
CONFIG_FILENAME = "config.json"
#: прежнее расположение настроек (переносится в config.json при первом запуске)
LEGACY_SETTINGS_SUBDIR = "P_Switcher"
LEGACY_SETTINGS_FILENAME = "settings.json"
#: переменная окружения с явным путём к файлу настроек (тесты/нестандартные схемы)
CONFIG_ENV_VAR = "PSWITCHER_CONFIG"


def program_dir() -> Path:
    """Каталог программы: рядом с exe (PyInstaller, Nuitka) или корень клона.

    В onefile-сборке PyInstaller код исполняется из временного каталога
    распаковки (_MEIPASS), но sys.executable всегда указывает на сам exe —
    portable-настройки берём именно оттуда. В сборке Nuitka (onefile,
    standalone) sys.frozen не ставится вовсе (nuitka.net, Tips); признак
    компиляции — атрибут __compiled__ у compiled-модуля, а путь к самому
    exe — sys.argv[0]: sys.executable в onefile-режиме указывает на
    распакованную копию во временном каталоге ({CACHE_DIR}/...), куда
    настройки класть нельзя. Без сборки (запуск из исходников) это корень
    клона репозитория (рядом с pyproject.toml); при установке pip — каталог
    пакета в site-packages.
    """
    if "__compiled__" in globals():  # Nuitka (одна compiled-версия runtime.py в exe)
        nuitka_exe = Path(sys.argv[0]).resolve()
        if nuitka_exe.is_file():
            return nuitka_exe.parent
        return Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False):  # PyInstaller
        return Path(sys.executable).resolve().parent
    package_root = Path(__file__).resolve().parents[1]  # src/ или site-packages/
    repo_root = package_root.parent
    if (repo_root / "pyproject.toml").is_file():
        return repo_root
    return package_root


def _dir_writable(directory: Path) -> bool:
    """True, если в каталог можно записать файл (создав его при необходимости)."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".pswitcher_write_probe"
        probe.write_text("", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False
    return True


def _legacy_settings_path() -> Path:
    """Прежнее расположение: %APPDATA%/P_Switcher/settings.json (или HOME)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
    else:
        base = str(Path.home())
    return Path(base) / LEGACY_SETTINGS_SUBDIR / LEGACY_SETTINGS_FILENAME


def _migrate_legacy_settings(target: Path) -> None:
    """Разовый перенос старых настроек: settings.json -> config.json.

    Старый файл не удаляется (остаётся как резервная копия); поле
    api_key_encrypted переносится как есть — DPAPI-блоб привязан к учётной
    записи Windows и после переноса остаётся валидным.
    """
    legacy = _legacy_settings_path()
    if target.exists() or not legacy.exists():
        return
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(legacy, target)
        logger.info("настройки перенесены из %s в %s", legacy, target)
    except OSError as exc:
        logger.warning("перенос настроек %s не удался: %s", legacy, exc)


def default_settings_path(base_dir: Path | None = None) -> Path:
    """Путь к настройкам: config.json в каталоге программы (portable-режим).

    Порядок выбора:
    1) переменная окружения PSWITCHER_CONFIG (явный путь — тесты и
       нестандартные схемы размещения);
    2) каталог программы: рядом с exe (PyInstaller, включая onefile) или
       корень клона при запуске из исходников;
    3) откат к %APPDATA%/P_Switcher/config.json, если каталог программы
       недоступен на запись (например, Program Files без прав администратора).

    При первом запуске прежний %APPDATA%/P_Switcher/settings.json копируется
    в config.json, чтобы существующие настройки (хоткеи, AI-профили с
    DPAPI-ключами, исключения) не потерялись.
    """
    override = os.environ.get(CONFIG_ENV_VAR)
    if override:
        return Path(override)

    if base_dir is None:
        base_dir = program_dir()
    if _dir_writable(base_dir):
        target = base_dir / CONFIG_FILENAME
    else:
        target = _legacy_settings_path().with_name(CONFIG_FILENAME)
        logger.warning(
            "каталог программы %s недоступен на запись; настройки хранятся в %s",
            base_dir,
            target.parent,
        )
    _migrate_legacy_settings(target)
    return target


class Runtime:
    """Живое приложение без UI: хук -> автозамена/хоткеи -> win-операции."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        ports: RuntimePorts | None = None,
        settings_path: Path | None = None,
        spellchecker: SpellChecker | None = None,
        ai_corrector: AICorrector | None = None,
        key_protector: KeyProtector | None = None,
    ) -> None:
        self.settings = settings if settings is not None else Settings()
        self.settings_path = settings_path
        self._ports = ports if ports is not None else default_ports()
        self._matcher = HotkeyMatcher(self.settings.hotkeys.parse())
        self._toggler = SelectionToggler()
        self._detector: Detector | None = None
        self._autoreplace: AutoReplace | None = None
        self._exclusions: Exclusions | None = None
        #: корректор из настроек (False — переопределён снаружи, не пересобираем)
        self._ai_corrector_external = ai_corrector is not None
        #: сервис проверки из настроек (False — переопределён снаружи)
        self._spellchecker_external = spellchecker is not None
        self._key_protector = key_protector
        self._ai_corrector = ai_corrector
        self._spellchecker = spellchecker
        #: сетевая политика («только внутренняя сеть»)
        self._net_policy = NetworkPolicy()
        self._offline_corrector: OfflineTypoCorrector | None = None
        #: UI занят (открыто окно подтверждения) — автозамена и хоткеи подавлены
        self._ui_busy = False
        self._rebuild_core()
        #: последнее слово (VK), регистр каждой буквы (Shift/Caps) и
        #: признак «завершено пробелом» — регистр нужен Pause/AI/автозамене,
        #: чтобы замена не печаталась строчными (#42)
        self._last_word_vks: list[int] | None = None
        self._last_word_uppers: list[bool] | None = None
        self._last_word_spaced: bool = False
        #: счётчик живых НАЖАТИЙ клавиатуры: AI-автозамена проверяет,
        #: не продолжил ли пользователь печатать во время запроса к LLM.
        #: Инкремент только на keydown: keyup пробела — пара к нажатию,
        #: запустившему замену, и не означает «пользователь печатает»
        #: (иначе AI-автозамена отменялась всегда ещё до ответа модели)
        self._input_seq: int = 0
        #: детектор смены фокуса/каретки между нажатиями: «последнее
        #: слово» (_last_word_vks) сбрасывается, когда пользователь
        #: ушёл кликом в другое поле/место — иначе Pause и AI стирали
        #: устаревшее слово в новой позиции (#38)
        self._focus = FocusChangeDetector()
        #: single-flight AI-автозамены: одна фоновая задача и не более
        #: одного «письма»-запроса (последнее слово вытесняет предыдущее).
        #: Без этого каждое неизвестное слово плодило свой поток с
        #: LLM-запросом до 30 с: десятки потоков давят на GIL, поток
        #: LL-хука не успевает к клавишам, Windows снимает хук — ввод
        #: «зависает» (#36)
        self._ai_request_lock = threading.Lock()
        self._ai_job_in_flight = False
        self._ai_pending: tuple[str, Language, int] | None = None
        #: пауза после сбоя LLM: не бомбардировать сервер (и себя потоками)
        self._ai_fail_until = 0.0
        self._hook: KeyboardHook | None = None

    # --- сборка ---

    @property
    def ai_corrector(self) -> AICorrector | None:
        """Активный AI-корректор (None — AI не настроен)."""
        return self._ai_corrector

    @property
    def spellchecker(self) -> SpellChecker | None:
        """Активный сервис онлайн-проверки (None — не настроен)."""
        return self._spellchecker

    @property
    def network_policy(self) -> NetworkPolicy:
        """Активная сетевая политика (режим «только внутренняя сеть»)."""
        return self._net_policy

    @property
    def key_protector(self) -> KeyProtector:
        """Протектор ключей API (шифрование ключа в окне настроек)."""
        if self._key_protector is not None:
            return self._key_protector
        return default_key_protector()

    def _rebuild_core(self) -> None:
        freq: dict[Language, dict[str, int]] = {
            lang: load_bundled_frequencies(lang) for lang in ("en", "ru")
        }
        merge_user_frequencies(freq, self.settings.dict_dir)
        # хоткеи шаблонов живут в матчере рядом с обычными действиями
        self._matcher.set_hotkeys(self._matcher_hotkeys())
        self._net_policy = NetworkPolicy(self.settings.network.local_network_only)
        if not self._spellchecker_external:
            # сервис онлайн-проверки пересобирается из настроек
            # (смена LanguageTool/Яндекс применяется без перезапуска)
            self._spellchecker = make_spellchecker(
                self.settings.spellcheck.service,
                languagetool_url=self.settings.spellcheck.languagetool_url,
                disable_style=self.settings.spellcheck.languagetool_disable_style,
            )
        config = DetectorConfig(
            min_word_len=self.settings.min_word_len,
            excluded_words=frozenset(self.settings.excluded_words),
        )
        self._detector = Detector(freq, config)
        self._autoreplace = AutoReplace(
            self._detector, enabled=self.settings.autoreplace_enabled
        )
        self._exclusions = Exclusions.from_settings(
            self.settings.excluded_apps, self.settings.excluded_words
        )
        self._offline_corrector = OfflineTypoCorrector(
            freq,
            config=SpellingConfig(min_word_len=self.settings.min_word_len),
        )
        if not self._ai_corrector_external:
            self._ai_corrector = self._make_ai_corrector()

    def _matcher_hotkeys(self) -> dict[str, Hotkey]:
        """Хоткеи действий + хоткеи шаблонов (template:Имя -> Hotkey)."""
        combined = self.settings.hotkeys.parse()
        for template in self.settings.templates:
            if not template.hotkey:
                continue
            try:
                combined[template_action(template.name)] = Hotkey.parse(
                    template.hotkey
                )
            except HotkeyError as exc:
                logger.warning(
                    "невалидный хоткей шаблона %r (%s): %s",
                    template.name,
                    template.hotkey,
                    exc,
                )
        return combined

    def _make_ai_corrector(self) -> AICorrector | None:
        """Корректор активного AI-профиля из настроек (или None)."""
        profile_settings = self.settings.ai.active()
        if profile_settings is None:
            return None
        profile = AIProfile.from_settings(
            profile_settings.name,
            provider=profile_settings.provider,
            base_url=profile_settings.base_url or None,
            model=profile_settings.model or None,
            api_key_encrypted=profile_settings.api_key_encrypted,
            fallback_models=tuple(profile_settings.fallback_models),
            timeout_s=profile_settings.timeout_s,
            proxy=profile_settings.proxy,
        )
        protector = (
            self._key_protector
            if self._key_protector is not None
            else default_key_protector()
        )
        return AICorrector(
            profile,
            key_protector=protector,
            max_edits_warning=self.settings.ai.max_edits_warning,
            log_prompts=self.settings.ai.log_prompts,
        )

    def apply_settings(self, settings: Settings) -> None:
        """Применить новые настройки без перезапуска (с сохранением на диск)."""
        self.settings = settings
        self._matcher.set_hotkeys(self._matcher_hotkeys())
        self._rebuild_core()
        self._save_settings()

    def set_state_listener(self, callback: Callable[[], None] | None) -> None:
        """Подписать UI на изменение состояния (вкл/выкл автозамены)."""
        self._ports = dataclasses.replace(
            self._ports, on_state_changed=callback
        )

    def set_confirmation_window(
        self, callback: Callable[[str, list[EditSpan], bool], None] | None
    ) -> None:
        """Подключить окно подтверждения правок (UI-режим).

        Колбэк вызывается из потока хука и обязан быть асинхронным
        (окно открывается в GUI-потоке через очередь событий).
        """
        self._ports = dataclasses.replace(self._ports, show_confirmation=callback)

    def set_ui_busy(self, busy: bool) -> None:
        """UI занят (модальное окно открыто): подавить автозамену и хоткеи."""
        self._ui_busy = busy

    def set_clipboard_window(
        self, callback: Callable[[], None] | None
    ) -> None:
        """Подключить окно буфера обмена/шаблонов (вызывается из потока хука)."""
        self._ports = dataclasses.replace(self._ports, show_clipboard=callback)

    def paste_text(self, text: str) -> None:
        """Вставить текст в активное окно (Ctrl+V через порт)."""
        if text:
            self._ports.paste_text(text)

    def paste_confirmed(self, text: str) -> None:
        """Вставить подтверждённый текст в приложение (из окна подтверждения)."""
        self.paste_text(text)

    def insert_template(self, name: str) -> None:
        """Вставить шаблон с подстановками {date}/{time}/{datetime}."""
        template = self._template_by_name(name)
        if template is None:
            logger.warning("шаблон не найден: %r", name)
            return
        rendered = render_template_body(template.body)
        if not rendered:
            logger.debug("insert_template: пустой шаблон %r", name)
            return
        self.paste_text(rendered)

    def _template_by_name(self, name: str) -> TemplateEntry | None:
        for template in self.settings.templates:
            if template.name == name:
                return template
        return None

    def current_layout(self) -> Language | None:
        """Раскладка активного окна (None — не определена)."""
        return self._current_layout()

    def last_word(self) -> str | None:
        """Последнее набранное слово (для меню трея и fallback AI)."""
        return self._last_word()

    def _reset_last_word(self) -> None:
        """Сбросить «последнее слово»: VK, регистр и признак пробела вместе."""
        self._last_word_vks = None
        self._last_word_uppers = None
        self._last_word_spaced = False

    def _save_settings(self) -> None:
        """Сохранить настройки на диск; сбой записи — предупреждение, не падение.

        Вызывается и из потока LL-хука (переключение хоткеем): исключение
        отсюда попадало в обработчик хука и логировалось как сбой ввода;
        занятый/недоступный файл — не повод ронять переключение.
        """
        if self.settings_path is None:
            return
        try:
            self.settings.save(self.settings_path)
        except OSError as exc:
            logger.warning(
                "не удалось сохранить настройки %s: %s", self.settings_path, exc
            )

    def save_settings(self) -> None:
        """Сохранить текущие настройки на диск (публично для UI и консоли).

        Пример: пункт меню трея «Веб-консоль...» включает консоль в
        настройках и сохраняет config.json до старта сервера.
        """
        self._save_settings()

    def add_word_to_exclusions(self, word: str) -> None:
        """Добавить слово в исключения (вызывается из меню трея).

        Слово в любом регистре; дубликаты игнорируются; настройки
        сохраняются на диск и применяются сразу.
        """
        word = normalize_word(word)
        if not word or word in self.settings.excluded_words:
            return
        self.settings.excluded_words.append(word)
        self._rebuild_core()
        self._save_settings()

    def remove_word_from_exclusions(self, word: str) -> None:
        """Убрать слово из исключений."""
        word = normalize_word(word)
        if word not in self.settings.excluded_words:
            return
        self.settings.excluded_words.remove(word)
        self._rebuild_core()
        self._save_settings()

    def _app_excluded(self) -> bool:
        """Активное окно — приложение-исключение (никаких вмешательств)."""
        assert self._exclusions is not None
        try:
            name = self._ports.get_foreground_process()
        except RuntimeError:
            return False
        return self._exclusions.is_app_excluded(name)

    # --- события хука ---

    def handle_event(
        self,
        kind: Literal["down", "up"],
        vk: int,
        *,
        injected: bool = False,
        word_vks: list[int] | None = None,
        word_uppers: list[bool] | None = None,
        focus_ctx: FocusContext = None,
    ) -> bool:
        """Обработать событие клавиатуры (вызывается из колбэка хука).

        word_uppers — посимвольный регистр слова (Shift/Caps, длина =
        len(word_vks)): автозамена и Pause восстанавливают регистр
        набранного слова на замене, а не печатают всё строчными (#42).

        Возврат True — событие проглотить: пробел, запустивший автозамену,
        не доходит до приложения, завершающий пробел печатается вместе
        с заменой (нет гонки «исходный пробел vs Backspace»).

        focus_ctx — контекст фокуса на keydown (None на keyup): смена
        поля/прыжок каретки кликом сбрасывает «последнее слово» —
        Pause/Ctrl+Pause не должны стирать слово, набранное в другом
        месте (Outlook 2016: поля «Кому»/«Тема»/тело письма, #38)."""
        if injected:
            return False
        # keydown — «живой ввод»: отпускание (keyup) пробела — пара к
        # нажатию, запустившему автозамену, и отменой не считается
        if kind == "down":
            self._input_seq += 1
            if self._focus.note(focus_ctx):
                self._reset_last_word()
        # в приложениях-исключениях никаких вмешательств:
        # события идут в матчер (состояние не ломаем), но действия подавляем
        app_excluded = self._app_excluded()
        # слово завершилось: запомнить ДО хоткеев — Pause несёт свежее слово
        if kind == "down" and word_vks:
            self._last_word_vks = list(word_vks)
            self._last_word_uppers = list(word_uppers) if word_uppers else None
            self._last_word_spaced = vk == VK_SPACE

        swallow = False
        if (
            self.settings.autoreplace_enabled
            and not app_excluded
            and not self._ui_busy
            and kind == "down"
            and vk == VK_SPACE
            and word_vks
        ):
            swallow = self._autoreplace_word(word_vks, word_uppers)
        # AI-автозамена по пробелу (галочка «AI-автозамена слова»): работает
        # когда локальная автозамена не сработала и слово неизвестно словарю;
        # пробел не проглатывается — LLM стирает слово вместе с ним в фоне
        if (
            not swallow
            and not app_excluded
            and not self._ui_busy
            and kind == "down"
            and vk == VK_SPACE
            and word_vks
            and self.settings.ai.autoreplace_llm
        ):
            self._maybe_ai_autoreplace(word_vks, word_uppers)

        action = self._matcher.on_key(kind, vk)
        if action and not app_excluded and not self._ui_busy:
            self._fire_action(action)
        return swallow

    # --- действия ---

    # --- меню по правой кнопке мыши ---

    def right_click_hook_state(self) -> tuple[bool, str]:
        """Нужен ли WH_MOUSE_LL сейчас: (ставить?, причина).

        Хук мыши стоит на пути каждого события мыши системы (в том
        числе движений, инжектированных Dameware/RDP): при выключенном
        меню ПКМ он не нужен вовсе — раньше ставился всегда, и каждое
        движение мыши шло в Python-колбэк, подтормаживая курсор в
        удалённых сессиях (#39). Ставится только при включённой смене
        языка текста (translate.enabled) и режиме ПКМ; в RDP-сессии
        снимается галочкой right_click_remote_off (по умолчанию вкл).

        Причины: "" — ставить; "menu_off" — меню ПКМ выключено;
        "remote" — RDP-сессия. Вызывается из GUI при старте, после
        настроек и в периодической сверке.
        """
        if not (
            self.settings.translate.enabled
            and self.settings.translate.right_click != "off"
        ):
            return False, "menu_off"
        if self.settings.translate.right_click_remote_off:
            try:
                from pswitcher.win.remote_session import is_remote_session
            except Exception:  # pragma: no cover — нестандартные сборки
                return True, ""
            if is_remote_session():
                return False, "remote"
        return True, ""

    def should_take_right_click(self, ctrl_held: bool) -> bool:
        """Решение для mouse-хука: перехватить правый клик (True).

        Вызывается синхронно в потоке хука — только чтение настроек
        из памяти, никакого GUI и сети. Условия: смена языка текста
        через LLM включена галочкой, режим ПКМ разрешает («любая ПКМ»
        или Ctrl+ПКМ при зажатом Ctrl), AI-подключение настроено
        и разрешено сетевой политикой, автозамена-UI не занят модальным
        окном, активное окно не приложение-исключение.

        Правый клик не перехватывается, пока буфер держит невосстановимое
        содержимое — скопированные файлы (CF_HDROP): перехват запускал бы
        пробу выделения (EmptyClipboard + Ctrl+C), уничтожающую файлы, и
        переотправку клика синтетикой — копирование/вставка файлов в
        Проводнике ломались (#37). Проверка — одно открытие буфера без
        ретраев (микросекунды); занятый буфер читается как «не трогать».
        """
        if not self.settings.translate.enabled:
            return False
        mode = self.settings.translate.right_click
        if mode == "off":
            return False
        if mode == "ctrl_right" and not ctrl_held:
            return False
        if self._ai_corrector is None or not self._ai_allowed():
            return False
        if self._ui_busy or self._app_excluded():
            return False
        return not self._clipboard_foreign_content()

    def _clipboard_foreign_content(self) -> bool:
        """Буфер держит форматы вне текста/картинки (файлы и пр.)?

        Не-Windows и любая ошибка — False: решение не блокируется, проба
        выделения всё равно отступит сама (clipboard.snapshot/restorable).
        """
        try:
            from pswitcher.win.clipboard import foreign_content_present

            return foreign_content_present()
        except Exception:
            return False

    def copy_selection_text(self) -> str | None:
        """Прочитать выделение (Ctrl+C; буфер восстанавливается).

        Публичный вход для меню перевода по ПКМ: проверка выделения
        до показа меню. Может занять ~300 мс — вызывать в фоне.
        """
        try:
            return self._ports.copy_selection()
        except RuntimeError:
            return None

    def _current_layout(self) -> Language | None:
        try:
            return self._ports.get_current_layout()
        except RuntimeError:
            return None

    def _autoreplace_word(self, word_vks: list[int], uppers: list[bool] | None) -> bool:
        """Заменить слово по пробелу-инициатору; True — пробел проглотить.

        Решение принимается здесь, в потоке LL-хука (словари,
        микросекунды), а сама замена выполняется в фоновом потоке
        (_execute_autoreplace): SendInput из колбэка LL-хука блокирует
        ввод всей системы на время замены, а при заменах подряд
        (заменили слово — тут же печатаем следующее в обратную сторону)
        приводит к зависанию редактора и тихому снятию хука системой по
        таймаутам LowLevelHooksTimeout. Пробел, запустивший замену, не
        отдаётся приложению (хук его съедает по возврату True):
        стираем ровно слово, печатаем замену с завершающим пробелом.
        Гонка «исходный пробел vs инжектированные Backspace» исчезает —
        пробел приходит только от нас, ровно один.

        uppers — регистр каждой буквы слова (Shift/Caps из хука): без
        него замена печаталась строчными буквами, стирая заглавные (#42).
        """
        assert self._autoreplace is not None
        lang = self._current_layout()
        if lang is None:
            return False
        result = self._autoreplace.evaluate(word_vks, lang, uppers=uppers)
        if result.action == "none" or result.replacement is None:
            return False
        # стереть только слово (пробел-инициатор проглочен),
        # напечатать замену и пробел — в фоне, не блокируя ввод
        typed_len = len(result.typed)
        text = result.replacement + " "
        target = result.target_lang if result.action == "convert" else None
        # контекст фокуса берётся здесь, в потоке хука: замена идёт
        # в фоне, и перед стиранием win-слой сверит фокус с ним —
        # клик между пробелом и исполнением отменяет стирание (#38)
        focus = self._ports.get_focus_context()
        # в редакторе после замены не то, что было в буфере: последующее
        # Pause/Ctrl+Pause обязаны видеть реальное содержимое, иначе
        # стирали неверное число символов по устаревшему слову
        self._reset_last_word()
        self._run_async(
            lambda: self._execute_autoreplace(typed_len, text, target, focus)
        )
        # пробел всё равно проглочен — True
        return True

    def _execute_autoreplace(
        self,
        char_count: int,
        text: str,
        target: Language | None,
        expected_focus: FocusContext = None,
    ) -> None:
        """Фоновое исполнение автозамены: SendInput вне потока хука.

        Раскладка переключается после замены: раскладку надо поменять к
        моменту следующего слова пользователя, а текст замены
        печатается через KEYEVENTF_UNICODE и от раскладки не зависит.
        expected_focus — контекст фокуса на момент пробела: если
        пользователь кликнул в другое место до стирания, замена
        отменяется в win-слое, слово остаётся как набрано (#38).
        """
        ok = self._ports.replace_word(char_count, text, expected_focus=expected_focus)
        if not ok:
            logger.debug("автозамена отменена пользователем (%d символов)", char_count)
            return
        if target is not None:
            self._ports.switch_layout(target)

    def set_active_ai_profile(self, name: str) -> None:
        """Быстрое переключение AI-профиля (из трея/хоткеем).

        Профиль применяется сразу и сохраняется в настройках.
        """
        if not any(p.name == name for p in self.settings.ai.profiles):
            logger.warning("AI-профиль не найден: %s", name)
            return
        self.settings.ai.active_profile = name
        if not self._ai_corrector_external:
            self._ai_corrector = self._make_ai_corrector()
        self._save_settings()
        logger.info("активен AI-профиль: %s", name)

    #: действия, которые не должны блокировать поток LL-хука: захват
    #: выделенного через Ctrl+C (~300 мс) и сетевые запросы — Windows
    #: снимает LL-хук при превышении LowLevelHooksTimeout (хоткеи
    #: перестают работать до перезапуска приложения)
    _ASYNC_ACTIONS = frozenset(
        {
            "ai_correct",
            "check_spelling",
            "translate_selection",
            "convert_selection",
            "check_typos",
            "ai_convert_last_word",
            # Pause: ручная конвертация тоже печатает через SendInput —
            # в потоке хука это тот же источник зависания ввода
            "convert_last_word",
        }
    )

    def _fire_action(self, action: str) -> None:
        if action in self._ASYNC_ACTIONS:
            self._run_async(lambda: self._fire_action_sync(action))
            return
        self._fire_action_sync(action)

    def _run_async(self, job: Callable[[], None]) -> None:
        """Сетевое действие вне потока хука (порт подменяется в тестах)."""
        runner = self._ports.run_async
        if runner is not None:
            runner(job)
        else:
            # консольный режим / тесты без порта: отдельный поток-демон
            threading.Thread(target=job, daemon=True).start()

    def _fire_action_sync(self, action: str) -> None:
        template_name = parse_template_action(action)
        if template_name is not None:
            self.insert_template(template_name)
            return
        if action == "toggle_autoreplace":
            self.toggle_autoreplace()
        elif action == "convert_last_word":
            self.convert_last_word()
        elif action == "convert_selection":
            self.convert_selection()
        elif action == "switch_layout":
            self.switch_layout()
        elif action == "check_spelling":
            self.check_spelling_online()
        elif action == "check_typos":
            self.check_typos_offline()
        elif action == "ai_correct":
            self.ai_correct()
        elif action == "translate_selection":
            self.translate_selection(_async=False)
        elif action == "ai_convert_last_word":
            self.ai_convert_last_word(_async=False)
        elif action == "clipboard_window":
            if self._ports.show_clipboard is not None:
                self._ports.show_clipboard()
        else:
            logger.warning("неизвестное действие хоткея: %s", action)

    def toggle_autoreplace(self) -> None:
        """Вкл/выкл автопереключения.

        Состояние сохраняется в config.json: переключение из трея,
        хоткеем Ctrl+Alt+Insert или веб-консолью переживает перезапуск —
        раньше «включилась автозамена по пробелу при отключенной
        галочке» после рестарта (#43).
        """
        self.settings.autoreplace_enabled = not self.settings.autoreplace_enabled
        if self._autoreplace is not None:
            self._autoreplace.enabled = self.settings.autoreplace_enabled
        self._save_settings()
        state = "включено" if self.settings.autoreplace_enabled else "выключено"
        logger.info("автопереключение %s", state)
        if self._ports.on_state_changed is not None:
            self._ports.on_state_changed()

    def toggle_ai_autoreplace(self) -> None:
        """Вкл/выкл автоматической проверки орфографии (AI-автозамена слова).

        Пункт меню трея (#44): быстрое отключение авто-правки через LLM
        без окна настроек; состояние сохраняется в config.json и
        переживает перезапуск.
        """
        self.settings.ai.autoreplace_llm = not self.settings.ai.autoreplace_llm
        self._save_settings()
        state = "включена" if self.settings.ai.autoreplace_llm else "выключена"
        logger.info("автоматическая проверка орфографии (AI-автозамена) %s", state)
        if self._ports.on_state_changed is not None:
            self._ports.on_state_changed()

    def convert_last_word(self) -> None:
        """Pause: конвертировать последнее слово в другой раскладке.

        После успешной замены раскладка ОС переключается на язык
        замены: печатание идёт через KEYEVENTF_UNICODE (раскладка не
        влияет), но следующее слово пользователь набирает уже в другом
        языке — раскладка должна совпадать с заменой, как после
        автозамены по пробелу.
        """
        if not self._last_word_vks:
            logger.debug("convert_last_word: нет слова для конвертации")
            return
        lang = self._current_layout()
        if lang is None:
            return
        word = vks_to_word(self._last_word_vks, lang, uppers=self._last_word_uppers)
        if not word:
            return
        converted = apply_case_from_source(word, layout_convert_auto(word))
        if converted == word:
            logger.debug("convert_last_word: слово не меняется (%d букв)", len(word))
            return
        # фокус сверяется перед стиранием: клик между хоткеем и задачей
        # (даже в очередь run_async) не должен стирать слово в новом месте
        focus = self._ports.get_focus_context()
        if self._last_word_spaced:
            # стереть слово и пробел, напечатать замену и пробел
            ok = self._ports.replace_word(
                len(word) + 1, converted + " ", expected_focus=focus
            )
        else:
            ok = self._ports.replace_word(
                len(word), converted, expected_focus=focus
            )
        self._reset_last_word()
        if ok:
            self._switch_layout_for_text(converted, lang)

    def convert_selection(self) -> None:
        """Shift+Pause: конвертировать выделение (повтор — вернуть обратно).

        Выделения нет — конвертируется последнее набранное слово
        (как Pause): буфер после Ctrl+C пуст, слово точно только что
        набрано. Действие выполняется через run_async: захват выделения
        занимает до 300 мс — дольше нельзя в потоке LL-хука.
        После успешной вставки раскладка ОС переключается на язык
        замены (см. _switch_layout_for_text).
        """
        try:
            text = self._ports.copy_selection()
        except RuntimeError:
            logger.debug("convert_selection: платформа не поддерживается")
            return
        if not text:
            logger.debug("convert_selection: выделения нет — конвертация последнего слова")
            self._toggler.reset()
            self.convert_last_word()
            return
        converted = self._toggler.convert(text, layout_convert_auto(text))
        if converted == text:
            return
        if self._ports.paste_text(converted):
            self._switch_layout_for_text(converted, self._current_layout())

    def _switch_layout_for_text(self, text: str, current: Language | None) -> None:
        """Сменить раскладку ОС под язык заменённого текста (после замены).

        Ручная замена печатает текст через KEYEVENTF_UNICODE — раскладка
        на сам печатаемый текст не влияет, но продолжать набор человек
        будет в языке замены: раскладка ОС переключается следом
        ("смена раскладки в соответствии с заменой"). Смена выполняется
        только ПОСЛЕ успешной замены: до неё переворот раскладки в
        середине слова порождал «нераспознанные» слова (#36), а при
        отмене замены (уход фокуса, сбой буфера) текст остаётся как
        был — раскладку трогать нельзя.
        """
        target = detect_language(text)
        if target == current:
            return
        logger.info("раскладка переключена под замену: %s", target)
        self._ports.switch_layout(target)

    # --- AI-автозамена слова через LLM (раскладка + опечатки) ---

    def ai_convert_last_word(self, *, _async: bool = True) -> None:
        """Ctrl+Pause: исправить последнее слово через LLM.

        Локальная конвертация (Pause) опирается на словари; LLM достаёт
        то, чего в словарях нет: имена, редкие слова, опечатки. Замена
        печатается вместо слова, раскладка ОС переключается на язык
        результата. Сетевой запрос идёт через run_async — не в потоке хука.
        """
        if _async:
            self._run_async(lambda: self.ai_convert_last_word(_async=False))
            return
        if not self._last_word_vks:
            logger.debug("ai_convert_last_word: нет слова для исправления")
            return
        if self._ai_corrector is None:
            logger.debug("ai_convert_last_word: AI не настроен")
            return
        if not self._ai_allowed():
            return
        lang = self._current_layout()
        if lang is None:
            return
        typed = vks_to_word(self._last_word_vks, lang, uppers=self._last_word_uppers)
        if not typed:
            return
        # фокус до сетевого запроса: клик во время ответа LLM (до 30 с)
        # не должен превращаться в стирание в новом месте (#38)
        focus = self._ports.get_focus_context()
        fixed = self._ai_fix_word(typed)
        if fixed is None:
            return
        target = detect_language(fixed)
        if target != lang:
            self._ports.switch_layout(target)
        if self._last_word_spaced:
            self._ports.replace_word(
                len(typed) + 1, fixed + " ", expected_focus=focus
            )
        else:
            self._ports.replace_word(len(typed), fixed, expected_focus=focus)
        self._reset_last_word()
        logger.info("AI-исправление последнего слова выполнено")

    def _maybe_ai_autoreplace(self, word_vks: list[int], uppers: list[bool] | None) -> None:
        """Автозамена слова через LLM по пробелу (галочка «AI-автозамена»).

        Слово неизвестно словарю текущего языка (возможна неверная
        раскладка или опечатка) — LLM предлагает исправление в фоне.
        Обычные слова не отправляются: лишние запросы и приватность.

        Single-flight: параллельная LLM-задача одна; слова, пришедшие
        во время её выполнения, вытесняют друг друга (выполняется
        последнее) — поток на каждое неизвестное слово устраивал
        наводнение фоновых запросов по 30 с и душил поток хука (#36).
        """
        assert self._detector is not None
        if self._ai_corrector is None or not self._ai_allowed():
            return
        if time.monotonic() < self._ai_fail_until:
            return  # пауза после сбоя: не дёргаем LLM на каждом пробеле
        lang = self._current_layout()
        if lang is None:
            return
        typed = vks_to_word(word_vks, lang, uppers=uppers)
        if not typed or len(typed) < max(3, self.settings.min_word_len):
            return
        if self._detector.has_word(typed.lower(), lang):
            return
        seq = self._input_seq
        logger.debug("AI-автозамена: слово неизвестно словарю (%d букв)", len(typed))
        with self._ai_request_lock:
            if self._ai_job_in_flight:
                # последняя просьба вытесняет предыдущую: слово и так
                # набрано позже, ответ на старое уже никому не нужен
                self._ai_pending = (typed, lang, seq)
                return
            self._ai_job_in_flight = True
        try:
            self._run_async(lambda: self._ai_autoreplace_job(typed, lang, seq))
        except Exception:
            # порт сломан: разблокировать очередь, не хороня фичу навсегда
            logger.exception("run_async не смог запустить AI-автозамену")
            with self._ai_request_lock:
                self._ai_job_in_flight = False

    #: пауза AI-автозамены после сбоя LLM (сервер недоступен/таймаут):
    #: без неё каждый пробел над неизвестным словом плодил doomed-запрос
    _AI_FAIL_BACKOFF_S: float = 60.0

    def _note_ai_failure(self, detail: str) -> None:
        """Зафиксировать сбой LLM: пауза перед следующей попыткой."""
        self._ai_fail_until = time.monotonic() + self._AI_FAIL_BACKOFF_S
        logger.warning(
            "AI-автозамена приостановлена на %.0f с (сбой запроса: %s)",
            self._AI_FAIL_BACKOFF_S,
            detail,
        )

    def _drain_ai_request(self) -> tuple[str, Language, int] | None:
        """Забрать следующее слово из почтового ящика.

        Пусто — атомарно освободить single-flight слот: между чтением
        ящика и финалом не остаётся окна «задача уже не работает, но
        флаг занят — новый запрос ляжет в ящик навсегда».
        """
        with self._ai_request_lock:
            item = self._ai_pending
            self._ai_pending = None
            if item is None:
                self._ai_job_in_flight = False
            return item

    def _ai_autoreplace_job(self, typed: str, lang: Language, seq: int) -> None:
        """Фоновая замена слова через LLM (single-flight, latest-wins).

        Слово и пробел уже у приложения: стираются оба, печатается
        исправление с пробелом. Пользователь продолжил печатать во
        время запроса (seq изменился) — замена отменяется. Задача
        дочитывает слова, накопившиеся пока она работала (почтовый
        ящик), поэтому поток на каждое слово не нужен.
        """
        try:
            while True:
                if seq != self._input_seq:
                    logger.info(
                        "AI-автозамена отменена: пользователь продолжил печатать"
                    )
                else:
                    # фокус до сетевого запроса: клик во время ответа LLM
                    # отменяет стирание в win-слое (проверка перед Backspace)
                    focus = self._ports.get_focus_context()
                    fixed = self._ai_fix_word(
                        typed, on_error=self._note_ai_failure
                    )
                    if fixed is not None and seq == self._input_seq:
                        ok = self._ports.replace_word(
                            len(typed) + 1, fixed + " ", expected_focus=focus
                        )
                        if ok:
                            self._reset_last_word()
                            # раскладка — только после успешной замены:
                            # смена до неё переворачивала ввод посреди
                            # слова и порождала «нераспознанные» слова (#36)
                            target = detect_language(fixed)
                            if target != lang:
                                self._ports.switch_layout(target)
                            logger.info("AI-автозамена: слово исправлено через LLM")
                nxt = self._drain_ai_request()
                if nxt is None:
                    return
                typed, lang, seq = nxt
        except Exception:
            logger.exception("AI-автозамена: сбой фоновой задачи")
            with self._ai_request_lock:
                self._ai_job_in_flight = False
                self._ai_pending = None

    def _ai_fix_word(
        self, typed: str, *, on_error: Callable[[str], None] | None = None
    ) -> str | None:
        """Исправить слово через LLM (раскладка + опечатки).

        None — менять нечего или ответ не похож на правку: пустой,
        многострочный, совпадает с исходником (регистронезависимо) или
        аномально длинный (защита от бреда). on_error вызывается при
        сбое запроса: автозамена по пробелу включает паузу-предохранитель,
        хоткей Ctrl+Pause — нет (пользователь сам решает, когда звать).
        """
        if self._ai_corrector is None:
            return None
        try:
            answer, model = self._ai_corrector.ask(
                AI_FIX_SYSTEM_PROMPT,
                f"Исправь и верни только результат:\n{typed}",
            )
        except AICorrectionError as exc:
            logger.warning("AI-автозамена не удалась: %s", exc)
            if on_error is not None:
                on_error(str(exc))
            return None
        fixed = clean_model_text(answer) or answer.strip()
        if not fixed or "\n" in fixed or "\r" in fixed:
            logger.warning(
                "AI-автозамена: ответ модели %s не слово (%r)", model, answer[:60]
            )
            return None
        if fixed.lower() == typed.lower():
            return None
        if len(fixed) > len(typed) * 3 + 8:
            logger.warning("AI-автозамена: ответ модели %s слишком длинный, пропущен", model)
            return None
        # регистр замены = регистр набранного слова: LLM отвечает в своём
        # регистре, а пользователь набирал свой — заглавные не должны
        # теряться и здесь (#42)
        return apply_case_from_source(typed, fixed)

    def switch_layout(self) -> None:
        """Правый Ctrl: EN <-> RU."""
        current = self._current_layout()
        if current is None:
            logger.debug("switch_layout: раскладка активного окна неизвестна")
            return
        target: Language = "ru" if current == "en" else "en"
        self._ports.switch_layout(target)

    def check_spelling_online(self) -> None:
        """Ctrl+Alt+L: онлайн-проверка выделенного текста.

        Первая подсказка каждого замечания применяется автоматически,
        межалфавитные замены сервис отфильтровал ранее. Запрос уходит
        только по горячей клавише.
        """
        if self._spellchecker is None:
            logger.debug("check_spelling: сервис проверки не настроен")
            return
        if not self._net_policy.guard(self.spellcheck_url(), what="Онлайн-проверка"):
            return
        try:
            text = self._ports.copy_selection()
        except RuntimeError:
            logger.debug("check_spelling: платформа не поддерживается")
            return
        if not text:
            logger.debug("check_spelling: выделения нет")
            return
        lang = self._spell_language(text)
        try:
            result = self._spellchecker.check(text, lang)
        except SpellcheckError as exc:
            logger.warning("онлайн-проверка не удалась: %s", exc)
            return
        corrected = result.corrected_text()
        if corrected == text:
            logger.debug("онлайн-проверка: ошибок не найдено")
            return
        self._ports.paste_text(corrected)

    def _spell_language(self, text: str) -> Language:
        """Язык проверки: из настроек или по буквам."""
        configured = self.settings.spellcheck.language
        if configured in ("ru", "en"):
            return configured  # type: ignore[return-value]
        return detect_language(text)

    def spellcheck_url(self) -> str:
        """URL активного сервиса онлайн-проверки (для сетевой политики и UI)."""
        if self.settings.spellcheck.service == "languagetool":
            return self.settings.spellcheck.languagetool_url
        return DEFAULT_YANDEX_URL  # Яндекс Спеллер — всегда сторонний

    def _ai_allowed(self) -> bool:
        """Запросы к активному AI-профилю разрешены сетевой политикой."""
        if self._ai_corrector is None:
            return False
        if not self._net_policy.local_network_only:
            return True
        # адрес профиля нужен только в ограничивающем режиме;
        # корректоры без profile (подмены в тестах) блокируются как внешние
        base_url = getattr(getattr(self._ai_corrector, "profile", None), "base_url", "")
        return self._net_policy.guard(str(base_url), what="LLM-запрос")

    def ai_correct(self) -> None:
        """Ctrl+Shift+F: AI-коррекция выделенного (или последнего слова).

        Жёсткий промпт допускает только орфографию/пунктуацию/явную
        грамматику; правки проходят через окно подтверждения (без
        подтверждения текст не меняется); без UI правки применяются
        сразу, предупреждение о слишком многих правках — в лог.
        """
        if self._ai_corrector is None:
            logger.debug("ai_correct: AI не настроен")
            return
        if not self._ai_allowed():
            return
        try:
            text = self._ports.copy_selection()
        except RuntimeError:
            text = None
        if not text:
            # выделения нет — проверяем последнее слово
            text = self._last_word()
        if not text:
            logger.debug("ai_correct: текста нет")
            return
        try:
            correction = self._ai_corrector.check(text)
        except AICorrectionError as exc:
            logger.warning("AI-коррекция не удалась: %s", exc)
            return
        if correction.corrected == text:
            logger.debug("ai_correct: правок нет")
            return
        if correction.too_many_edits:
            logger.warning("AI: слишком много правок (%d)", len(correction.edits()))
        if self._ports.show_confirmation is not None:
            self._ports.show_confirmation(
                text, correction.edits(), correction.too_many_edits
            )
            return
        self._ports.paste_text(correction.corrected)

    def translate_selection(
        self, target: str | None = None, *, _async: bool = True
    ) -> None:
        """Смена языка текста через LLM: перевод выделенного (Ctrl+Alt+T, меню, ПКМ).

        Включается галочкой «смена языка текста через LLM» в настройках
        (translate.enabled); при выключенной галочке — тихий выход.

        Направление: аргумент target (en/ru/auto — пункты меню перевода)
        или настройка translate.target_lang; «auto» — противоположный
        исходному. Без выделения переводится последнее набранное слово.
        Перевод вставляется вместо выделенного текста.

        _async=False вызывает сетевой запрос синхронно (прямой вызов из
        фонового потока меню); хоткей и tray идут через run_async.
        """
        if _async:
            self._run_async(lambda: self.translate_selection(target, _async=False))
            return
        if not self.settings.translate.enabled:
            logger.debug("translate_selection: смена языка текста выключена")
            return
        if self._ai_corrector is None:
            logger.debug("translate_selection: AI не настроен")
            return
        if not self._ai_allowed():
            return
        try:
            text = self._ports.copy_selection()
        except RuntimeError:
            text = None
        if not text:
            text = self._last_word()
        if not text:
            logger.debug("translate_selection: текста нет")
            return
        translator = AITranslator(self._ai_corrector)
        direction = target if target in ("en", "ru", "auto") else (
            self.settings.translate.target_lang
        )
        try:
            result = translator.translate(text, direction)
        except AICorrectionError as exc:
            logger.warning("перевод не удался: %s", exc)
            return
        if not result.translated.strip():
            logger.debug("translate_selection: пустой перевод")
            return
        self._ports.paste_text(result.translated)
        logger.info(
            "перевод выполнен (%s -> %s, модель %s)",
            result.source_lang,
            result.target_lang,
            result.model,
        )

    # --- пользовательский словарь (отбор слов через LLM) ---

    def _user_dict_dir(self) -> Path:
        """Каталог пользовательских словарей: из настроек или по умолчанию."""
        if self.settings.dict_dir:
            return Path(self.settings.dict_dir)
        return default_dict_dir(self.settings_path)

    def add_word_to_dictionary(self, word: str, lang: str = "auto") -> WordAddResult:
        """Добавить слово в пользовательский словарь (отбор через LLM).

        LLM решает, настоящее ли это слово и к какому языку относится;
        подтверждённое слово попадает в en.txt/ru.txt каталога словарей,
        ядро пересобирается (детектор сразу знает слово), настройки
        сохраняются. Блокируется на запрос к LLM — вызывать из
        фонового потока UI.
        """
        word = normalize_word(word)
        if not word:
            return WordAddResult(ok=False, detail="пустое слово")
        assert self._detector is not None
        known = [
            lang_code
            for lang_code in ("ru", "en")
            if self._detector.has_word(word, lang_code)
        ]
        if known:
            return WordAddResult(
                ok=True,
                word=word,
                lang=known[0],
                detail="слово уже в словаре",
            )
        if self._ai_corrector is None:
            return WordAddResult(
                ok=False,
                word=word,
                detail="LLM не настроен (добавьте AI-подключение в настройках)",
            )
        if not self._ai_allowed():
            return WordAddResult(
                ok=False,
                word=word,
                detail=(
                    "запрос к LLM заблокирован режимом "
                    "«только внутренняя сеть»"
                ),
            )
        try:
            judgment = AIWordJudge(self._ai_corrector).judge(word, lang)
        except AICorrectionError as exc:
            return WordAddResult(ok=False, word=word, detail=f"LLM не ответил: {exc}")
        if not judgment.ok:
            return WordAddResult(
                ok=False,
                word=word,
                detail=judgment.reason or "LLM отклонил слово",
            )
        dict_dir = self._user_dict_dir()
        added = userdict.add_word(dict_dir, judgment.lang, judgment.word)
        if not added:
            return WordAddResult(
                ok=True,
                word=judgment.word,
                lang=judgment.lang,
                detail="уже есть в пользовательском словаре",
            )
        if self.settings.dict_dir != str(dict_dir):
            self.settings.dict_dir = str(dict_dir)
        self._rebuild_core()  # детектор подхватил новое слово
        self._save_settings()
        return WordAddResult(
            ok=True,
            word=judgment.word,
            lang=judgment.lang,
            detail="добавлено в словарь (LLM подтвердил)",
        )

    def check_typos_offline(self) -> None:
        """Офлайн-проверка выделенного текста по словарю (без интернета).

        Правки проходят через окно подтверждения: без подтверждения
        текст не меняется. В консольном режиме (окна нет) применяется
        лучший кандидат каждого слова.
        """
        if self._offline_corrector is None:
            logger.debug("check_typos: офлайн-корректор не готов")
            return
        try:
            text = self._ports.copy_selection()
        except RuntimeError:
            logger.debug("check_typos: платформа не поддерживается")
            return
        if not text:
            logger.debug("check_typos: выделения нет")
            return
        lang = detect_language(text)
        edits = self._offline_corrector.check_text(text, lang)
        if not edits:
            logger.debug("check_typos: опечаток не найдено")
            return
        fallback = self._offline_corrector.apply_text(text, edits)
        if self._ports.show_confirmation is not None:
            warning = len(edits) >= self.settings.ai.max_edits_warning
            self._ports.show_confirmation(text, edits, warning)
            return
        self._ports.paste_text(fallback)

    def _last_word(self) -> str | None:
        """Последнее набранное слово как текст (для fallback AI-проверки)."""
        if not self._last_word_vks:
            return None
        lang = self._current_layout()
        if lang is None:
            return None
        word = vks_to_word(self._last_word_vks, lang, uppers=self._last_word_uppers)
        return word or None

    # --- запуск хука ---

    def start(self) -> None:
        """Запустить хук клавиатуры (только Windows)."""
        if self._hook is not None and self._hook.is_running:
            return
        hook = KeyboardHook(
            on_event=lambda event, word, focus: self.handle_event(
                event.kind,
                event.vk,
                injected=event.injected,
                word_vks=word.vks if word else None,
                word_uppers=word.uppers if word else None,
                focus_ctx=focus,
            )
        )
        hook.start()
        self._hook = hook

    def stop(self) -> None:
        """Остановить хук."""
        if self._hook is not None:
            self._hook.stop()
            self._hook = None

    @property
    def is_running(self) -> bool:
        return self._hook is not None and self._hook.is_running


#: VK, завершающие слово (синхронизировано с _WORD_BREAKERS хука)
WORD_BREAKER_VKS = frozenset(
    {
        VK_SPACE,
        VK_PAUSE,
        KEY_NAMES["return"],
        KEY_NAMES["tab"],
        KEY_NAMES["escape"],
    }
)
