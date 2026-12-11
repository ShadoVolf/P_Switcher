"""Признак удалённой сессии (RDP) для решения о WH_MOUSE_LL.

RDP-сессии помечаются GetSystemMetrics(SM_REMOTESESSION): ввод идёт
по сети, каждое событие мыши и так несёт задержку канала, а низко-
уровневый хук добавляет свою — все события мыши (включая движения)
проходят через колбэк хука прежде, чем попадут в приложение.

Dameware Mini Remote Control и другие средства, работающие в
консольной сессии, этот флаг не ставят: для них меню ПКМ нужно
держать выключенным (по умолчанию выключено) — тогда WH_MOUSE_LL
не ставится вовсе и на скорость мыши приложение не влияет (#39).
"""

from __future__ import annotations

import sys

#: GetSystemMetrics: сессия подключена через RDP
SM_REMOTESESSION = 0x1000


def is_remote_session() -> bool:
    """Текущая сессия — RDP (True); не Windows или ошибка — False.

    Вызывается при установке mouse-хука и в периодической сверке
    (раз в 30 с из GUI): чтение метрики — микросекунды, потоки не
    блокирует.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetSystemMetrics(SM_REMOTESESSION))
    except Exception:  # pragma: no cover — сбой метрики не роняет приложение
        return False
