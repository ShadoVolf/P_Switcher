"""Физические VK → символ для раскладок en-US и ru-RU (без Shift).

Используется WordBuffer (список VK) → строка «как видит раскладка».
Shift/Caps учитываются снаружи (флаг upper на каждый VK).
"""

from __future__ import annotations

from typing import Final

from pswitcher.core.layout import Language

# VK codes (WinUser)
VK_OEM_1 = 0xBA  # ;:
VK_OEM_PLUS = 0xBB  # =+
VK_OEM_COMMA = 0xBC  # ,<
VK_OEM_MINUS = 0xBD  # -_
VK_OEM_PERIOD = 0xBE  # .>
VK_OEM_2 = 0xBF  # /?
VK_OEM_3 = 0xC0  # `~
VK_OEM_4 = 0xDB  # [{
VK_OEM_5 = 0xDC  # \|
VK_OEM_6 = 0xDD  # ]}
VK_OEM_7 = 0xDE  # '"

#: VK → символ en-US (нижний регистр / без Shift)
_VK_EN: Final[dict[int, str]] = {
    **{ord(c): c for c in "abcdefghijklmnopqrstuvwxyz"},
    **{ord(c): c for c in "0123456789"},
    VK_OEM_1: ";",
    VK_OEM_PLUS: "=",
    VK_OEM_COMMA: ",",
    VK_OEM_MINUS: "-",
    VK_OEM_PERIOD: ".",
    VK_OEM_2: "/",
    VK_OEM_3: "`",
    VK_OEM_4: "[",
    VK_OEM_5: "\\",
    VK_OEM_6: "]",
    VK_OEM_7: "'",
}

#: VK → символ ru-RU (нижний регистр / без Shift), те же физические клавиши
_VK_RU: Final[dict[int, str]] = {
    ord("q"): "й",
    ord("w"): "ц",
    ord("e"): "у",
    ord("r"): "к",
    ord("t"): "е",
    ord("y"): "н",
    ord("u"): "г",
    ord("i"): "ш",
    ord("o"): "щ",
    ord("p"): "з",
    VK_OEM_4: "х",
    VK_OEM_6: "ъ",
    ord("a"): "ф",
    ord("s"): "ы",
    ord("d"): "в",
    ord("f"): "а",
    ord("g"): "п",
    ord("h"): "р",
    ord("j"): "о",
    ord("k"): "л",
    ord("l"): "д",
    VK_OEM_1: "ж",
    VK_OEM_7: "э",
    ord("z"): "я",
    ord("x"): "ч",
    ord("c"): "с",
    ord("v"): "м",
    ord("b"): "и",
    ord("n"): "т",
    ord("m"): "ь",
    VK_OEM_COMMA: "б",
    VK_OEM_PERIOD: "ю",
    VK_OEM_2: ".",
    # цифры те же
    **{ord(c): c for c in "0123456789"},
    VK_OEM_3: "ё",
    VK_OEM_MINUS: "-",
    VK_OEM_PLUS: "=",
    VK_OEM_5: "\\",
}

_TABLES: Final[dict[Language, dict[int, str]]] = {"en": _VK_EN, "ru": _VK_RU}


def vk_to_char(vk: int, lang: Language, *, upper: bool = False) -> str | None:
    """Символ для VK в раскладке `lang`, или None если не печатный.

    VK букв A–Z приходят как 0x41–0x5A; в таблицах ключи — lowercase ord.
    """
    table = _TABLES[lang]
    key = vk
    if 0x41 <= vk <= 0x5A:  # A-Z
        key = vk + 0x20  # → a-z
    ch = table.get(key)
    if ch is None:
        ch = table.get(vk)
    if ch is None:
        return None
    if upper:
        return ch.upper()
    return ch


def vks_to_word(vks: list[int], lang: Language, *, uppers: list[bool] | None = None) -> str:
    """Собрать слово из списка VK.

    uppers — посимвольный Shift/Caps (длина = len(vks)); если None — всё lower.
    Неизвестные VK пропускаются.
    """
    parts: list[str] = []
    for i, vk in enumerate(vks):
        up = bool(uppers[i]) if uppers is not None and i < len(uppers) else False
        ch = vk_to_char(vk, lang, upper=up)
        if ch is not None:
            parts.append(ch)
    return "".join(parts)
