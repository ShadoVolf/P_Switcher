"""Тесты надёжности: автозапуск (команда), настройки, остановка хука."""

from __future__ import annotations

import sys
from pathlib import Path

from pswitcher.core.settings import Settings
from pswitcher.runtime import Runtime, RuntimePorts
from pswitcher.win.autostart import autostart_command


def _ports() -> RuntimePorts:
    return RuntimePorts(
        switch_layout=lambda lang: True,
        get_current_layout=lambda: None,
        replace_word=lambda count, text, expected_focus=None: True,
        copy_selection=lambda: None,
        paste_text=lambda text: True,
    )


def test_autostart_command_frozen() -> None:
    cmd = autostart_command(r"C:\Apps\P_Switcher.exe", frozen=True)
    assert cmd == '"C:\\Apps\\P_Switcher.exe"'


def test_autostart_command_dev() -> None:
    cmd = autostart_command("pythonw.exe", frozen=False)
    assert cmd == '"pythonw.exe" -m pswitcher.app'


def test_autostart_setting_roundtrip() -> None:
    s = Settings()
    assert s.autostart is False
    s.autostart = True
    restored = Settings.from_dict(s.to_dict())
    assert restored.autostart is True


def test_runtime_stop_idempotent() -> None:
    """Двойная остановка хука не падает (аккуратная остановка)."""
    if sys.platform == "win32":
        # на Windows start() поднимет настоящий хук — здесь не запускаем
        import pytest

        pytest.skip("проверяется на не-Windows")
    runtime = Runtime(ports=_ports())
    runtime.stop()
    runtime.stop()
    assert not runtime.is_running


def test_settings_save_creates_parent_dirs(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "settings.json"
    Settings().save(path)
    assert path.exists()
