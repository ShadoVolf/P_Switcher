"""Шаблоны текста с подстановками {date}, {time}, {datetime}.

Шаблон — имя + текст + необязательный хоткей (спек «Ctrl+Alt+D»).
Подстановки распознаются регистронезависимо и заменяются на момент
вставки; неизвестные {плейсхолдеры} остаются как есть. Форматы:
{date} — 31.12.2026, {time} — 23:59, {datetime} — 31.12.2026 23:59.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import datetime

#: подстановки: имя (lower) -> формат strftime
PLACEHOLDER_FORMATS: dict[str, str] = {
    "date": "%d.%m.%Y",
    "time": "%H:%M",
    "datetime": "%d.%m.%Y %H:%M",
}

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_]+)\}")


@dataclasses.dataclass
class TemplateEntry:
    """Шаблон текста (хранится в настройках)."""

    #: имя в списках/меню (уникальность не обязательна, но желательна)
    name: str = "Шаблон"
    #: текст с плейсхолдерами {date}/{time}/{datetime}
    body: str = ""
    #: хоткей вставки («Ctrl+Alt+D») или None
    hotkey: str | None = None

    def render(self, now: datetime | None = None) -> str:
        """Текст с подставленными значениями на момент вставки."""
        return render_template_body(self.body, now)


def render_template_body(body: str, now: datetime | None = None) -> str:
    """Заменить {date}/{time}/{datetime} (регистронезависимо); остальное — как есть."""
    moment = now if now is not None else datetime.now()

    def _substitute(m: re.Match[str]) -> str:
        fmt = PLACEHOLDER_FORMATS.get(m.group(1).lower())
        return moment.strftime(fmt) if fmt else m.group(0)

    return _PLACEHOLDER_RE.sub(_substitute, body)


def template_action(name: str) -> str:
    """Имя действия матчера хоткеев для шаблона («template:Имя»)."""
    return f"template:{name}"


def parse_template_action(action: str) -> str | None:
    """Имя шаблона из действия матчера (None — действие не про шаблон)."""
    prefix = "template:"
    if action.startswith(prefix):
        return action[len(prefix) :]
    return None
