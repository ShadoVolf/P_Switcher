"""Карта раскладок en-US ↔ ru-RU и конвертация строк.

Соответствие построено по физическим клавишам стандартной QWERTY/ЙЦУКЕН:
каждому символу английской раскладки сопоставлен символ, который печатается
той же клавишей (с тем же состоянием Shift) в русской раскладке. Символы,
отсутствующие в таблице (цифры без Shift, пробел, кириллица/латиница вне
карты), переносятся без изменений.
"""

from __future__ import annotations

from typing import Final, Literal

Language = Literal["en", "ru"]

#: английский символ -> русский символ той же физической клавиши
_EN_RU_LOWER: Final[dict[str, str]] = {
    "q": "й",
    "w": "ц",
    "e": "у",
    "r": "к",
    "t": "е",
    "y": "н",
    "u": "г",
    "i": "ш",
    "o": "щ",
    "p": "з",
    "[": "х",
    "]": "ъ",
    "a": "ф",
    "s": "ы",
    "d": "в",
    "f": "а",
    "g": "п",
    "h": "р",
    "j": "о",
    "k": "л",
    "l": "д",
    ";": "ж",
    "'": "э",
    "z": "я",
    "x": "ч",
    "c": "с",
    "v": "м",
    "b": "и",
    "n": "т",
    "m": "ь",
    ",": "б",
    ".": "ю",
    "/": ".",
    "`": "ё",
}

#: Shift-символы (в т.ч. буквы в верхнем регистре)
_EN_RU_SHIFT: Final[dict[str, str]] = {
    **{k.upper(): v.upper() for k, v in _EN_RU_LOWER.items() if k.isalpha()},
    "~": "Ё",
    "{": "Х",
    "}": "Ъ",
    ":": "Ж",
    '"': "Э",
    "<": "Б",
    ">": "Ю",
    "?": ",",
    "@": '"',
    "#": "№",
    "$": ";",
    "^": ":",
    "&": "?",
    "|": "/",
}

EN_RU_MAP: Final[dict[str, str]] = {**_EN_RU_LOWER, **_EN_RU_SHIFT}

#: русский символ -> английский символ той же физической клавиши
RU_EN_MAP: Final[dict[str, str]] = {v: k for k, v in EN_RU_MAP.items()}

_TABLES: Final[dict[str, dict[str, str]]] = {"en": EN_RU_MAP, "ru": RU_EN_MAP}


def convert(text: str, source: Language, target: Language) -> str:
    """Перекодировать `text` из раскладки `source` в раскладку `target`.

    Символы, которых нет в карте (цифры без Shift, пробел, знаки без пары,
    буквы чужого алфавита), возвращаются без изменений.
    """
    if source == target:
        return text
    table = _TABLES[source]
    return "".join(table.get(ch, ch) for ch in text)


def convert_to_russian(text: str) -> str:
    """Перекодировать текст, набранный в английской раскладке, в русскую."""
    return convert(text, "en", "ru")


def convert_to_english(text: str) -> str:
    """Перекодировать текст, набранный в русской раскладке, в английскую."""
    return convert(text, "ru", "en")
