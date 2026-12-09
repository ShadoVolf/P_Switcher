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
    current_calls: list[str] = dataclasses.field(default_factory=list)
    switch_calls: list[str] = dataclasses.field(default_factory=list)
    replacements: list[tuple[int, str]] = dataclasses.field(default_factory=list)
    copied: list[str | None] = dataclasses.field(default_factory=list)
    pasted: list[str] = dataclasses.field(default_factory=list)
    state_notifications: int = 0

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
        )

    def _switch(self, lang: str) -> bool:
        self.switch_calls.append(lang)
        self.layout = lang  # type: ignore[assignment]
        return True

    def _replace(self, count: int, text: str) -> bool:
        self.replacements.append((count, text))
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


GHBDTN_VKS = [ord(c) for c in "GHBDTN"]


def manual_settings() -> Settings:
    """Настройки с выключенной автозаменой (ручная конвертация Pause)."""
    s = Settings()
    s.autoreplace_enabled = False
    return s


class TestHotkeyActions:
    def test_pause_converts_last_word(self) -> None:
        runtime, fake = make_runtime(settings=manual_settings())
        # слово набрано и завершено пробелом
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        runtime.handle_event("down", KEY_NAMES["pause"])
        # стёрто 7 (слово+пробел), напечатано «привет »
        assert fake.replacements == [(7, "привет ")]

    def test_pause_without_space(self) -> None:
        runtime, fake = make_runtime(settings=manual_settings())
        runtime.handle_event("down", ord("G"))
        runtime.handle_event("down", KEY_NAMES["pause"], word_vks=GHBDTN_VKS)
        # слово не завершено пробелом: стереть только слово
        assert fake.replacements == [(6, "привет")]

    def test_pause_no_word_noop(self) -> None:
        runtime, fake = make_runtime(settings=manual_settings())
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.replacements == []

    def test_shift_pause_converts_selection_and_back(self) -> None:
        ports = FakePorts()
        runtime = Runtime(manual_settings(), ports=ports.to_ports())
        ports.copied = ["ghbdtn", "привет"]
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert ports.pasted == ["привет"]
        # повторное нажатие — возврат исходного
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert ports.pasted == ["привет", "ghbdtn"]

    def test_shift_pause_no_selection_noop(self) -> None:
        runtime, fake = make_runtime(settings=manual_settings())
        runtime.handle_event("down", KEY_NAMES["shift"])
        runtime.handle_event("down", KEY_NAMES["pause"])
        assert fake.pasted == []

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


class TestAutoreplace:
    def test_space_triggers_convert(self) -> None:
        runtime, fake = make_runtime()
        runtime.handle_event(
            "down", KEY_NAMES["space"], word_vks=GHBDTN_VKS
        )
        # слово «ghbdtn» + пробел заменены на «привет »
        assert fake.replacements == [(7, "привет ")]
        assert fake.switch_calls == ["ru"]

    def test_real_word_not_replaced(self) -> None:
        runtime, fake = make_runtime()
        hello_vks = [ord(c) for c in "HELLO"]
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=hello_vks)
        assert fake.replacements == []
        assert fake.switch_calls == []

    def test_disabled_by_toggle(self) -> None:
        runtime, fake = make_runtime()
        runtime.handle_event("down", KEY_NAMES["lctrl"])
        runtime.handle_event("down", KEY_NAMES["lalt"])
        runtime.handle_event("down", KEY_NAMES["insert"])  # выключили
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []

    def test_injected_events_ignored(self) -> None:
        runtime, fake = make_runtime()
        runtime.handle_event(
            "down", KEY_NAMES["space"], injected=True, word_vks=GHBDTN_VKS
        )
        assert fake.replacements == []


class TestApplySettings:
    def test_hotkeys_reapplied_without_restart(self) -> None:
        runtime, fake = make_runtime(settings=manual_settings())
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
        runtime, fake = make_runtime()
        new_settings = Settings()
        new_settings.min_word_len = 7
        runtime.apply_settings(new_settings)
        # 6-буквенное слово короче нового минимума — не трогаем
        runtime.handle_event("down", KEY_NAMES["space"], word_vks=GHBDTN_VKS)
        assert fake.replacements == []


class TestStartStop:
    def test_start_fails_on_non_windows(self) -> None:
        import sys

        if sys.platform == "win32":
            pytest.skip("только для не-Windows")
        runtime, _fake = make_runtime()
        with pytest.raises(RuntimeError):
            runtime.start()
