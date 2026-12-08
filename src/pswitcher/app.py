"""Точка входа приложения.

Пока это каркас: настройка логирования и проверка запуска.
Сборка сервисов и интерфейса подключается по плану (plan.md, issues #6-#18).
"""

import logging
import sys

from pswitcher import __version__

logger = logging.getLogger(__name__)


def setup_logging(level: int = logging.INFO) -> None:
    """Настроить корневое логирование приложения."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main() -> int:
    """Запустить приложение. Возвращает код завершения процесса."""
    setup_logging()
    app_logger = logging.getLogger("pswitcher")
    app_logger.info("P_Switcher %s запущен", __version__)
    app_logger.info("Каркас: функциональность подключается по этапам плана (plan.md)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
