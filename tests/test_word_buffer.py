"""Тесты WordBuffer (платформонезависимая часть хука)."""

from pswitcher.win.keyboard_hook import (
    VK_BACK,
    VK_LEFT,
    VK_RETURN,
    VK_SHIFT,
    VK_SPACE,
    WordBuffer,
)


class TestWordBuffer:
    def test_push_letters(self) -> None:
        # VK for A-Z: 0x41..
        buf = WordBuffer()
        for vk in (0x47, 0x48, 0x42, 0x44, 0x54, 0x4E):  # G H B D T N
            buf.push(vk)
        assert buf.vks == [0x47, 0x48, 0x42, 0x44, 0x54, 0x4E]
        assert buf.length == 6

    def test_backspace(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(0x42)
        buf.push(VK_BACK)
        assert buf.vks == [0x41]

    def test_breaker_returns_and_clears(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(0x42)
        word = buf.on_breaker()
        assert word == [0x41, 0x42]
        assert buf.length == 0

    def test_modifiers_ignored(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(VK_SHIFT)
        buf.push(0x42)
        assert buf.vks == [0x41, 0x42]

    def test_arrow_clears(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        buf.push(VK_LEFT)
        assert buf.length == 0

    def test_max_len(self) -> None:
        buf = WordBuffer(max_len=3)
        for vk in (0x41, 0x42, 0x43, 0x44):
            buf.push(vk)
        assert buf.vks == [0x42, 0x43, 0x44]

    def test_space_is_breaker_not_pushed(self) -> None:
        buf = WordBuffer()
        buf.push(0x41)
        # push не добавляет breaker
        buf.push(VK_SPACE)
        assert buf.vks == [0x41]
        word = buf.on_breaker()
        assert word == [0x41]
