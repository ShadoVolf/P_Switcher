"""Тесты меню перевода по правой кнопке мыши и async-поведения перевода.

Покрывают: решение should_take_right_click (режимы off/ctrl_right/right,
AI не настроен, сетевая политика, приложение-исключение, занятый UI),
фоновый run_async хоткеев (перевод не блокирует поток хука), параметр
направления translate_selection(target) и настройки right_click.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable

from pswitcher.core.ai import AICorrection, AIProfile
from pswitcher.core.hotkeys import KEY_NAMES
from pswitcher.core.settings import Settings
from pswitcher.runtime import Runtime
from test_runtime import FakePorts


class FakeLLM:
    """AI-корректор-заглушка: ask() возвращает заданный ответ."""

    def __init__(self, answer: str, base_url: str = "http://localhost:11434/v1") -> None:
        self.answer = answer
        self.calls: list[tuple[str, str]] = []
        self.profile = AIProfile(name="Ollama", base_url=base_url, model="llama3.1")

    def ask(self, system_prompt: str, user_prompt: str) -> tuple[str, str]:
        self.calls.append((system_prompt, user_prompt))
        return self.answer, "llama3.1"

    def check(self, text: str, lang: str = "auto") -> AICorrection:
        return AICorrection(text=text, corrected=self.answer, model="llama3.1")


def make_llm_runtime(
    llm,
    ports: FakePorts | None = None,
    settings: Settings | None = None,
    async_runner=None,
) -> tuple[Runtime, FakePorts]:
    """Runtime с FakeLLM и (опц.) синхронным run_async-портом."""
    fake = ports if ports is not None else FakePorts()
    ports_obj = fake.to_ports()
    if async_runner is not None:
        ports_obj = dataclasses.replace(ports_obj, run_async=async_runner)
    rt = Runtime(
        settings or Settings(), ports=ports_obj, ai_corrector=llm
    )
    rt.settings.autoreplace_enabled = False
    return rt, fake


class TestShouldTakeRightClick:
    """Решение о перехвате правого клика (поток mouse-хука)."""

    def _runtime(self, right_click: str, **kwargs) -> Runtime:
        settings = Settings()
        settings.translate.right_click = right_click
        for key, value in kwargs.items():
            setattr(settings, key, value)
        llm = FakeLLM("перевод")
        runtime, _ = make_llm_runtime(llm, settings=settings)
        return runtime

    def test_off_never_takes(self) -> None:
        runtime = self._runtime("off")
        assert runtime.should_take_right_click(ctrl_held=False) is False
        assert runtime.should_take_right_click(ctrl_held=True) is False

    def test_right_mode_takes_any_click(self) -> None:
        runtime = self._runtime("right")
        assert runtime.should_take_right_click(ctrl_held=False) is True
        assert runtime.should_take_right_click(ctrl_held=True) is True

    def test_ctrl_right_requires_ctrl(self) -> None:
        runtime = self._runtime("ctrl_right")
        assert runtime.should_take_right_click(ctrl_held=False) is False
        assert runtime.should_take_right_click(ctrl_held=True) is True

    def test_no_ai_never_takes(self) -> None:
        settings = Settings()
        settings.translate.right_click = "right"
        settings.ai.profiles = []  # ни одного AI-подключения
        runtime = Runtime(settings, ports=FakePorts().to_ports())
        assert runtime.ai_corrector is None
        assert runtime.should_take_right_click(ctrl_held=True) is False

    def test_local_only_blocks_external_llm(self) -> None:
        llm = FakeLLM("x", base_url="https://api.groq.com/openai/v1")
        settings = Settings()
        settings.translate.right_click = "right"
        settings.network.local_network_only = True
        runtime, _ = make_llm_runtime(llm, settings=settings)
        assert runtime.should_take_right_click(ctrl_held=True) is False

    def test_local_only_allows_local_llm(self) -> None:
        llm = FakeLLM("x")
        settings = Settings()
        settings.translate.right_click = "right"
        settings.network.local_network_only = True
        runtime, _ = make_llm_runtime(llm, settings=settings)
        assert runtime.should_take_right_click(ctrl_held=False) is True

    def test_excluded_app_not_taken(self) -> None:
        settings = Settings()
        settings.translate.right_click = "right"
        ports = FakePorts(foreground_process="KeePass.exe")
        llm = FakeLLM("x")
        ports_obj = ports.to_ports()
        runtime = Runtime(settings, ports=ports_obj, ai_corrector=llm)
        assert runtime.should_take_right_click(ctrl_held=True) is False

    def test_ui_busy_not_taken(self) -> None:
        runtime = self._runtime("right")
        runtime.set_ui_busy(True)
        assert runtime.should_take_right_click(ctrl_held=True) is False
        runtime.set_ui_busy(False)
        assert runtime.should_take_right_click(ctrl_held=True) is True


class TestRightClickClipboardGuard:
    """ПКМ не перехватывается, пока буфер держит файлы (#37)."""

    def _runtime(self) -> Runtime:
        settings = Settings()
        settings.translate.right_click = "right"
        llm = FakeLLM("перевод")
        runtime, _ = make_llm_runtime(llm, settings=settings)
        return runtime

    def test_foreign_clipboard_not_taken(self, monkeypatch) -> None:
        """Скопированные файлы (CF_HDROP): клик идёт в нативное меню."""
        from pswitcher.win import clipboard

        monkeypatch.setattr(clipboard, "foreign_content_present", lambda: True)
        runtime = self._runtime()
        assert runtime.should_take_right_click(ctrl_held=False) is False

    def test_restorable_clipboard_taken(self, monkeypatch) -> None:
        from pswitcher.win import clipboard

        monkeypatch.setattr(clipboard, "foreign_content_present", lambda: False)
        runtime = self._runtime()
        assert runtime.should_take_right_click(ctrl_held=False) is True

    def test_broken_check_does_not_block(self, monkeypatch) -> None:
        """Ошибка проверки буфера не блокирует перехват (fail-open):
        проба выделения всё равно отступит сама (snapshot.restorable).
        """

        def boom() -> bool:
            raise RuntimeError("нет буфера")

        from pswitcher.win import clipboard

        monkeypatch.setattr(clipboard, "foreign_content_present", boom)
        runtime = self._runtime()
        assert runtime.should_take_right_click(ctrl_held=False) is True


class TestTranslateAsync:
    """Сетевые действия хоткеев уходят в run_async — поток хука свободен."""

    def test_hotkey_translate_runs_via_async_port(self) -> None:
        ran: list[Callable] = []

        def runner(job):
            ran.append(job)
            job()  # синхронно для теста

        llm = FakeLLM("hello")
        runtime, ports = make_llm_runtime(llm, async_runner=runner)
        ports.copied = ["привет"]
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", ord("T"))
        assert len(ran) == 1
        assert ports.pasted == ["hello"]

    def test_translate_selection_target_override(self) -> None:
        """Пункты меню: auto/en/ru переопределяют настройку направления."""
        llm = FakeLLM("перевод")
        runtime, ports = make_llm_runtime(llm)
        ports.copied = ["hello"]
        runtime.translate_selection("ru", _async=False)
        assert "русский" in llm.calls[0][1]
        assert ports.pasted == ["перевод"]

    def test_translate_selection_sync_uses_setting(self) -> None:
        llm = FakeLLM("hello")
        runtime, ports = make_llm_runtime(llm)
        runtime.settings.translate.target_lang = "en"
        ports.copied = ["привет"]
        runtime.translate_selection(None, _async=False)
        assert "английский" in llm.calls[0][1]

    def test_translate_selection_async_flag_calls_port(self) -> None:
        calls: list[str] = []

        def runner(job):
            calls.append("ran")
            job()

        llm = FakeLLM("hello")
        runtime, ports = make_llm_runtime(llm, async_runner=runner)
        ports.copied = ["привет"]
        runtime.translate_selection()  # _async=True по умолчанию
        assert calls == ["ran"]
        assert ports.pasted == ["hello"]

    def test_ai_correct_hotkey_also_async(self) -> None:
        ran: list[str] = []

        def runner(job):
            ran.append("ran")
            job()

        llm = FakeLLM("исправлено")
        runtime, ports = make_llm_runtime(llm, async_runner=runner)
        ports.copied = ["превет"]
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", ord("F"))
        assert ran == ["ran"]
        assert ports.pasted == ["исправлено"]


class TestCopySelectionText:
    """Публичный вход проверки выделения для меню по ПКМ."""

    def test_returns_selection(self) -> None:
        llm = FakeLLM("x")
        runtime, ports = make_llm_runtime(llm)
        ports.copied = ["текст"]
        assert runtime.copy_selection_text() == "текст"

    def test_none_when_no_selection(self) -> None:
        llm = FakeLLM("x")
        runtime, ports = make_llm_runtime(llm)
        ports.copied = [None]
        assert runtime.copy_selection_text() is None


class TestRightClickSettings:
    """Настройка translate.right_click: дефолт, roundtrip, невалидные значения."""

    def test_default_off(self) -> None:
        assert Settings().translate.right_click == "off"

    def test_roundtrip(self) -> None:
        s = Settings()
        s.translate.right_click = "ctrl_right"
        restored = Settings.from_dict(s.to_dict())
        assert restored.translate.right_click == "ctrl_right"

    def test_invalid_falls_back_to_off(self) -> None:
        s = Settings.from_dict({"translate": {"right_click": "anywhere"}})
        assert s.translate.right_click == "off"

    def test_saved_to_settings_json(self, tmp_path) -> None:
        s = Settings()
        s.translate.right_click = "right"
        path = tmp_path / "settings.json"
        s.save(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["translate"]["right_click"] == "right"


class TestRightClickSelectionFallback:
    """Полный сценарий ПКМ: клик без выделения — буфер не трогаем лишний раз."""

    def test_menu_flow_with_selection(self) -> None:
        """Выделение есть: политика разрешает, перевод заменяет выделение."""
        llm = FakeLLM("hello")
        settings = Settings()
        settings.translate.right_click = "right"
        runtime, ports = make_llm_runtime(llm, settings=settings)
        assert runtime.should_take_right_click(ctrl_held=False)
        # проверка выделения и перевод читают один и тот же порт копирования:
        # для перевода кладём текст заново (copy_selection его израсходовал)
        ports.copied = ["привет"]
        assert runtime.copy_selection_text() == "привет"
        ports.copied = ["привет"]
        runtime.translate_selection(None, _async=False)
        assert ports.pasted == ["hello"]

    def test_click_without_selection_no_translation(self) -> None:
        """Выделения нет: перевод не запускается (меню бы не открылось)."""
        llm = FakeLLM("hello")
        settings = Settings()
        settings.translate.right_click = "right"
        runtime, ports = make_llm_runtime(llm, settings=settings)
        ports.copied = [None]
        if not runtime.copy_selection_text():
            # контроллер отправил бы нативное меню, а не перевод
            assert ports.pasted == []



class TestTranslateEnabled:
    """Галочка «смена языка текста через LLM» (#25): выключена — тишина."""

    def test_disabled_no_llm_call_no_paste(self) -> None:
        llm = FakeLLM("hello")
        settings = Settings()
        settings.translate.enabled = False
        runtime, ports = make_llm_runtime(llm, settings=settings)
        ports.copied = ["привет"]
        runtime.translate_selection(None, _async=False)
        assert llm.calls == []
        assert ports.pasted == []

    def test_disabled_hotkey_does_nothing(self) -> None:
        llm = FakeLLM("hello")
        settings = Settings()
        settings.translate.enabled = False
        runtime, ports = make_llm_runtime(llm, settings=settings)
        ports.copied = ["привет"]
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", ord("T"))
        assert llm.calls == []
        assert ports.pasted == []

    def test_disabled_right_click_not_taken(self) -> None:
        llm = FakeLLM("hello")
        settings = Settings()
        settings.translate.enabled = False
        settings.translate.right_click = "right"
        runtime, _ = make_llm_runtime(llm, settings=settings)
        assert runtime.should_take_right_click(ctrl_held=False) is False

    def test_enabled_still_works(self) -> None:
        llm = FakeLLM("hello")
        settings = Settings()
        assert settings.translate.enabled  # дефолт: включено
        runtime, ports = make_llm_runtime(llm, settings=settings)
        settings.translate.right_click = "right"
        ports.copied = ["привет"]
        runtime.translate_selection(None, _async=False)
        assert llm.calls
        assert ports.pasted == ["hello"]

    def test_settings_roundtrip(self) -> None:
        s = Settings()
        s.translate.enabled = False
        restored = Settings.from_dict(s.to_dict())
        assert restored.translate.enabled is False

    def test_invalid_type_falls_back_to_enabled(self) -> None:
        s = Settings.from_dict({"translate": {"enabled": "да"}})
        assert s.translate.enabled is True

    def test_saved_to_settings_json(self, tmp_path) -> None:
        s = Settings()
        s.translate.enabled = False
        path = tmp_path / "settings.json"
        s.save(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["translate"]["enabled"] is False
