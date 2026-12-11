"""Portable-настройки: config.json рядом с программой, миграция и откаты."""

from __future__ import annotations

import json
import sys

import pytest

from pswitcher import runtime
from pswitcher.core.settings import Settings
from pswitcher.runtime import (
    CONFIG_ENV_VAR,
    CONFIG_FILENAME,
    LEGACY_SETTINGS_FILENAME,
    LEGACY_SETTINGS_SUBDIR,
    default_settings_path,
    program_dir,
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Изолировать тесты от реального окружения (PSWITCHER_CONFIG, APPDATA)."""
    monkeypatch.delenv(CONFIG_ENV_VAR, raising=False)
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")


class TestEnvOverride:
    def test_pswitcher_config_wins(self, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
        explicit = tmp_path / "custom" / "my.json"
        monkeypatch.setenv(CONFIG_ENV_VAR, str(explicit))
        assert default_settings_path() == explicit


class TestPortablePath:
    def test_config_json_in_program_dir(self, clean_env, tmp_path) -> None:
        """Явный base_dir: config.json лежит в каталоге программы."""
        assert default_settings_path(base_dir=tmp_path) == tmp_path / CONFIG_FILENAME

    def test_frozen_exe_dir_used(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """onefile-сборка: каталог берётся из sys.executable, а не из _MEIPASS."""
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        exe = tmp_path / "app" / "P_Switcher.exe"
        monkeypatch.setattr(sys, "executable", str(exe))
        path = default_settings_path()
        assert path == tmp_path / "app" / CONFIG_FILENAME

    def test_program_dir_sources_layout(self) -> None:
        """Запуск из клона: корень репозитория (рядом с pyproject.toml)."""
        assert (program_dir() / "pyproject.toml").is_file()


class TestNuitkaPortablePath:
    """Nuitka не ставит sys.frozen: ветка program_dir по __compiled__.

    Атрибут __compiled__ добавляется Nuitka в словарь каждого compiled-
    модуля, поэтому для теста его достаточно положить в runtime.__dict__
    (globals() функции — это словарь определяющего модуля).
    """

    def test_nuitka_argv0_exe_dir_used(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """onefile Nuitka: каталог exe берётся из sys.argv[0], не из временного каталога."""
        monkeypatch.setattr(runtime, "__compiled__", True, raising=False)
        exe = tmp_path / "app" / "P_Switcher.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        monkeypatch.setattr(sys, "argv", [str(exe)])
        monkeypatch.setattr(
            sys, "executable", str(tmp_path / "unpacked" / "P_Switcher.dist" / "app.exe")
        )
        assert default_settings_path() == tmp_path / "app" / CONFIG_FILENAME

    def test_nuitka_fallback_to_executable(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """argv[0] не путь к exe — откат к sys.executable (не падаем)."""
        monkeypatch.setattr(runtime, "__compiled__", True, raising=False)
        monkeypatch.setattr(sys, "argv", ["--not-an-exe"])
        exe = tmp_path / "app" / "P_Switcher.exe"
        monkeypatch.setattr(sys, "executable", str(exe))
        assert default_settings_path() == tmp_path / "app" / CONFIG_FILENAME

    def test_nuitka_branch_precedes_frozen(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Если оба признака есть (нельзя, но для устойчивости) — Nuitka-ветка приоритетна."""
        monkeypatch.setattr(runtime, "__compiled__", True, raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        exe = tmp_path / "app" / "P_Switcher.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
        monkeypatch.setattr(sys, "argv", [str(exe)])
        monkeypatch.setattr(sys, "executable", str(tmp_path / "other" / "python.exe"))
        assert default_settings_path() == tmp_path / "app" / CONFIG_FILENAME


class TestLegacyMigration:
    def test_old_settings_copied_to_config_json(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Прежний %APPDATA%/P_Switcher/settings.json переносится в config.json."""
        legacy_dir = tmp_path / "appdata" / LEGACY_SETTINGS_SUBDIR
        legacy_dir.mkdir(parents=True)
        legacy = legacy_dir / LEGACY_SETTINGS_FILENAME
        legacy.write_text(
            json.dumps({"autoreplace_enabled": False, "min_word_len": 5}),
            encoding="utf-8",
        )
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

        path = default_settings_path(base_dir=tmp_path / "program")

        assert path == (tmp_path / "program") / CONFIG_FILENAME
        assert path.exists()
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["autoreplace_enabled"] is False
        assert data["min_word_len"] == 5
        # старый файл остаётся как резервная копия
        assert legacy.exists()

    def test_no_migration_if_config_exists(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Существующий config.json не перезаписывается старыми настройками."""
        base = tmp_path / "program"
        base.mkdir()
        existing = base / CONFIG_FILENAME
        existing.write_text(json.dumps({"min_word_len": 3}), encoding="utf-8")
        legacy_dir = tmp_path / "appdata" / LEGACY_SETTINGS_SUBDIR
        legacy_dir.mkdir(parents=True)
        (legacy_dir / LEGACY_SETTINGS_FILENAME).write_text(
            json.dumps({"min_word_len": 9}), encoding="utf-8"
        )
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

        path = default_settings_path(base_dir=base)
        assert json.loads(path.read_text(encoding="utf-8"))["min_word_len"] == 3

    def test_no_legacy_file_nothing_created(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Нет старого settings.json — миграция ничего не создаёт (файл появится при сохранении)."""
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        path = default_settings_path(base_dir=tmp_path)
        assert path == tmp_path / CONFIG_FILENAME
        assert not path.exists()


class TestUnwritableFallback:
    def test_fallback_to_appdata(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Каталог программы недоступен на запись — настройки в %APPDATA%/P_Switcher."""
        monkeypatch.setattr(runtime, "_dir_writable", lambda _dir: False)
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        legacy_dir = tmp_path / "appdata" / LEGACY_SETTINGS_SUBDIR
        legacy_dir.mkdir(parents=True)
        (legacy_dir / LEGACY_SETTINGS_FILENAME).write_text(
            json.dumps({"autostart": True}), encoding="utf-8"
        )

        path = default_settings_path(base_dir=tmp_path / "readonly")

        assert path == legacy_dir / CONFIG_FILENAME
        # миграция работает и в fallback-каталоге
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["autostart"] is True


class TestSaveRoundtrip:
    def test_atomic_save_creates_file(self, tmp_path) -> None:
        path = tmp_path / "deep" / "dir" / CONFIG_FILENAME
        Settings().save(path)
        assert path.exists()
        assert not path.with_name(path.name + ".tmp").exists()
        assert json.loads(path.read_text(encoding="utf-8"))["min_word_len"] == 2

    def test_save_overwrites_previous_content(self, tmp_path) -> None:
        path = tmp_path / CONFIG_FILENAME
        Settings(min_word_len=2).save(path)
        Settings(min_word_len=7).save(path)
        assert json.loads(path.read_text(encoding="utf-8"))["min_word_len"] == 7

    def test_migrated_settings_load_back(
        self, clean_env, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Полный цикл: settings.json -> config.json -> Settings.load."""
        legacy_dir = tmp_path / "appdata" / LEGACY_SETTINGS_SUBDIR
        legacy_dir.mkdir(parents=True)
        original = Settings()
        original.min_word_len = 4
        original.autoreplace_enabled = False
        original.save(legacy_dir / LEGACY_SETTINGS_FILENAME)
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))

        path = default_settings_path(base_dir=tmp_path / "program")
        loaded = Settings.load(path)
        assert loaded.min_word_len == 4
        assert loaded.autoreplace_enabled is False
