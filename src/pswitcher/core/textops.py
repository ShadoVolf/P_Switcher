"""Текстовые операции: регистры, транслит, дифф правок.

Все функции чистые (без I/O и без WinAPI). Используются для ручной
конвертации, меню трея и окна подтверждения.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Literal

from pswitcher.core.layout import convert

CaseMode = Literal[
    "upper",  # ПРОПИСНЫЕ
    "lower",  # строчные
    "sentence",  # Как в предложениях
    "title",  # Каждое Слово
    "invert",  # иНВЕРТИРОВАТЬ
]

#: ГОСТ 7.79-2000 (система Б) упрощённый транслит кириллица ↔ латиница
_RU_TO_LAT: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "yo",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "j",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "x",
    "ц": "c",
    "ч": "ch",
    "ш": "sh",
    "щ": "shh",
    "ъ": "''",
    "ы": "y",
    "ь": "'",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}

# более длинные замены первыми, чтобы «щ» не превратился в «sh»+«h»
_LAT_TO_RU_ORDERED: list[tuple[str, str]] = sorted(
    ((v, k) for k, v in _RU_TO_LAT.items()),
    key=lambda pair: -len(pair[0]),
)


def change_case(text: str, mode: CaseMode) -> str:
    """Изменить регистр текста.

    - upper: ПРОПИСНЫЕ
    - lower: строчные
    - sentence: первая буква предложения заглавная, остальное строчные
    - title: Каждое Слово С Заглавной
    - invert: иНВЕРТИРОВАТЬ регистр каждой буквы
    """
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    if mode == "invert":
        return "".join(ch.lower() if ch.isupper() else ch.upper() for ch in text)
    if mode == "title":
        return _title_case(text)
    if mode == "sentence":
        return _sentence_case(text)
    raise ValueError(f"unknown case mode: {mode}")


def _title_case(text: str) -> str:
    """Каждое слово с заглавной (слова разделяются пробелами/пунктуацией)."""
    parts: list[str] = []
    for chunk in re.split(r"(\s+)", text):
        if not chunk or chunk.isspace():
            parts.append(chunk)
            continue
        # первая буква слова — upper, остальное lower
        i = 0
        while i < len(chunk) and not chunk[i].isalpha():
            i += 1
        if i >= len(chunk):
            parts.append(chunk)
            continue
        head = chunk[:i]
        first = chunk[i].upper()
        rest = chunk[i + 1 :].lower()
        parts.append(head + first + rest)
    return "".join(parts)


def _sentence_case(text: str) -> str:
    """Как в предложениях: после .!? — заглавная, иначе строчные."""
    result: list[str] = []
    capitalize_next = True
    for ch in text:
        if ch.isalpha():
            if capitalize_next:
                result.append(ch.upper())
                capitalize_next = False
            else:
                result.append(ch.lower())
        else:
            result.append(ch)
            if ch in ".!?":
                capitalize_next = True
    return "".join(result)


def transliterate(text: str, direction: Literal["ru_en", "en_ru"] | None = None) -> str:
    """Транслит по ГОСТ 7.79-2000 (система Б).

    direction:
      - "ru_en" — кириллица → латиница
      - "en_ru" — латиница → кириллица
      - None — авто по преобладанию алфавита
    """
    if direction is None:
        ru = sum(1 for ch in text.lower() if ch in _RU_TO_LAT)
        lat = sum(1 for ch in text.lower() if "a" <= ch <= "z")
        direction = "ru_en" if ru >= lat else "en_ru"
    if direction == "ru_en":
        return _translit_ru_to_lat(text)
    return _translit_lat_to_ru(text)


def _translit_ru_to_lat(text: str) -> str:
    out: list[str] = []
    for ch in text:
        low = ch.lower()
        if low in _RU_TO_LAT:
            mapped = _RU_TO_LAT[low]
            out.append(mapped.upper() if ch.isupper() else mapped)
        else:
            out.append(ch)
    return "".join(out)


def _translit_lat_to_ru(text: str) -> str:
    lower = text.lower()
    out: list[str] = []
    i = 0
    while i < len(lower):
        matched = False
        for lat, ru in _LAT_TO_RU_ORDERED:
            if lower.startswith(lat, i):
                # регистр по первой букве исходного фрагмента
                src = text[i : i + len(lat)]
                out.append(ru.upper() if src[0].isupper() else ru)
                i += len(lat)
                matched = True
                break
        if not matched:
            out.append(text[i])
            i += 1
    return "".join(out)


def layout_convert_auto(text: str) -> str:
    """Переложить текст в «другую» раскладку (EN↔RU) по преобладанию алфавита."""
    ru = sum(1 for ch in text if "а" <= ch.lower() <= "я" or ch.lower() == "ё")
    en = sum(1 for ch in text if "a" <= ch.lower() <= "z")
    if ru >= en:
        return convert(text, "ru", "en")
    return convert(text, "en", "ru")


@dataclasses.dataclass(frozen=True)
class EditSpan:
    """Один фрагмент диффа: исходный ↔ исправленный."""

    start: int  # индекс в original
    end: int  # exclusive
    original: str
    replacement: str
    accepted: bool = True


def compute_edits(original: str, corrected: str) -> list[EditSpan]:
    """Простой пословный дифф для окна подтверждения.

    Разбивает оба текста по пробелам (сохраняя разделители), сопоставляет
    токены по порядку. Различающиеся слова дают EditSpan; одинаковые
    пропускаются. Если длины токенов разные — «лишние» токены схлопываются
    в один span в конце.
    """
    if original == corrected:
        return []

    # токены: слова и разделители отдельно, чтобы индексы были точными
    def tokenize(s: str) -> list[tuple[int, int, str]]:
        """Список (start, end, token)."""
        tokens: list[tuple[int, int, str]] = []
        for m in re.finditer(r"\S+|\s+", s):
            tokens.append((m.start(), m.end(), m.group()))
        return tokens

    o_toks = tokenize(original)
    c_toks = tokenize(corrected)
    edits: list[EditSpan] = []
    i = j = 0
    while i < len(o_toks) and j < len(c_toks):
        os, oe, ot = o_toks[i]
        _, _, ct = c_toks[j]
        if ot == ct:
            i += 1
            j += 1
            continue
        # пропускаем чисто-пробельные различия как одну правку только если оба не пробел
        if ot.isspace() and ct.isspace():
            if ot != ct:
                edits.append(EditSpan(os, oe, ot, ct))
            i += 1
            j += 1
            continue
        edits.append(EditSpan(os, oe, ot, ct))
        i += 1
        j += 1

    # хвост original
    while i < len(o_toks):
        os, oe, ot = o_toks[i]
        edits.append(EditSpan(os, oe, ot, ""))
        i += 1
    # хвост corrected — привязываем к концу original
    while j < len(c_toks):
        _, _, ct = c_toks[j]
        end = len(original)
        edits.append(EditSpan(end, end, "", ct))
        j += 1

    return edits


def apply_edits(original: str, edits: list[EditSpan]) -> str:
    """Применить только accepted-правки (справа налево, чтобы индексы не съезжали).

    Правки с одинаковой позицией (вставки хвоста диффа) применяются в
    обратном порядке списка — так фрагменты оказываются в исходном порядке.
    """
    accepted = [edit for edit in edits if edit.accepted]
    result = original
    for index in sorted(range(len(accepted)), key=lambda i: (-accepted[i].start, -i)):
        edit = accepted[index]
        result = result[: edit.start] + edit.replacement + result[edit.end :]
    return result
