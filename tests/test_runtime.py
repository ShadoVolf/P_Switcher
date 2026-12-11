"""Тесты Runtime с фейковыми портами: хоткеи, автозамена, применение настроек."""

from __future__ import annotations

import dataclasses
from typing import Literal

import pytest

from pswitcher.core.hotkeys import KEY_NAMES
from pswitcher.core.settings import Settings
from pswitcher.runtime import Runtime, RuntimePorts


@dataclasses.dataclass
class FakePorts:
    layout: Literal["en", "ru"] = "en"
    foreground_process: str | None = None
    current_calls: list[str] = dataclasses.field(default_factory=list)
    switch_calls: list[str] = dataclasses.field(default_factory=list)
    replacements: list[tuple[int, str]] = dataclasses.field(default_factory=list)
    #: контекст фокуса, переданный каждой замене (expected_focus)
    replace_focus: list[object] = dataclasses.field(default_factory=list)
    #: контекст фокуса, который отдаёт порт get_focus_context
    focus_ctx: tuple[int, int, int, int] | None = None
    copied: list[str | None] = dataclasses.field(default_factory=list)
    pasted: list[str] = dataclasses.field(default_factory=list)
    state_notifications: int = 0
    #: окно подтверждения подключено (show_confirmation)
    use_confirmation: bool = False
    #: вызовы окна подтверждения: (исходный текст, правки, предупреждение)
    confirm_calls: list[tuple[str, list, bool]] = dataclasses.field(
        default_factory=list
    )

    def copy_selection_result(self) -> str | None:
        return self.copied[-1] if self.copied else None

    def to_ports(self) -> RuntimePorts:
        return RuntimePorts(
            switch_layout=self._switch,
            get_current_layout=lambda: self.layout,
            replace_word=self._replace,
            copy_selection=self._copy,
            paste_text=self._paste,
            on_state_changed=self._notify,
            get_foreground_process=lambda: self.foreground_process,
            get_focus_context=lambda: self.focus_ctx,
            show_confirmation=self._confirm if self.use_confirmation else None,
        )

    def _confirm(self, original: str, edits: list, warning: bool) -> None:
        self.confirm_calls.append((original, edits, warning))

    def _switch(self, lang: str) -> bool:
        self.switch_calls.append(lang)
        self.layout = lang  # type: ignore[assignment]
        return True

    def _replace(
        self, count: int, text: str, expected_focus: object = None
    ) -> bool:
        self.replacements.append((count, text))
        self.replace_focus.append(expected_focus)
        return True

    def _copy(self) -> str | None:
        return self.copied.pop(0) if self.copied else None

    def _paste(self, text: str) -> bool:
        self.pasted.append(text)
        return True

    def _notify(self) -> None:
        self.state_notifications += 1


def make_runtime(
    ports: FakePorts | None = None, settings: Settings | None = None
) -> tuple[Runtime, FakePorts]:
    fake = ports if ports is not None else FakePorts()
    return Runtime(settings or Settings(), ports=fake.to_ports()), fake


def make_sync_runtime(
    ports: FakePorts | None = None, settings: Settings | None = None
) -> tuple[Runtime, FakePorts]:
    """Runtime с синхронным run_async: async-действия выполняются сразу.

    Нужен для хоткеев, попавших в _ASYNC_ACTIONS (convert_selection и
    др.): в живом приложении они идут через run_async (фон), в тестах —
    выполняются в этом же потоке, чтобы не гонять daemon-потоки.
    """
    fake = ports if ports is not None else FakePorts()
    ports_obj = dataclasses.replace(
        fake.to_ports(), run_async=lambda job: job()
    )
    return Runtime(settings or manual_settings(), ports=ports_obj), fake


GHBDTN_VKS = [ord(c) for c in "GHBDTN"]


def manual_settings() -> Settings:
    """Настройки с выключенной автозаменой (ручная конвертация Pause)."""
    s = Settings()
    s.autoreplace_enabled = False
    return s


class TestHotkeyActions:
    def test_pause_converts_last_word(self) -> None:
        runtime, fake = make_sync_runtime(settings=manual_settings())
        # слово набрано и завершено пробелом
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["pause"])
        # стёрто 7 (слово+пробел), напечатано «привет »
        assert fake.replacements == [(7, "привет ")]

    def test_pause_without_space(self) -> None:
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        # слово не завершено пробелом: стереть только слово
        assert fake.replacements == [(6, "привет")]

    def test_pause_no_word_noop(self) -> None:
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []

    def test_shift_pause_converts_selection_and_back(self) -> None:
        ports = FakePorts()
        runtime, _ = make_sync_runtime(ports=ports)
        ports.copied = ["ghbdtn", "привет"]
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert ports.pasted == ["привет"]
        # повторное нажатие — возврат исходного
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert ports.pasted == ["привет", "ghbdtn"]

    def test_shift_pause_no_selection_noop(self) -> None:
        # слова не было: fallback на последнее слово не срабатывает
        runtime, fake = make_sync_runtime()
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.pasted == []
        assert fake.replacements == []

    def test_shift_pause_no_selection_falls_back_to_last_word(self) -> None:
        """Выделения нет — конвертируется последнее набранное слово.

        Практический сценарий «не работает замена по Shift+Pause»:
        Ctrl+C вернул пустой буфер, а слово только что набрано.
        """
        runtime, fake = make_sync_runtime()
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет")]

    def test_convert_selection_is_async_action(self) -> None:
        """Shift+Pause не блокирует поток LL-хука (Ctrl+C до 300 мс)."""
        assert "convert_selection" in Runtime._ASYNC_ACTIONS
        assert "check_typos" in Runtime._ASYNC_ACTIONS
        assert "ai_convert_last_word" in Runtime._ASYNC_ACTIONS
        # Pause: SendInput в потоке хука замораживает ввод системы
        assert "convert_last_word" in Runtime._ASYNC_ACTIONS

    def test_rcontrol_switches_layout(self) -> None:
        ports = FakePorts(layout="en")
        runtime = Runtime(Settings(), ports=ports.to_ports())
        runtime.handle_event("down", KEY_NAMES["rcontrol"])
        runtime.handle_event("up", KEY_NAMES["rcontrol"])
        assert ports.switch_calls == ["ru"]

    def test_ctrl_alt_insert_toggles_autoreplace(self) -> None:
        runtime, fake = make_runtime()
        assert runtime.settings.autoreplace_enabled
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["insert"])
        assert not runtime.settings.autoreplace_enabled
        assert fake.state_notifications == 1
        runtime.handle_event("down", KEY_NAMES["insert"])
        runtime.handle_event("up", KEY_NAMES["lctrl"])
        runtime.handle_event("up", KEY_NAMES["lalt"])
        assert runtime.settings.autoreplace_enabled
        assert fake.state_notifications == 2

    def test_toggle_ai_autoreplace(self) -> None:
        """Переключатель авто-проверки орфографии (#44): флаг, уведомление, сохранение."""
        runtime, fake = make_runtime()
        assert not runtime.settings.ai.autoreplace_llm  # по умолчанию выключена
        runtime.toggle_ai_autoreplace()
        assert runtime.settings.ai.autoreplace_llm
        assert fake.state_notifications == 1
        runtime.toggle_ai_autoreplace()
        assert not runtime.settings.ai.autoreplace_llm
        assert fake.state_notifications == 2

    def test_toggle_ai_autoreplace_saves_config(self, tmp_path) -> None:
        runtime, _fake = make_runtime()
        path = tmp_path / "config.json"
        runtime.settings.save(path)
        runtime.settings_path = path
        runtime.toggle_ai_autoreplace()
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["ai"]["autoreplace_llm"] is True

    def test_toggle_autoreplace_saves_config(self, tmp_path) -> None:
        """Переключение автозамены доходит до config.json (#43).

        Раньше переключение из трея/хоткеем меняло только память: после
        перезапуска автозамена «включалась сама» при отключенной галочке.
        """
        runtime, _fake = make_runtime()
        path = tmp_path / "config.json"
        runtime.settings.save(path)
        runtime.settings_path = path
        runtime.toggle_autoreplace()
        assert not runtime.settings.autoreplace_enabled
        # перезапуск: загрузка с диска — состояние переживает рестарт
        loaded = Settings.load(path)
        assert loaded.autoreplace_enabled is False
        runtime.toggle_autoreplace()
        assert Settings.load(path).autoreplace_enabled is True

    def test_save_failure_is_not_fatal(self, tmp_path) -> None:
        """Недоступный файл настроек не роняет переключение (#43).

        settings_path указывает в «файл вместо каталога»: запись
        невозможна, переключение в памяти всё равно выполняется.
        """
        runtime, _fake = make_runtime()
        locked = tmp_path / "locked"
        locked.write_text("", encoding="utf-8")  # файл, а не каталог
        runtime.settings_path = locked / "config.json"
        runtime.toggle_autoreplace()  # OSError пойман: только предупреждение
        assert not runtime.settings.autoreplace_enabled


class TestManualConvertSwitchesLayout:
    """Ручная замена переключает раскладку ОС в соответствии с заменой.

    Автозамена по пробелу и AI-исправление уже переключали раскладку;
    ручная конвертация (Pause, Shift+Pause) — нет: замена печатается
    Unicode-событиями, а раскладка ОС оставалась прежней, и следующее
    слово пользователь набирал в старой раскладке.
    """

    def test_pause_switches_layout_to_converted_language(self) -> None:
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет")]
        # раскладка была en, замена «привет» — переключение на ru
        assert fake.switch_calls == ["ru"]
        assert fake.layout == "ru"

    def test_pause_from_ru_switches_back_to_en(self) -> None:
        ports = FakePorts(layout="ru")
        runtime, fake = make_sync_runtime(ports=ports, settings=manual_settings())
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        # в ru-раскладке те же клавиши дают «привет», замена «ghbdtn»
        assert fake.replacements == [(6, "ghbdtn")]
        assert fake.switch_calls == ["en"]

    def test_pause_no_switch_when_word_not_replaced(self) -> None:
        """Замена отменена (уход фокуса) — раскладка не трогается."""
        fake = FakePorts()
        ports_obj = dataclasses.replace(
            fake.to_ports(),
            run_async=lambda job: job(),
            replace_word=lambda count, text, expected_focus=None: False,
        )
        runtime = Runtime(manual_settings(), ports=ports_obj)
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []
        assert fake.switch_calls == []

    def test_shift_pause_switches_layout_and_back(self) -> None:
        ports = FakePorts()
        runtime, fake = make_sync_runtime(ports=ports)
        ports.copied = ["ghbdtn", "привет"]
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert ports.pasted == ["привет"]
        assert fake.switch_calls == ["ru"]
        # возврат исходного — раскладка возвращается тоже
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert ports.pasted == ["привет", "ghbdtn"]
        assert fake.switch_calls == ["ru", "en"]

    def test_shift_pause_no_switch_when_paste_failed(self) -> None:
        fake = FakePorts()
        ports_obj = dataclasses.replace(
            fake.to_ports(),
            run_async=lambda job: job(),
            paste_text=lambda text: False,
        )
        ports = FakePorts()
        ports.copied = ["ghbdtn"]
        runtime = Runtime(Settings(), ports=ports_obj)
        runtime._ports = dataclasses.replace(runtime._ports, copy_selection=ports._copy)
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.switch_calls == []


class TestAutoreplace:
    def test_space_triggers_convert(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        swallow = runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=GHBDTN_VKS
        )
        # пробел-инициатор проглочен: стёрто только слово (6),
        # напечатано «привет » — завершающий пробел приходит от нас
        assert fake.replacements == [(6, "привет ")]
        assert fake.switch_calls == ["ru"]
        assert swallow is True

    def test_space_preserves_title_case(self) -> None:
        """«Привет» (Shift на первой букве) заменяется на «Привет», не «привет».

        Раньше uppers терялись по пути хук -> runtime: слово собиралось
        строчными и замена печаталась строчными (#42).
        """
        runtime, fake = make_sync_runtime(settings=Settings())
        uppers = [True, False, False, False, False, False]
        runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=GHBDTN_VKS, word_uppers=uppers
        )
        assert fake.replacements == [(6, "Привет ")]

    def test_space_preserves_upper_case(self) -> None:
        """«ПРИВЕТ» (Caps/Shift) заменяется на «ПРИВЕТ»."""
        runtime, fake = make_sync_runtime(settings=Settings())
        runtime.handle_event(
            "down", KEY_NAMES["space"],
            word_vks=GHBDTN_VKS, word_uppers=[True] * 6,
        )
        assert fake.replacements == [(6, "ПРИВЕТ ")]

    def test_pause_preserves_case(self) -> None:
        """Pause конвертирует слово с учётом регистра: «Привет» -> «Привет»."""
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event(
            "down", KEY_NAMES["space"],
            word_vks=GHBDTN_VKS, word_uppers=[True, False, False, False, False, False],
        )
        assert runtime.last_word() == "Ghbdtn"
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == [(7, "Привет ")]

    def test_pause_preserves_upper_case(self) -> None:
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event(
            "down", KEY_NAMES["space"],
            word_vks=GHBDTN_VKS, word_uppers=[True] * 6,
        )
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == [(7, "ПРИВЕТ ")]

    def test_real_word_not_replaced(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        hello_vks = [ord(c) for c in "HELLO"]
        swallow = runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=hello_vks
        )
        assert fake.replacements == []
        assert fake.switch_calls == []
        # замены нет — пробел проходит в приложение как обычно
        assert swallow is False

    def test_disabled_by_toggle(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["insert"])  # выключили
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []

    def test_injected_events_ignored(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        swallow = runtime.handle_event(
            "down", KEY_NAMES["space"], injected=True, word_vks=GHBDTN_VKS
        )
        assert fake.replacements == []
        assert swallow is False

    def test_swallow_even_if_replacement_cancelled(self) -> None:
        """Замена отменена живым вводом — пробел всё равно проглочен.

        Иначе пробел пришёл бы в приложение с опозданием, после уже
        стёртого слова.
        """
        ports = FakePorts()
        calls: list[tuple[int, str]] = []

        def _fail_replace(count: int, text: str, expected_focus: object = None) -> bool:
            calls.append((count, text))
            return False  # «замена отменена»

        base = ports.to_ports()
        with_cancel = dataclasses.replace(
            base, replace_word=_fail_replace, run_async=lambda job: job()
        )
        runtime = Runtime(Settings(), ports=with_cancel)
        swallow = runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=GHBDTN_VKS
        )
        assert calls == [(6, "привет ")]
        assert swallow is True

    def test_replacement_scheduled_off_hook_thread(self) -> None:
        """Замена уходит в run_async: колбэк хука не ждёт SendInput.

        Регрессия зависания редактора: SendInput из колбэка
        WH_KEYBOARD_LL блокирует доставку ввода на время замены, а при
        заменах подряд (сменили слово — тут же печатаем следующее)
        Windows по таймаутам LowLevelHooksTimeout снимает хук. Теперь
        хук только решает и проглатывает пробел, а стирание/печать
        исполняются вне потока хука.
        """
        jobs: list = []
        ports = FakePorts()
        base = ports.to_ports()
        scheduled = dataclasses.replace(
            base, run_async=jobs.append
        )
        runtime = Runtime(Settings(), ports=scheduled)
        swallow = runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=GHBDTN_VKS
        )
        # решение принято сразу: пробел проглочен, замена ещё НЕ выполнялась
        assert swallow is True
        assert ports.replacements == []
        assert ports.switch_calls == []
        assert len(jobs) == 1
        # фоновое исполнение: стирание+печать, затем переключение раскладки
        jobs[0]()
        assert ports.replacements == [(6, "привет ")]
        assert ports.switch_calls == ["ru"]


class TestApplySettings:
    def test_hotkeys_reapplied_without_restart(self) -> None:
        runtime, fake = make_sync_runtime(settings=manual_settings())
        new_settings = manual_settings()
        new_settings.hotkeys.convert_last_word = "F9"
        runtime.apply_settings(new_settings)
        # старый Pause больше не работает
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        # ...но слово помнит (завершено пробелом), и F9 конвертирует его
        runtime.handle_event("down", KEY_NAMES["f9"])
        assert fake.replacements == [(7, "привет ")]

    def test_min_word_len_applied(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        new_settings = Settings()
        new_settings.min_word_len = 7
        runtime.apply_settings(new_settings)
        # 6-буквенное слово короче нового минимума — не трогаем
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []


class TestExclusions:
    def test_no_interventions_in_excluded_app(self) -> None:
        """В менеджере паролей — ни автозамены, ни ручных действий."""
        ports = FakePorts(foreground_process="KeePass.exe")
        base = ports.to_ports()
        runtime = Runtime(
            Settings(), ports=dataclasses.replace(base, run_async=lambda job: job())
        )
        # автозамена по пробелу подавлена
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert ports.replacements == []
        # ручная конвертация Pause подавлена
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert ports.replacements == []
        # переключение правым Ctrl подавлено
        runtime.handle_event("down", KEY_NAMES["rcontrol"])
        runtime.handle_event("up", KEY_NAMES["rcontrol"])
        assert ports.switch_calls == []

    def test_normal_app_not_excluded(self) -> None:
        ports = FakePorts(foreground_process="notepad.exe")
        base = ports.to_ports()
        runtime = Runtime(
            Settings(), ports=dataclasses.replace(base, run_async=lambda job: job())
        )
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert ports.replacements == [(6, "привет ")]

    def test_excluded_word_not_converted(self) -> None:
        """Слово-исключение детектор не переключает."""
        settings = Settings()
        settings.excluded_words = ["ghbdtn"]
        runtime, fake = make_sync_runtime(settings=settings)
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []

    def test_add_word_to_exclusions_applies_immediately(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        # до добавления слово конвертируется
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет ")]
        # добавляем в исключения (как из меню трея)
        runtime.add_word_to_exclusions("Ghbdtn")
        assert runtime.settings.excluded_words == ["ghbdtn"]
        fake.replacements.clear()
        # теперь не конвертируется
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []

    def test_add_word_saves_settings_to_disk(self, tmp_path) -> None:
        import json

        path = tmp_path / "settings.json"
        runtime, _ = make_runtime()
        runtime.settings_path = path
        runtime.add_word_to_exclusions("тест")
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["excluded_words"] == ["тест"]

    def test_remove_word_from_exclusions(self) -> None:
        settings = Settings()
        settings.excluded_words = ["ghbdtn"]
        runtime, fake = make_sync_runtime(settings=settings)
        runtime.remove_word_from_exclusions("GHBdtN")
        assert runtime.settings.excluded_words == []
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет ")]

    def test_duplicate_word_not_added(self) -> None:
        settings = Settings()
        settings.excluded_words = ["ghbdtn"]
        runtime, _ = make_runtime(settings=settings)
        runtime.add_word_to_exclusions("GHBdtN")
        assert runtime.settings.excluded_words == ["ghbdtn"]


class TestAICorrect:
    def _runtime_with_ai(self, corrector, copied):
        import os
        import sys

        sys.path.insert(0, os.path.dirname(__file__))
        from test_runtime import FakePorts

        ports = FakePorts()
        ports.copied = copied
        settings = Settings()
        settings.autoreplace_enabled = False
        from pswitcher.runtime import Runtime

        return Runtime(
            settings, ports=ports.to_ports(), ai_corrector=corrector
        ), ports

    def _fake_corrector(self, corrected: str):
        from pswitcher.core.ai import AICorrection

        class _C:
            def __init__(self) -> None:
                self.calls: list[str] = []

            def check(self, text: str, lang: str = "auto") -> AICorrection:
                self.calls.append(text)
                return AICorrection(
                    text=text, corrected=corrected.format(text=text), model="m"
                )

        return _C()

    def test_hotkey_fires_ai_correct(self) -> None:
        fake = self._fake_corrector("исправлено: {text}")
        runtime, ports = self._runtime_with_ai(fake, copied=["превет мир"])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["f"])
        assert fake.calls == ["превет мир"]
        assert ports.pasted == ["исправлено: превет мир"]

    def test_no_selection_falls_back_to_last_word(self) -> None:
        fake = self._fake_corrector("исправлено: {text}")
        runtime, ports = self._runtime_with_ai(fake, copied=[None])
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["f"])
        assert fake.calls == ["ghbdtn"]
        assert ports.pasted == ["исправлено: ghbdtn"]

    def test_no_text_noop(self) -> None:
        fake = self._fake_corrector("x")
        runtime, ports = self._runtime_with_ai(fake, copied=[None])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["f"])
        assert fake.calls == []
        assert ports.pasted == []

    def test_no_changes_no_paste(self) -> None:
        fake = self._fake_corrector("{text}")  # без изменений
        runtime, ports = self._runtime_with_ai(fake, copied=["чистый текст"])
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["f"])
        assert ports.pasted == []

    def test_profile_switch(self, tmp_path) -> None:
        from pswitcher.core.settings import AIProfileSettings

        settings = Settings()
        settings.ai.profiles = [
            AIProfileSettings(name="Ollama"),
            AIProfileSettings(name="Groq", provider="groq"),
        ]
        path = tmp_path / "settings.json"
        runtime, _ = make_runtime(settings=settings)
        runtime.settings_path = path
        runtime.set_active_ai_profile("Groq")
        assert runtime.settings.ai.active_profile == "Groq"
        assert runtime.ai_corrector.profile.name == "Groq"
        assert runtime.ai_corrector.profile.base_url.endswith("/openai/v1")
        # сохранение на диск
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["ai"]["active_profile"] == "Groq"

    def test_unknown_profile_ignored(self) -> None:
        runtime, _ = make_runtime()
        runtime.set_active_ai_profile("НетТакого")
        assert runtime.settings.ai.active_profile == "Ollama"


class TestStartStop:
    def test_start_fails_on_non_windows(self) -> None:
        import sys

        if sys.platform == "win32":
            pytest.skip("только для не-Windows")
        runtime, _fake = make_runtime()
        with pytest.raises(RuntimeError):
            runtime.start()


class TestConfirmationFlow:
    """Окно подтверждения: правки показываются, без подтверждения текст не меняется."""

    def _ai(self, corrected: str, too_many: bool = False):
        from pswitcher.core.ai import AICorrection

        class _FakeAI:
            def __init__(self) -> None:
                self.calls: list[str] = []

            def check(self, text: str, lang: str = "auto") -> AICorrection:
                self.calls.append(text)
                return AICorrection(
                    text=text,
                    corrected=corrected,
                    model="m",
                    too_many_edits=too_many,
                )

        return _FakeAI()

    def test_ai_correct_shows_confirmation_and_pastes_confirmed(self) -> None:
        ports = FakePorts(use_confirmation=True)
        ports.copied = ["превет"]
        settings = Settings()
        settings.autoreplace_enabled = False
        runtime = Runtime(settings, ports=ports.to_ports(), ai_corrector=self._ai("привет"))
        runtime.ai_correct()
        # окно получило правки, вставки ещё не было
        assert len(ports.confirm_calls) == 1
        original, edits, warning = ports.confirm_calls[0]
        assert original == "превет"
        assert any(e.replacement == "привет" for e in edits)
        assert warning is False
        assert ports.pasted == []
        # пользователь подтвердил результат — теперь вставка
        runtime.paste_confirmed("привет")
        assert ports.pasted == ["привет"]

    def test_ai_correct_confirmation_warning_flag(self) -> None:
        ports = FakePorts(use_confirmation=True)
        ports.copied = ["превет мир"]
        settings = Settings()
        settings.autoreplace_enabled = False
        runtime = Runtime(
            settings,
            ports=ports.to_ports(),
            ai_corrector=self._ai("привет мир и ещё", too_many=True),
        )
        runtime.ai_correct()
        assert ports.confirm_calls[0][2] is True  # предупреждение передано

    def test_ai_correct_without_ui_pastes_directly(self) -> None:
        ports = FakePorts()
        ports.copied = ["превет"]
        settings = Settings()
        settings.autoreplace_enabled = False
        runtime = Runtime(settings, ports=ports.to_ports(), ai_corrector=self._ai("привет"))
        runtime.ai_correct()
        assert ports.confirm_calls == []
        assert ports.pasted == ["привет"]

    def test_check_typos_offline_routes_through_confirmation(self) -> None:
        ports = FakePorts(use_confirmation=True)
        ports.copied = ["превет мир"]
        runtime = Runtime(Settings(), ports=ports.to_ports())
        runtime.check_typos_offline()
        original, edits, _warning = ports.confirm_calls[0]
        assert original == "превет мир"
        assert edits  # офлайн-корректор нашёл опечатку
        assert ports.pasted == []
        runtime.paste_confirmed("привет мир")
        assert ports.pasted == ["привет мир"]

    def test_check_typos_offline_without_ui_applies_directly(self) -> None:
        ports = FakePorts()
        ports.copied = ["превет мир"]
        runtime = Runtime(Settings(), ports=ports.to_ports())
        runtime.check_typos_offline()
        assert ports.pasted == ["привет мир"]

    def test_check_typos_no_selection_noop(self) -> None:
        ports = FakePorts(use_confirmation=True)
        runtime = Runtime(Settings(), ports=ports.to_ports())
        runtime.check_typos_offline()
        assert ports.confirm_calls == []
        assert ports.pasted == []

    def test_ui_busy_suppresses_autoreplace_and_hotkeys(self) -> None:
        runtime, fake = make_sync_runtime(settings=Settings())
        runtime.set_ui_busy(True)
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []
        runtime.set_ui_busy(False)
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет ")]



class TestTemplatesAndClipboardWindow:
    """Шаблоны с хоткеями и окно буфера обмена (Ctrl+`)."""

    def _settings_with_template(self, hotkey: str | None = None) -> Settings:
        from pswitcher.core.settings import TemplateEntry

        s = Settings()
        s.autoreplace_enabled = False
        s.templates = [TemplateEntry(name="Дежурство", body="Смена {date}", hotkey=hotkey)]
        return s

    def test_template_hotkey_fires_insert(self) -> None:
        fake = FakePorts()
        runtime = Runtime(self._settings_with_template("Ctrl+Alt+D"), ports=fake.to_ports())
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", ord("D"))
        # шаблон вставлен одной строкой (подстановки — в insert_template)
        assert fake.pasted and fake.pasted[0].startswith("Смена ")
        runtime.handle_event("up", KEY_NAMES["lctrl"])
        runtime.handle_event("up", KEY_NAMES["lalt"])

    def test_template_without_hotkey_not_in_matcher(self) -> None:
        fake = FakePorts()
        runtime = Runtime(self._settings_with_template(None), ports=fake.to_ports())
        runtime.handle_event("down", ord("D"))
        assert fake.pasted == []

    def test_insert_template_renders_and_pastes(self) -> None:
        fake = FakePorts()
        runtime = Runtime(self._settings_with_template(), ports=fake.to_ports())
        runtime.insert_template("Дежурство")
        assert fake.pasted and fake.pasted[0].startswith("Смена ")
        # плейсхолдер подставлен, фигурные скобки не остались
        assert "{" not in fake.pasted[0]

    def test_insert_template_unknown_name_noop(self) -> None:
        fake = FakePorts()
        runtime = Runtime(self._settings_with_template(), ports=fake.to_ports())
        runtime.insert_template("НетТакого")
        assert fake.pasted == []

    def test_clipboard_window_action_calls_port(self) -> None:
        opened: list[bool] = []
        ports = FakePorts()
        runtime_ports = dataclasses.replace(
            ports.to_ports(), show_clipboard=lambda: opened.append(True)
        )
        settings = Settings()
        settings.autoreplace_enabled = False
        runtime = Runtime(settings, ports=runtime_ports)
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["`"])
        runtime.handle_event("up", KEY_NAMES["lctrl"])
        assert opened == [True]

    def test_ctrl_backquote_parses_to_vk(self) -> None:
        from pswitcher.core.hotkeys import Hotkey

        hk = Hotkey.parse("Ctrl+`")
        assert hk.vk == 0xC0
        assert hk.to_spec() == "Ctrl+`"


class TestFocusTracking:
    """Сброс слова по смене фокуса/каретки и передача expected_focus (#38)."""

    def test_last_word_dropped_after_field_switch(self) -> None:
        """Клик в другое поле — «последнее слово» сброшено.

        Outlook 2016: слово набрано в теле письма, клик в поле «Тема»,
        затем Pause: без сброса стиралось бы устаревшее слово в «Теме».
        """
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event("down", ord("G"), focus_ctx=(11, 0, 0, 16))
        runtime.handle_event(
            "down",
            KEY_NAMES["space"],
            word_vks=GHBDTN_VKS,
            focus_ctx=(11, 8, 0, 16),
        )
        assert runtime.last_word() is not None
        # клик в другое поле (другой hwnd фокуса) и любое нажатие после
        runtime.handle_event("down", KEY_NAMES["pause"], focus_ctx=(77, 0, 0, 16))
        # слова больше нет — стирать нечего
        assert fake.replacements == []
        assert runtime.last_word() is None

    def test_last_word_kept_when_focus_steady(self) -> None:
        """Обычный набор между соседними полями не сбрасывает слово."""
        runtime, fake = make_sync_runtime(settings=manual_settings())
        runtime.handle_event(
            "down",
            KEY_NAMES["space"],
            word_vks=GHBDTN_VKS,
            focus_ctx=(11, 8, 0, 16),
        )
        # «набор» в том же поле: каретка сдвинулась на ширину символа
        runtime.handle_event("down", ord("X"), focus_ctx=(11, 15, 0, 16))
        runtime.handle_event("down", KEY_NAMES["pause"], focus_ctx=(11, 22, 0, 16))
        # слово всё ещё помнится и конвертируется
        assert fake.replacements == [(7, "привет ")]

    def test_autoreplace_passes_focus_context(self) -> None:
        """Автозамена передаёт контекст фокуса в replace_word."""
        fake = FakePorts(layout="en", focus_ctx=(11, 40, 2, 16))
        runtime, _ = make_sync_runtime(ports=fake, settings=Settings())
        runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=GHBDTN_VKS, focus_ctx=(11, 40, 2, 16)
        )
        assert fake.replacements == [(6, "привет ")]
        assert fake.replace_focus == [(11, 40, 2, 16)]

    def test_pause_passes_focus_context(self) -> None:
        """Ручная конвертация Pause передаёт контекст фокуса."""
        fake = FakePorts(layout="en", focus_ctx=(3, 5, 7, 16))
        runtime, _ = make_sync_runtime(ports=fake, settings=manual_settings())
        runtime.handle_event(
            "down",
            KEY_NAMES["space"],
            word_vks=GHBDTN_VKS,
            focus_ctx=(3, 5, 7, 16),
        )
        runtime.handle_event("down", KEY_NAMES["pause"], focus_ctx=(3, 5, 7, 16))
        assert fake.replace_focus == [(3, 5, 7, 16)]

    def test_unknown_focus_context_is_forwarded_as_none(self) -> None:
        """Порт не знает фокуса (не Windows) — в замене уходит None.

        Проверка фокуса в win-слое по None отключается, замены не
        блокируются.
        """
        runtime, fake = make_sync_runtime(settings=Settings())
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == [(6, "привет ")]
        assert fake.replace_focus == [None]


class TestRightClickHookState:
    """WH_MOUSE_LL ставится только при включённом меню ПКМ (#39)."""

    def test_default_menu_off_no_hook(self) -> None:
        """Дефолт (меню ПКМ выключено) — хука нет вовсе."""
        runtime, _ = make_runtime()
        assert runtime.right_click_hook_state() == (False, "menu_off")

    def test_translate_disabled_no_hook(self) -> None:
        """Смена языка текста выключена галочкой — хука нет."""
        settings = Settings()
        settings.translate.enabled = False
        settings.translate.right_click = "right"
        runtime = Runtime(settings, ports=FakePorts().to_ports())
        assert runtime.right_click_hook_state() == (False, "menu_off")

    def test_menu_on_installs_hook(self, monkeypatch) -> None:
        """Меню ПКМ включено, сессия локальная — хук ставится."""
        settings = Settings()
        settings.translate.right_click = "right"
        monkeypatch.setattr(
            "pswitcher.win.remote_session.is_remote_session", lambda: False
        )
        runtime = Runtime(settings, ports=FakePorts().to_ports())
        assert runtime.right_click_hook_state() == (True, "")

    def test_remote_session_blocks_hook(self, monkeypatch) -> None:
        """RDP-сессия при включённой по умолчанию галочке — хук снят."""
        settings = Settings()
        settings.translate.right_click = "right"
        monkeypatch.setattr(
            "pswitcher.win.remote_session.is_remote_session", lambda: True
        )
        runtime = Runtime(settings, ports=FakePorts().to_ports())
        assert runtime.right_click_hook_state() == (False, "remote")

    def test_remote_session_allowed_when_opt_out(self, monkeypatch) -> None:
        """Галочка «выключать в удалённых сессиях» снята — хук ставится."""
        settings = Settings()
        settings.translate.right_click = "right"
        settings.translate.right_click_remote_off = False
        monkeypatch.setattr(
            "pswitcher.win.remote_session.is_remote_session", lambda: True
        )
        runtime = Runtime(settings, ports=FakePorts().to_ports())
        assert runtime.right_click_hook_state() == (True, "")

    def test_menu_on_after_apply_settings(self, monkeypatch) -> None:
        """Смена режима ПКМ в настройках применяется без перезапуска."""
        runtime, _ = make_runtime()
        assert runtime.right_click_hook_state() == (False, "menu_off")
        new_settings = Settings()
        new_settings.translate.right_click = "ctrl_right"
        monkeypatch.setattr(
            "pswitcher.win.remote_session.is_remote_session", lambda: False
        )
        runtime.apply_settings(new_settings)
        assert runtime.right_click_hook_state() == (True, "")
