"""Тесты логики буфера обмена (без WinAPI)."""

from pswitcher.win.clipboard import (
    DEFAULT_PASSWORD_MANAGERS,
    ClipboardHistory,
    ClipboardSnapshot,
    HistoryEntry,
)


class TestHistoryEntry:
    def test_preview_text(self) -> None:
        e = HistoryEntry(kind="text", text="hello\nworld")
        assert e.preview() == "hello world"

    def test_preview_long(self) -> None:
        e = HistoryEntry(kind="text", text="a" * 100)
        assert e.preview(20).endswith("…")
        assert len(e.preview(20)) == 20

    def test_preview_image(self) -> None:
        e = HistoryEntry(kind="image")
        assert "изображение" in e.preview()


class TestClipboardHistory:
    def test_add_and_order(self) -> None:
        h = ClipboardHistory(max_entries=3, exclude_password_managers=False)
        h.add_text("one")
        h.add_text("two")
        h.add_text("three")
        texts = [e.text for e in h.entries()]
        assert texts == ["three", "two", "one"]

    def test_maxlen(self) -> None:
        h = ClipboardHistory(max_entries=2, exclude_password_managers=False)
        h.add_text("a")
        h.add_text("b")
        h.add_text("c")
        assert len(h) == 2
        assert h.entries()[0].text == "c"

    def test_clear(self) -> None:
        h = ClipboardHistory(exclude_password_managers=False)
        h.add_text("x")
        h.clear()
        assert len(h) == 0


class TestDefaults:
    def test_password_managers_list(self) -> None:
        assert "keepassxc" in DEFAULT_PASSWORD_MANAGERS
        assert "bitwarden" in DEFAULT_PASSWORD_MANAGERS

    def test_snapshot_dataclass(self) -> None:
        s = ClipboardSnapshot(text="hi", has_text=True)
        assert s.has_text and s.text == "hi"
