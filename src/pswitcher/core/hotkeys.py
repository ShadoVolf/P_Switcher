"""Горячие клавиши: модель, разбор строк-спеков, матчинг событий, конфликты.

Платформонезависимый слой: на вход — поток (kind, vk) от хука, на выход —
имя сработавшего действия. Правый Ctrl как одиночное нажатие обрабатывается
по отпусканию: срабатывает, только если во время удержания не было нажато
других клавиш и не были зажаты другие модификаторы.

Спек хоткея: части через «+», модификаторы слева, клавиша справа.
Примеры: «Pause», «Shift+Pause», «Ctrl+Alt+Insert», «RControl».
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from typing import Final

ModifierName = str  # "shift" | "ctrl" | "alt"

# --- VK-коды, используемые в хоткеях (WinUser.h) ---
VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_PAUSE = 0x13
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_INSERT = 0x2D
VK_DELETE = 0x2E
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_APPS = 0x5D
VK_NUMLOCK = 0x90
VK_SCROLL = 0x91
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_OEM_2 = 0xBF  # «/»
VK_OEM_3 = 0xC0  # «`» (тильца)
VK_OEM_MINUS = 0xBD
VK_OEM_PLUS = 0xBB

#: имена клавиш в спеках (регистронезависимо) -> VK
KEY_NAMES: Final[dict[str, int]] = {
    "backspace": VK_BACK,
    "bs": VK_BACK,
    "tab": VK_TAB,
    "enter": VK_RETURN,
    "return": VK_RETURN,
    "pause": VK_PAUSE,
    "capslock": VK_CAPITAL,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "space": VK_SPACE,
    "pgup": VK_PRIOR,
    "pageup": VK_PRIOR,
    "pgdn": VK_NEXT,
    "pagedown": VK_NEXT,
    "end": VK_END,
    "home": VK_HOME,
    "left": VK_LEFT,
    "up": VK_UP,
    "right": VK_RIGHT,
    "down": VK_DOWN,
    "insert": VK_INSERT,
    "ins": VK_INSERT,
    "delete": VK_DELETE,
    "del": VK_DELETE,
    "lwin": VK_LWIN,
    "rwin": VK_RWIN,
    "apps": VK_APPS,
    "numlock": VK_NUMLOCK,
    "scrolllock": VK_SCROLL,
    "lshift": VK_LSHIFT,
    "rshift": VK_RSHIFT,
    "lctrl": VK_LCONTROL,
    "lcontrol": VK_LCONTROL,
    "rctrl": VK_RCONTROL,
    "rcontrol": VK_RCONTROL,
    "lalt": VK_LMENU,
    "ralt": VK_RMENU,
    "shift": VK_SHIFT,
    "ctrl": VK_CONTROL,
    "alt": VK_MENU,
    "control": VK_CONTROL,
    "`": VK_OEM_3,
    "~": VK_OEM_3,
    "oem_3": VK_OEM_3,
    "backquote": VK_OEM_3,
    "-": VK_OEM_MINUS,
    "=": VK_OEM_PLUS,
    "/": VK_OEM_2,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    **{c: ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz"},
    **{str(d): 0x30 + d for d in range(10)},
}

#: модификаторы в спеках: имя -> каноническое имя
MODIFIER_ALIASES: Final[dict[str, ModifierName]] = {
    "shift": "shift",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
}

#: VK -> имя модификатора (левые и правые сливаются)
_VK_TO_MODIFIER: Final[dict[int, ModifierName]] = {
    VK_SHIFT: "shift",
    VK_LSHIFT: "shift",
    VK_RSHIFT: "shift",
    VK_CONTROL: "ctrl",
    VK_LCONTROL: "ctrl",
    VK_RCONTROL: "ctrl",
    VK_MENU: "alt",
    VK_LMENU: "alt",
    VK_RMENU: "alt",
}

_MODIFIER_VKS: Final[frozenset[int]] = frozenset(_VK_TO_MODIFIER)

#: VK -> красивое имя для to_spec()
_VK_DISPLAY: Final[dict[int, str]] = {
    VK_BACK: "Backspace",
    VK_TAB: "Tab",
    VK_RETURN: "Enter",
    VK_PAUSE: "Pause",
    VK_CAPITAL: "CapsLock",
    VK_ESCAPE: "Esc",
    VK_SPACE: "Space",
    VK_INSERT: "Insert",
    VK_DELETE: "Delete",
    VK_HOME: "Home",
    VK_END: "End",
    VK_PRIOR: "PageUp",
    VK_NEXT: "PageDown",
    VK_LEFT: "Left",
    VK_UP: "Up",
    VK_RIGHT: "Right",
    VK_DOWN: "Down",
    VK_LSHIFT: "LShift",
    VK_RSHIFT: "RShift",
    VK_LCONTROL: "LControl",
    VK_RCONTROL: "RControl",
    VK_LMENU: "LAlt",
    VK_RMENU: "RAlt",
    VK_LWIN: "LWin",
    VK_RWIN: "RWin",
    VK_APPS: "Apps",
    VK_OEM_3: "`",
    VK_OEM_MINUS: "-",
    VK_OEM_PLUS: "=",
    VK_OEM_2: "/",
}


_DISPLAY_MODS: Final[dict[str, str]] = {"shift": "Shift", "ctrl": "Ctrl", "alt": "Alt"}


class HotkeyError(ValueError):
    """Ошибка разбора или конфликта хоткея."""


@dataclasses.dataclass(frozen=True)
class Hotkey:
    """Сочетание: клавиша + набор модификаторов.

    solo_release: триггер — одиночное нажатие клавиши-модификатора
    (например, правого Ctrl); срабатывает при отпускании, если во время
    удержания не было других клавиш.
    """

    vk: int
    modifiers: frozenset[ModifierName] = frozenset()
    solo_release: bool = False

    @classmethod
    def parse(cls, spec: str) -> Hotkey:
        """Разобрать спек вида «Ctrl+Alt+Insert» / «Pause» / «RControl»."""
        spec = spec.strip()
        if not spec:
            raise HotkeyError("пустой спек хоткея")
        parts = [p.strip().lower() for p in spec.split("+")]
        if any(not p for p in parts):
            raise HotkeyError(f"пустая часть в спеке: {spec!r}")
        *mods, key = parts
        if key not in KEY_NAMES:
            raise HotkeyError(f"неизвестная клавиша: {key!r} (спек {spec!r})")
        vk = KEY_NAMES[key]
        modifiers: set[ModifierName] = set()
        for m in mods:
            if m not in MODIFIER_ALIASES:
                raise HotkeyError(f"неизвестный модификатор: {m!r} (спек {spec!r})")
            modifiers.add(MODIFIER_ALIASES[m])
        # клавиша-модификатор как триггер: только одиночное (solo) нажатие
        if vk in _MODIFIER_VKS:
            if modifiers:
                raise HotkeyError(
                    f"клавиша-модификатор с модификаторами не имеет смысла: {spec!r}"
                )
            return cls(vk=vk, modifiers=frozenset(), solo_release=True)
        return cls(vk=vk, modifiers=frozenset(modifiers))

    def to_spec(self) -> str:
        """Собрать канонический спек («Ctrl+Alt+Insert»)."""
        order = ["shift", "ctrl", "alt"]
        parts = [_DISPLAY_MODS[m] for m in sorted(self.modifiers, key=order.index)]
        name = _VK_DISPLAY.get(self.vk)
        if name is None:
            if 0x70 <= self.vk <= 0x87:
                name = f"F{self.vk - 0x6F}"
            elif 0x30 <= self.vk <= 0x39 or 0x41 <= self.vk <= 0x5A:
                name = chr(self.vk)
            else:
                name = f"VK_{self.vk:#x}"
        return "+".join([*parts, name])


def parse_hotkeys(specs: Mapping[str, str | None]) -> dict[str, Hotkey]:
    """Разобрать все спеки; None/пустые пропускаются (действие выключено).

    Бросает HotkeyError при первом невалидном спеке.
    """
    result: dict[str, Hotkey] = {}
    for action, spec in specs.items():
        if spec is None:
            continue
        hk = Hotkey.parse(spec)
        result[action] = hk
    return result


def find_conflicts(hotkeys: Mapping[str, Hotkey]) -> dict[str, list[str]]:
    """Найти действия с одинаковым сочетанием: {канонический спек: [действия...]}.

    Конфликт: два действия срабатывают на одно и то же сочетание.
    """
    by_spec: dict[str, list[str]] = {}
    for action, hk in hotkeys.items():
        by_spec.setdefault(hk.to_spec(), []).append(action)
    return {spec: actions for spec, actions in by_spec.items() if len(actions) > 1}


class HotkeyMatcher:
    """Сопоставляет поток клавиатурных событий с настроенными хоткеями.

    on_key(kind, vk) возвращает имя сработавшего действия или None.
    Внешние (injected) события должен отфильтровать вызывающий.
    """

    def __init__(self, hotkeys: Mapping[str, Hotkey] | None = None) -> None:
        self._hotkeys: dict[str, Hotkey] = dict(hotkeys or {})
        self._solo_hotkeys: dict[int, str] = {
            hk.vk: action
            for action, hk in self._hotkeys.items()
            if hk.solo_release
        }
        self._held: set[int] = set()
        self._solo_candidate: int | None = None
        self._solo_violated = False

    @property
    def hotkeys(self) -> dict[str, Hotkey]:
        return dict(self._hotkeys)

    def set_hotkeys(self, hotkeys: Mapping[str, Hotkey]) -> list[str]:
        """Заменить сочетания (применяется без перезапуска).

        Возвращает список конфликтующих спеков (см. find_conflicts);
        при конфликтах новое сочетание всё равно применяется — перехват
        конфликта делает вызывающий код (UI не даст сохранить).
        """
        self._hotkeys = dict(hotkeys)
        self._solo_hotkeys = {
            hk.vk: action for action, hk in self._hotkeys.items() if hk.solo_release
        }
        return [spec for spec in find_conflicts(self._hotkeys)]

    def _held_modifiers(self) -> set[ModifierName]:
        return {_VK_TO_MODIFIER[vk] for vk in self._held if vk in _VK_TO_MODIFIER}

    def on_key(self, kind: str, vk: int) -> str | None:
        """Обработать событие клавиатуры; вернуть действие при совпадении."""
        if vk in _MODIFIER_VKS:
            return self._on_modifier(kind, vk)
        return self._on_regular(kind, vk)

    def _on_regular(self, kind: str, vk: int) -> str | None:
        if kind != "down":
            self._held.discard(vk)
            return None
        if self._solo_candidate is not None:
            # во время удержания одиночного модификатора нажали другую клавишу
            self._solo_violated = True
        self._held.add(vk)
        held = self._held_modifiers()
        for action, hk in self._hotkeys.items():
            if hk.solo_release or hk.vk != vk:
                continue
            if hk.modifiers == held:
                return action
        return None

    def _on_modifier(self, kind: str, vk: int) -> str | None:
        if kind == "down":
            if self._solo_candidate is not None and vk != self._solo_candidate:
                # второй модификатор во время удержания одиночного
                self._solo_violated = True
            self._held.add(vk)
            if vk in self._solo_hotkeys and self._solo_candidate is None:
                other_mods = self._held_modifiers() - {_VK_TO_MODIFIER[vk]}
                if not other_mods:
                    self._solo_candidate = vk
                    self._solo_violated = False
            return None
        # keyup
        self._held.discard(vk)
        if self._solo_candidate == vk:
            candidate = self._solo_candidate
            self._solo_candidate = None
            violated = self._solo_violated
            self._solo_violated = False
            if not violated:
                # другие модификаторы всё ещё зажаты?
                remaining = self._held_modifiers() - {_VK_TO_MODIFIER[vk]}
                if not remaining:
                    return self._solo_hotkeys.get(candidate)
        return None


class SelectionToggler:
    """Повторное Shift+Pause возвращает предыдущую конвертацию.

    Хранит пару (исходный, конвертированный) последней операции;
    если новый текст совпадает с последним результатом — вернуть исходный.
    """

    def __init__(self) -> None:
        self._last: tuple[str, str] | None = None

    def reset(self) -> None:
        self._last = None

    def convert(self, text: str, converted: str) -> str:
        """Вернуть следующее состояние для `text` (обычно — конвертация)."""
        if self._last is not None and text == self._last[1]:
            original = self._last[0]
            self._last = None
            return original
        self._last = (text, converted)
        return converted
