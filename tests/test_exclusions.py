"""Тесты исключений: приложения и слова."""

from pswitcher.core.exclusions import (
    DEFAULT_EXCLUDED_APPS,
    Exclusions,
    normalize_app_name,
    normalize_word,
)


class TestNormalize:
    def test_app_name_lower_no_exe(self) -> None:
        assert normalize_app_name("KeePass.exe") == "keepass"
        assert normalize_app_name("  Bitwarden.EXE ") == "bitwarden"
        assert normalize_app_name("keepassxc") == "keepassxc"

    def test_word_lower(self) -> None:
        assert normalize_word("  GHBdtN ") == "ghbdtn"
        assert normalize_word("Тест") == "тест"


class TestApps:
    def test_default_apps_are_password_managers(self) -> None:
        assert "keepass" in DEFAULT_EXCLUDED_APPS
        assert "1password" in DEFAULT_EXCLUDED_APPS
        assert "bitwarden" in DEFAULT_EXCLUDED_APPS

    def test_app_excluded(self) -> None:
        ex = Exclusions.from_settings([], [])
        assert ex.is_app_excluded("KeePass.exe")
        assert ex.is_app_excluded("keepassxc")
        assert not ex.is_app_excluded("notepad.exe")

    def test_custom_app_from_settings(self) -> None:
        ex = Exclusions.from_settings(["MyGame.Exe"], [])
        assert ex.is_app_excluded("MyGame.exe")
        assert ex.is_app_excluded("mygame")

    def test_none_and_empty_not_excluded(self) -> None:
        ex = Exclusions.from_settings([], [])
        assert not ex.is_app_excluded(None)
        assert not ex.is_app_excluded("")


class TestWords:
    def test_word_excluded_case_insensitive(self) -> None:
        ex = Exclusions.from_settings([], ["GhbdtN"])
        assert ex.is_word_excluded("ghbdtn")
        assert ex.is_word_excluded("Ghbdtn")
        assert not ex.is_word_excluded("hello")

    def test_empty_words_skipped(self) -> None:
        ex = Exclusions.from_settings([], ["  ", ""])
        assert ex.words == frozenset()

    def test_settings_words_normalized(self) -> None:
        ex = Exclusions.from_settings([], ["  ТЕСТ "])
        assert ex.is_word_excluded("тест")
