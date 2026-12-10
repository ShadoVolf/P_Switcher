"""Подготовка расширенных офлайн-словарей из FrequencyWords (OpenSubtitles 2018).

Генерирует src/pswitcher/core/data/{en,ru}_extra.txt — слова с частотой
>= MIN_FREQ, не входящие в базовые словари {en,ru}.txt (топ-50k тех же
корпусов). Формат тот же: «<слово> <частота>» (lowercase).

Запуск из корня репозитория:
    python tools/prepare_dictionaries.py /путь/к/en_full.txt /путь/к/ru_full.txt

Исходники (лицензия CC-BY-SA-4.0, как и базовые словари):
    https://github.com/hermitdave/FrequencyWords
    content/2018/en/en_full.txt, content/2018/ru/ru_full.txt

Почему порог 100: топ-50k обоих корпусов заканчивается на частоте 159;
слова с частотой 100-159 — ещё уверенные слова (проверено выборкой),
ниже (20-49) начинается мусор субтитров: имена, транслит, опечатки.
"""

from __future__ import annotations

import sys
from pathlib import Path

#: минимальная частота включения в extra-словарь
MIN_FREQ = 100

#: минимальная/максимальная длина слова
MIN_LEN = 2
MAX_LEN = 40

_ROOT = Path(__file__).resolve().parent.parent
_DATA = _ROOT / "src" / "pswitcher" / "core" / "data"

_ALPHABETS: dict[str, set[str]] = {
    "en": set("abcdefghijklmnopqrstuvwxyz"),
    "ru": set("абвгдеёжзийклмнопрстуфхцчшщъыьэюя"),
}

_BASE_FILES = {"en": "en.txt", "ru": "ru.txt"}
_EXTRA_NAMES = {"en": "en_extra.txt", "ru": "ru_extra.txt"}


def parse(path: Path) -> dict[str, int]:
    """Прочитать список «<слово> <частота>» (плохие строки пропускаем)."""
    result: dict[str, int] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        result[parts[0].lower()] = max(result.get(parts[0].lower(), 0), int(parts[1]))
    return result


def build_extra(lang: str, full: dict[str, int], base: dict[str, int]) -> list[str]:
    """Слова частоты >= MIN_FREQ, не входящие в базу; отсортированы по частоте."""
    alpha = _ALPHABETS[lang]
    rows: list[tuple[int, str]] = []
    for word, freq in full.items():
        if word in base or freq < MIN_FREQ:
            continue
        if not (MIN_LEN <= len(word) <= MAX_LEN) or not set(word) <= alpha:
            continue
        rows.append((freq, word))
    rows.sort(key=lambda fw: (-fw[0], fw[1]))
    return [f"{word} {freq}" for freq, word in rows]


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"использование: {argv[0]} <en_full.txt> <ru_full.txt>", file=sys.stderr)
        return 2
    en_full_path, ru_full_path = Path(argv[1]), Path(argv[2])
    for lang, full_path in (("en", en_full_path), ("ru", ru_full_path)):
        base = parse(_DATA / _BASE_FILES[lang])
        full = parse(full_path)
        rows = build_extra(lang, full, base)
        out = _DATA / _EXTRA_NAMES[lang]
        out.write_text("\n".join(rows) + "\n", encoding="utf-8")
        print(
            f"{lang}: базовых {len(base):,}, полных {len(full):,}, "
            f"добавлено в {out.name}: {len(rows):,} слов "
            f"({out.stat().st_size / 1024:.0f} КБ)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
