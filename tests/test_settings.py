"""Тесты настроек: дефолты, JSON-персистентность, повреждённые данные."""

import json

from pswitcher.core.hotkeys import Hotkey
from pswitcher.core.settings import Settings, hotkey_conflicts


class TestDefaults:
    def test_default_hotkeys(self) -> None:
        s = Settings()
        assert s.autoreplace_enabled
        assert s.hotkeys.convert_last_word == "Pause"
        assert s.hotkeys.convert_selection == "Shift+Pause"
        assert s.hotkeys.switch_layout == "RControl"
        assert s.hotkeys.toggle_autoreplace == "Ctrl+Alt+Insert"
        assert s.hotkeys.clipboard_window == "Ctrl+`"
        assert s.hotkeys.check_typos is None  # включается в настройках
        assert s.hotkeys.ai_convert_last_word == "Ctrl+Pause"

    def test_defaults_parse_without_conflicts(self) -> None:
        s = Settings()
        assert s.hotkeys.parse() == {
            "convert_last_word": Hotkey.parse("Pause"),
            "convert_selection": Hotkey.parse("Shift+Pause"),
            "switch_layout": Hotkey.parse("RControl"),
            "toggle_autoreplace": Hotkey.parse("Ctrl+Alt+Insert"),
            "check_spelling": Hotkey.parse("Ctrl+Alt+L"),
            "ai_correct": Hotkey.parse("Ctrl+Shift+F"),
            "clipboard_window": Hotkey.parse("Ctrl+`"),
            "translate_selection": Hotkey.parse("Ctrl+Alt+T"),
            "ai_convert_last_word": Hotkey.parse("Ctrl+Pause"),
        }
        assert hotkey_conflicts(s) == {}


class TestRoundtrip:
    def test_to_dict_from_dict(self) -> None:
        s = Settings()
        s.autoreplace_enabled = False
        s.min_word_len = 3
        s.hotkeys.convert_last_word = "F9"
        s.excluded_apps = ["mygame"]
        s.excluded_words = ["тест", "ghbdtn"]
        restored = Settings.from_dict(s.to_dict())
        assert restored == s

    def test_autoreplace_llm_roundtrip(self) -> None:
        s = Settings()
        assert s.ai.autoreplace_llm is False  # по умолчанию выключена
        s.ai.autoreplace_llm = True
        restored = Settings.from_dict(s.to_dict())
        assert restored.ai.autoreplace_llm is True
        # не-булево значение игнорируется — остаётся дефолтное False
        data = Settings().to_dict()
        data["ai"]["autoreplace_llm"] = "yes"
        assert Settings.from_dict(data).ai.autoreplace_llm is False

    def test_default_excluded_apps_are_managers(self) -> None:
        s = Settings()
        assert "keepassxc" in s.excluded_apps
        assert s.excluded_words == []

    def test_unknown_keys_ignored(self) -> None:
        data = Settings().to_dict()
        data["future_field"] = "value"
        data["hotkeys"]["future"] = "x"
        assert Settings.from_dict(data) == Settings()

    def test_missing_fields_defaults(self) -> None:
        assert Settings.from_dict({}) == Settings()
        assert Settings.from_dict(None) == Settings()

    def test_invalid_hotkey_spec_falls_back(self) -> None:
        data = Settings().to_dict()
        data["hotkeys"]["convert_last_word"] = "NoSuchKey"
        restored = Settings.from_dict(data)
        parsed = restored.hotkeys.parse()
        # невалидный спек заменён дефолтным Pause
        assert parsed["convert_last_word"] == Hotkey.parse("Pause")


class TestPersistence:
    def test_save_load(self, tmp_path) -> None:
        path = tmp_path / "cfg" / "settings.json"
        s = Settings()
        s.autoreplace_enabled = False
        s.hotkeys.switch_layout = "RShift"
        s.save(path)
        loaded = Settings.load(path)
        assert loaded == s

    def test_load_missing_file_returns_defaults(self, tmp_path) -> None:
        assert Settings.load(tmp_path / "nope.json") == Settings()

    def test_load_corrupt_json_returns_defaults(self, tmp_path) -> None:
        path = tmp_path / "settings.json"
        path.write_text("{не json", encoding="utf-8")
        assert Settings.load(path) == Settings()

    def test_saved_file_is_valid_json(self, tmp_path) -> None:
        path = tmp_path / "settings.json"
        Settings().save(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["hotkeys"]["convert_selection"] == "Shift+Pause"

    def test_concurrent_saves_do_not_collide_on_tmp(self, tmp_path) -> None:
        """Сохранения из разных потоков не сталкиваются на одном *.tmp (#43).

        Раньше временный файл был один (config.json.tmp): сохранение из
        потока хука (переключение хоткеем) и из потока веб-консоли
        (PUT /api/settings) писали его одновременно — файл портился,
        при следующем старте настройки откатывались к дефолтным.
        """
        import threading

        path = tmp_path / "settings.json"
        a = Settings()
        a.autoreplace_enabled = False
        b = Settings()
        b.excluded_words = ["слово"]
        errors: list[Exception] = []

        def run(settings: Settings) -> None:
            for _ in range(30):
                try:
                    settings.save(path)
                except Exception as exc:  # pragma: no cover — сигнал сбоя
                    errors.append(exc)

        threads = [threading.Thread(target=run, args=(a,)), threading.Thread(target=run, args=(b,))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors
        # файл валиден после параллельных записей: либо a, либо b целиком
        loaded = Settings.load(path)
        assert loaded in (a, b)

    def test_no_tmp_files_left_after_save(self, tmp_path) -> None:
        path = tmp_path / "settings.json"
        Settings().save(path)
        leftovers = list(tmp_path.glob("*.tmp"))
        assert leftovers == []


class TestRemoteSessionSetting:
    """Галочка «выключать меню ПКМ в удалённых сессиях» (#39)."""

    def test_default_true(self) -> None:
        s = Settings()
        assert s.translate.right_click_remote_off is True

    def test_roundtrip(self) -> None:
        s = Settings()
        s.translate.right_click_remote_off = False
        restored = Settings.from_dict(s.to_dict())
        assert restored.translate.right_click_remote_off is False

    def test_invalid_ignored(self) -> None:
        restored = Settings.from_dict({"translate": {"right_click_remote_off": "да"}})
        assert restored.translate.right_click_remote_off is True


class TestWebConsoleSettings:
    """Настройки веб-консоли (roundtrip, валидация, дефолты)."""

    def test_defaults(self) -> None:
        s = Settings()
        assert s.web_console.enabled is False
        assert s.web_console.host == "127.0.0.1"
        assert s.web_console.port == 8765
        assert s.web_console.token == ""

    def test_roundtrip(self) -> None:
        s = Settings()
        s.web_console.enabled = True
        s.web_console.host = "0.0.0.0"
        s.web_console.port = 9000
        s.web_console.token = "s3cret"
        restored = Settings.from_dict(s.to_dict())
        assert restored.web_console == s.web_console

    def test_invalid_values_ignored(self) -> None:
        restored = Settings.from_dict(
            {
                "web_console": {
                    "enabled": "да",
                    "host": 42,
                    "port": 70000,
                    "token": 123,
                }
            }
        )
        wc = restored.web_console
        assert wc.enabled is False
        assert wc.host == "127.0.0.1"
        assert wc.port == 8765
        assert wc.token == ""

    def test_host_and_token_stripped(self) -> None:
        restored = Settings.from_dict(
            {"web_console": {"host": " 0.0.0.0 ", "token": " s3cret "}}
        )
        assert restored.web_console.host == "0.0.0.0"
        assert restored.web_console.token == "s3cret"
