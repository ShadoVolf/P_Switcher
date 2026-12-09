"""Точка входа приложения.

Собирает Runtime (настройки + ядро + хоткеи) и запускает хук клавиатуры.
UI (трей, окна) подключается на этапе 5 плана; до него процесс живёт
в консоли и реагирует на горячие клавиши.
"""

from __future__ import annotations

import logging
import sys
import time

from pswitcher import __version__

logger = logging.getLogger(__name__)


def setup_logging(level: int = logging.INFO) -> None:
    """Настроить корневое логирование приложения (без текста пользователя)."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main() -> int:
    """Запустить приложение. Возвращает код завершения процесса."""
    setup_logging()
    logger.info("P_Switcher %s запущен", __version__)

    if sys.platform != "win32":
        logger.error(
            "P_Switcher работает только на Windows 10/11 x64 "
            "(ядро и тесты кроссплатформенны)"
        )
        return 1

    from pswitcher.core.settings import Settings
    from pswitcher.core.spellcheck import make_spellchecker
    from pswitcher.runtime import Runtime, default_settings_path

    settings_path = default_settings_path()
    settings = Settings.load(settings_path)
    spellchecker = make_spellchecker(
        settings.spellcheck.service,
        languagetool_url=settings.spellcheck.languagetool_url,
        disable_style=settings.spellcheck.languagetool_disable_style,
    )
    runtime = Runtime(
        settings, settings_path=settings_path, spellchecker=spellchecker
    )
    try:
        runtime.start()
    except RuntimeError as exc:
        logger.error("не удалось запустить хук: %s", exc)
        return 1

    logger.info("горячие клавиши активны; Ctrl+C в консоли — выход")
    try:
        while runtime.is_running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        logger.info("остановка по Ctrl+C")
    finally:
        runtime.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
