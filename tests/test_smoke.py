"""Проверка целостности каркаса: версия и импортируемость пакетов."""

import pswitcher


def test_version() -> None:
    """Версия пакета соответствует 0.1.0."""
    assert pswitcher.__version__ == "0.1.0"


def test_subpackages_importable() -> None:
    """Все три слоя проекта импортируются без побочных эффектов."""
    import pswitcher.core  # noqa: F401
    import pswitcher.ui  # noqa: F401
    import pswitcher.win  # noqa: F401
