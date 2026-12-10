"""Пользовательский словарь: файлы en.txt / ru.txt в каталоге словарей.

Формат совпадает со встроенными словарями — строки «<слово> <частота>»;
файлы подхватываются детектором через merge_user_frequencies и
складываются со встроенными частотами. Слова, добавленные через
отбор LLM, получают высокую частоту, чтобы считаться «реальными».
"""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path

from pswitcher.core.layout import Language

logger = logging.getLogger(__name__)

#: имя каталога словарей по умолчанию (рядом с config.json)
DEFAULT_DICT_DIRNAME = "dicts"

#: частота новых слов: выше словаря субтитров, чтобы детектор считал
#: слово «реальным» и офлайн-корректор предлагал его первым
NEW_WORD_FREQUENCY = 1_000_000


@dataclasses.dataclass(frozen=True)
class WordAddResult:
    """Итог добавления слова в словарь (для меню и окна настроек)."""

    ok: bool
    word: str = ""
    #: "ru" | "en" — в какой словарь записано
    lang: str = ""
    #: человекочитаемое пояснение (успех или причина отказа)
    detail: str = ""


def default_dict_dir(settings_path: Path | None) -> Path:
    """Каталог пользовательских словарей по умолчанию.

    Рядом с config.json (portable-режим: <каталог программы>/dicts),
    без файла настроек — ~/P_Switcher/dicts.
    """
    if settings_path is not None:
        return settings_path.parent / DEFAULT_DICT_DIRNAME
    return Path.home() / "P_Switcher" / DEFAULT_DICT_DIRNAME


def add_word(
    dict_dir: Path | str,
    lang: Language,
    word: str,
    frequency: int = NEW_WORD_FREQUENCY,
) -> bool:
    """Добавить слово в <dict_dir>/<lang>.txt (строка «слово частота»).

    Дубликаты не пишутся (сравнение по нижнему регистру). Возвращает
    True, если слово новое и записано, False — если дубликат, пустое
    слово или файл не читается (тогда файл не перезаписывается).
    """
    word = word.strip().lower()
    if not word:
        return False
    path = Path(dict_dir) / f"{lang}.txt"
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            logger.warning("не удалось прочитать словарь %s", path)
            return False
        for line in text.splitlines():
            parts = line.split()
            if parts and parts[0] == word:
                return False  # уже есть
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{word} {frequency}\n")
    except OSError as exc:
        logger.warning("не удалось записать слово в словарь %s: %s", path, exc)
        return False
    return True


def list_words(dict_dir: Path | str, lang: Language) -> list[str]:
    """Слова пользовательского словаря языка (для интерфейса и тестов)."""
    path = Path(dict_dir) / f"{lang}.txt"
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return [parts[0] for line in text.splitlines() if (parts := line.split())]
