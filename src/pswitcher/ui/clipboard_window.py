"""Окно буфера обмена и шаблонов (Ctrl+`): история, поиск, вставка.

История: текст и изображения, поиск по подстроке, закрепление (*),
удаление, множественный выбор; запись истории ведёт опрос в приложении
(win/clipboard.ClipboardHistory, менеджеры паролей исключены).

Шаблоны: имя + текст с подстановками {date}/{time}/{datetime} + хоткей;
вставка — через runtime.insert_template (Ctrl+V после закрытия окна,
когда фокус вернётся в вызвавшее приложение).
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from pswitcher.core.templates import TemplateEntry
from pswitcher.runtime import Runtime
from pswitcher.win import clipboard
from pswitcher.win.clipboard import ClipboardHistory, HistoryEntry
from pswitcher.win.manual_ops import send_paste

#: задержка перед Ctrl+V (фокус должен вернуться в вызвавшее приложение)
PASTE_DELAY_MS = 200

_PIN_MARK = "*"


def _entry_icon(entry: HistoryEntry) -> QIcon | None:
    """Миниатюра изображения (None — для текста)."""
    if entry.kind != "image" or not entry.image_bytes:
        return None
    bmp = clipboard.dib_to_bmp_bytes(entry.image_bytes)
    if bmp is None:
        return None
    image = QImage()
    if not image.loadFromData(bmp, "BMP"):
        return None
    return QIcon(QPixmap.fromImage(image.scaled(28, 28)))


class ClipboardWindow(QDialog):
    """Окно Ctrl+`: вкладки «История» и «Шаблоны», вставка выбранных."""

    def __init__(
        self,
        runtime: Runtime,
        history: ClipboardHistory,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime = runtime
        self._history = history
        self._visible_entries: list[HistoryEntry] = []

        self.setWindowTitle("Буфер обмена и шаблоны")
        self.resize(560, 460)
        layout = QVBoxLayout(self)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Поиск по истории...")
        self._search.textChanged.connect(self.refresh)
        layout.addWidget(self._search)

        self._tabs = QTabWidget()
        layout.addWidget(self._tabs)
        self._history_list = QListWidget()
        self._history_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self._history_list.itemDoubleClicked.connect(lambda _item: self.insert_selected())
        self._tabs.addTab(self._history_list, "История")
        self._templates_list = QListWidget()
        self._templates_list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self._templates_list.itemDoubleClicked.connect(lambda _item: self.insert_selected())
        self._tabs.addTab(self._templates_list, "Шаблоны")

        buttons_row = QHBoxLayout()
        insert_btn = QPushButton("Вставить")
        insert_btn.setDefault(True)
        insert_btn.clicked.connect(self.insert_selected)
        buttons_row.addWidget(insert_btn)
        copy_btn = QPushButton("Копировать")
        copy_btn.clicked.connect(self.copy_selected)
        buttons_row.addWidget(copy_btn)
        pin_btn = QPushButton("Закрепить/Открепить")
        pin_btn.clicked.connect(self.toggle_pin_selected)
        buttons_row.addWidget(pin_btn)
        delete_btn = QPushButton("Удалить")
        delete_btn.clicked.connect(self.delete_selected)
        buttons_row.addWidget(delete_btn)
        clear_btn = QPushButton("Очистить историю")
        clear_btn.clicked.connect(self._clear_history)
        buttons_row.addWidget(clear_btn)
        layout.addLayout(buttons_row)

        self._status = QLabel("")
        layout.addWidget(self._status)

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.reject)
        layout.addWidget(close_box)

        self.refresh()

    # --- отображение ---

    def refresh(self) -> None:
        """Перезаполнить списки по текущей истории и шаблонам."""
        self._refresh_history()
        self._refresh_templates()

    def _refresh_history(self) -> None:
        self._history_list.clear()
        self._visible_entries = self._history.search(self._search.text())
        for entry in self._visible_entries:
            mark = _PIN_MARK + " " if entry.pinned else ""
            item = QListWidgetItem(f"{mark}{entry.preview()}")
            icon = _entry_icon(entry)
            if icon is not None:
                item.setIcon(icon)
            item.setToolTip(f"{entry.source_process or '?'} - {self._format_time(entry)}")
            self._history_list.addItem(item)

    def _refresh_templates(self) -> None:
        self._templates_list.clear()
        for template in self._runtime.settings.templates:
            hotkey = f"  [{template.hotkey}]" if template.hotkey else ""
            self._templates_list.addItem(
                QListWidgetItem(f"{template.name}{hotkey} — {template.body[:60]}")
            )

    @staticmethod
    def _format_time(entry: HistoryEntry) -> str:
        return datetime.fromtimestamp(entry.timestamp).strftime("%d.%m %H:%M")

    # --- действия ---

    def _selected_entries(self) -> list[HistoryEntry]:
        return [
            self._visible_entries[row.row()]
            for row in self._history_list.selectedIndexes()
            if row.row() < len(self._visible_entries)
        ]

    def _selected_templates(self) -> list[TemplateEntry]:
        templates = self._runtime.settings.templates
        return [
            templates[row.row()]
            for row in self._templates_list.selectedIndexes()
            if row.row() < len(templates)
        ]

    def insert_selected(self) -> None:
        """Вставить выбранные записи/шаблоны в вызвавшее приложение.

        После закрытия окна фокус возвращается в предыдущее приложение;
        вставка откладывается на PASTE_DELAY_MS, Ctrl+V уходит через порт.
        """
        inserted = 0
        # шаблоны: подстановки делаются в момент вставки
        for template in reversed(self._selected_templates()):
            QTimer.singleShot(
                PASTE_DELAY_MS,
                lambda name=template.name: self._runtime.insert_template(name),
            )
            inserted += 1
        for entry in reversed(self._selected_entries()):
            if entry.kind == "text" and entry.text:
                ok = clipboard.set_text(entry.text)
            elif entry.kind == "image" and entry.image_bytes:
                ok = clipboard.set_dib(entry.image_bytes)
            else:
                continue
            if ok:
                QTimer.singleShot(
                    PASTE_DELAY_MS, lambda text=entry: self._paste_entry(text)
                )
                inserted += 1
        if inserted == 0:
            self._status.setText("Ничего не выбрано")
            return
        self.accept()

    def _paste_entry(self, entry: HistoryEntry) -> None:
        """Ctrl+V в вызвавшее приложение (выполняется по таймеру после закрытия)."""
        if entry.kind == "text" and entry.text:
            self._runtime.paste_text(entry.text)
        elif entry.kind == "image" and entry.image_bytes:
            # изображение уже в буфере (set_dib) — нужен только Ctrl+V
            send_paste()

    def copy_selected(self) -> None:
        """Положить выбранные записи обратно в буфер обмена."""
        entries = self._selected_entries()
        if not entries:
            self._status.setText("Ничего не выбрано")
            return
        done = 0
        for entry in reversed(entries):
            if self._copy_entry(entry):
                done += 1
        self._status.setText(f"Скопировано: {done}")

    def _copy_entry(self, entry: HistoryEntry) -> bool:
        """Записать одну запись обратно в буфер обмена."""
        if entry.kind == "text" and entry.text:
            return clipboard.set_text(entry.text)
        if entry.kind == "image" and entry.image_bytes:
            return clipboard.set_dib(entry.image_bytes)
        return False

    def toggle_pin_selected(self) -> None:
        for entry in self._selected_entries():
            self._history.toggle_pin(entry)
        self._refresh_history()

    def delete_selected(self) -> None:
        for entry in self._selected_entries():
            self._history.delete_entry(entry)
        self._refresh_history()

    def _clear_history(self) -> None:
        self._history.clear()
        self._refresh_history()

    def selection_empty(self) -> bool:
        """True, если ничего не выбрано (используется в тестах UI)."""
        return not self._history_list.selectedIndexes() and not (
            self._templates_list.selectedIndexes()
        )
