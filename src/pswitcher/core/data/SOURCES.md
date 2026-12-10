# Источники офлайн-словарей

Все частотные словари проекта построены из корпусов OpenSubtitles 2018
через проект [FrequencyWords](https://github.com/hermitdave/FrequencyWords)
(данные — CC-BY-SA-4.0, код генератора — MIT).

| Файл | Что это | Источник |
|---|---|---|
| `en.txt` | английский, топ-50k | `content/2018/en/en_50k.txt` |
| `ru.txt` | русский, топ-50k | `content/2018/ru/ru_50k.txt` |
| `en_extra.txt` | английский, сверх топ-50k (частота ≥ 100) | `content/2018/en/en_full.txt` |
| `ru_extra.txt` | русский, сверх топ-50k (частота ≥ 100) | `content/2018/ru/ru_full.txt` |

Формат всех файлов: `<слово> <частота>`, lowercase, UTF-8. Базовые словари
(топ-50k) идут как есть; extra-словари отобраны скриптом
`tools/prepare_dictionaries.py`: только буквы своего алфавита, длина 2-40,
частота ≥ 100 (слова с меньшей частотой в субтитровых корпусах — в основном
имена, транслит и опечатки).

## Условия использования данных

Данные FrequencyWords распространяются по [CC-BY-SA-4.0](https://creativecommons.org/licenses/by-sa/4.0/):
при использовании списка слов нужно указывать источник (OpenSubtitles /
FrequencyWords) и распространять производные словари под той же лицензией.
Сама OpenSubtitles-выборка собрана из субтитров, размещённых их авторами
на opensubtitles.org; подробности — в репозитории FrequencyWords.

## Пересборка extra-словарей

```powershell
# из корня репозитория; файлы скачать по ссылкам из таблицы выше
python tools/prepare_dictionaries.py en_full.txt ru_full.txt
```

Скрипт читает базовые `en.txt`/`ru.txt`, отбрасывает уже покрытое и пишет
`en_extra.txt`/`ru_extra.txt` по частоте (по убыванию).
