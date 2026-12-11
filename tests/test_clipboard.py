"""Тесты логики буфера обмена (без WinAPI)."""

from pswitcher.win.clipboard import (
    CF_DIB,
    CF_DIBV5,
    CF_HDROP,
    CF_LOCALE,
    CF_OEMTEXT,
    CF_PALETTE,
    CF_TEXT,
    CF_UNICODETEXT,
    DEFAULT_PASSWORD_MANAGERS,
    ClipboardHistory,
    ClipboardSnapshot,
    HistoryEntry,
    dib_dimensions,
    dib_to_bmp_bytes,
    formats_restorable,
)


class TestHistoryEntry:
    def test_preview_text(self) -> None:
        e = HistoryEntry(kind="text", text="hello\nworld")
        assert e.preview() == "hello world"

    def test_preview_long(self) -> None:
        e = HistoryEntry(kind="text", text="a" * 100)
        assert e.preview(20).endswith("...")
        assert len(e.preview(20)) == 20

    def test_preview_image(self) -> None:
        e = HistoryEntry(kind="image")
        assert "изображение" in e.preview()

    def test_preview_image_with_dimensions(self) -> None:
        import struct

        # BITMAPINFOHEADER: biSize=40, width=3, height=5
        dib = struct.pack("<Iii", 40, 3, 5) + b"\0" * 40
        e = HistoryEntry(kind="image", image_bytes=dib)
        assert e.preview() == "[изображение 3x5]"  # обычная "x", не "×"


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


class TestSnapshotRestorable:
    """Какие наборы форматов снимок восстанавливает целиком (#37)."""

    def test_text_only(self) -> None:
        assert formats_restorable([CF_UNICODETEXT]) is True

    def test_text_with_system_companions(self) -> None:
        # CF_TEXT/CF_OEMTEXT/CF_LOCALE система создаёт к Unicode-тексту сама
        assert formats_restorable([CF_TEXT, CF_OEMTEXT, CF_UNICODETEXT, CF_LOCALE])

    def test_dib_with_palette(self) -> None:
        assert formats_restorable([CF_DIB, CF_PALETTE])

    def test_empty_clipboard(self) -> None:
        assert formats_restorable([]) is True

    def test_file_drop_not_restorable(self) -> None:
        assert formats_restorable([CF_HDROP]) is False

    def test_text_plus_files_not_restorable(self) -> None:
        assert formats_restorable([CF_UNICODETEXT, CF_HDROP]) is False

    def test_dibv5_not_restorable(self) -> None:
        assert formats_restorable([CF_DIBV5]) is False

    def test_registered_format_not_restorable(self) -> None:
        # зарегистрированные форматы приложений (RTF, HTML) — id > 0xC000
        assert formats_restorable([CF_UNICODETEXT, 49161]) is False

    def test_snapshot_defaults_restorable(self) -> None:
        s = ClipboardSnapshot(text="hi", has_text=True)
        assert s.restorable is True and s.dib is None and s.has_dib is False

    def test_snapshot_not_restorable(self) -> None:
        s = ClipboardSnapshot(text=None, has_text=False, restorable=False)
        assert s.restorable is False

    def test_snapshot_with_image(self) -> None:
        s = ClipboardSnapshot(text=None, has_text=False, dib=b"\x01", has_dib=True)
        assert s.has_dib and s.dib == b"\x01"


class TestImageHelpers:
    def test_dib_dimensions(self) -> None:
        import struct

        # BITMAPINFOHEADER: biSize=40, width=3, height=5
        dib = struct.pack("<Iii", 40, 3, 5) + b"\0" * 40
        assert dib_dimensions(dib) == (3, 5)
        # отрицательная высота (top-down) — берётся по модулю
        dib_neg = struct.pack("<Iii", 40, 3, -5) + b"\0" * 40
        assert dib_dimensions(dib_neg) == (3, 5)

    def test_dib_dimensions_garbage(self) -> None:
        import struct

        assert dib_dimensions(b"") is None
        assert dib_dimensions(b"ab") is None
        assert dib_dimensions(struct.pack("<Iii", 40, 0, 0)) is None

    def test_dib_to_bmp_bytes(self) -> None:
        import struct

        dib = struct.pack("<Iii", 40, 2, 2) + b"\0" * 40
        bmp = dib_to_bmp_bytes(dib)
        assert bmp is not None
        magic, size, _r1, _r2, offset = struct.unpack_from("<2sIHHI", bmp, 0)
        assert magic == b"BM"
        assert size == 14 + len(dib)
        assert offset == 14 + 40  # заголовок файла + biSize
        assert bmp[14:] == dib

    def test_dib_to_bmp_garbage(self) -> None:
        assert dib_to_bmp_bytes(b"") is None
        assert dib_to_bmp_bytes(b"\x01\x00\x00\x00short") is None


class TestPinAndDelete:
    def test_pin_protects_from_overflow(self) -> None:
        h = ClipboardHistory(max_entries=2, exclude_password_managers=False)
        first = h.add_text("старый")
        first.pinned = True
        h.add_text("новый")
        h.add_text("новейший")
        texts = [e.text for e in h.entries()]
        assert "старый" in texts  # закреплённый не вытеснен
        assert len(h) == 2

    def test_pin_protects_from_clear(self) -> None:
        h = ClipboardHistory(exclude_password_managers=False)
        pinned = h.add_text("закреплён")
        pinned.pinned = True
        h.add_text("обычный")
        h.clear()
        assert [e.text for e in h.entries()] == ["закреплён"]

    def test_toggle_pin(self) -> None:
        h = ClipboardHistory(exclude_password_managers=False)
        entry = h.add_text("x")
        assert h.toggle_pin(entry) is True
        assert entry.pinned is True
        assert h.toggle_pin(entry) is False
        assert entry.pinned is False

    def test_delete_entry(self) -> None:
        h = ClipboardHistory(exclude_password_managers=False)
        entry = h.add_text("x")
        assert h.delete_entry(entry) is True
        assert h.delete_entry(entry) is False
        assert len(h) == 0

    def test_duplicate_raises_to_top(self) -> None:
        h = ClipboardHistory(max_entries=10, exclude_password_managers=False)
        h.add_text("a")
        h.add_text("b")
        h.add_text("a")  # дубль поднимается наверх, а не дублируется
        texts = [e.text for e in h.entries()]
        assert texts == ["a", "b"]

    def test_search(self) -> None:
        h = ClipboardHistory(exclude_password_managers=False)
        h.add_text("Привет мир")
        h.add_text("hello world")
        assert [e.text for e in h.search("мир")] == ["Привет мир"]
        assert len(h.search("")) == 2
        assert len(h.search("WORLD")) == 1  # регистронезависимо


class TestTemplates:
    def test_render_placeholders(self) -> None:
        from datetime import datetime

        from pswitcher.core.templates import render_template_body

        now = datetime(2026, 12, 31, 23, 59)
        assert render_template_body("{date}", now) == "31.12.2026"
        assert render_template_body("{time}", now) == "23:59"
        assert render_template_body("{datetime}", now) == "31.12.2026 23:59"
        assert (
            render_template_body("Отчёт от {DATE}", now) == "Отчёт от 31.12.2026"
        )  # регистронезависимо

    def test_unknown_placeholder_kept(self) -> None:
        from datetime import datetime

        from pswitcher.core.templates import render_template_body

        fixed = datetime(2026, 1, 1)
        assert render_template_body("{unknown} {date}", fixed) == "{unknown} 01.01.2026"

    def test_template_entry_render(self) -> None:
        from datetime import datetime

        from pswitcher.core.templates import TemplateEntry

        t = TemplateEntry(name="Дежурство", body="Смена {date} {time}")
        assert t.render(datetime(2026, 1, 2, 3, 4)) == "Смена 02.01.2026 03:04"

    def test_template_settings_roundtrip(self) -> None:
        from pswitcher.core.settings import Settings
        from pswitcher.core.templates import TemplateEntry

        s = Settings()
        s.templates = [
            TemplateEntry(name="Дежурство", body="Смена {date}", hotkey="Ctrl+Alt+D"),
            TemplateEntry(name="Без хоткея", body="x"),
        ]
        restored = Settings.from_dict(s.to_dict())
        assert restored.templates == s.templates
