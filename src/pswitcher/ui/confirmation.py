"""Окно подтверждения правок: «исходный ↔ исправленный», галочка на каждую.

Правки приходят из ядра списком EditSpan (дифф из textops.compute_edits —
AI-коррекция или офлайн-проверка опечаток). Каждая правка — отдельная
галочка: можно отклонить любые, результат пересчитывается мгновенно.
Без подтверждения (кнопка «Заменить») текст не меняется.

При слишком многих правках показывается предупреждение — окно открыто,
но решения не принимает: только ядро решает, что применять.
"""

from __future__ import annotations

import dataclasses

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pswitcher.core.textops import EditSpan, apply_edits

#: максимальная длина фрагмента в подписи галочки
_LABEL_MAX = 64


def _preview(text: str) -> str:
    """Короткий фрагмент для подписи правки (с многоточием)."""
    text = text.replace("\n", "\\n")
    if len(text) <= _LABEL_MAX:
        return text
    return text[: _LABEL_MAX - 3] + "..."


class ConfirmationDialog(QDialog):
    """Диалог подтверждения: галочки правок + живой предпросмотр результата."""

    def __init__(
        self,
        original: str,
        edits: list[EditSpan],
        *,
        too_many_edits: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._original = original
        # копии: флаг accepted меняется галочками и не затрагивает ядро
        self._edits = [dataclasses.replace(edit) for edit in edits]

        self.setWindowTitle("Подтверждение правок")
        self.setMinimumSize(680, 420)
        layout = QVBoxLayout(self)

        if too_many_edits:
            warning = QLabel(
                f"Предупреждение: слишком много правок ({len(edits)}) — "
                "проверьте каждую внимательно"
            )
            warning.setWordWrap(True)
            warning.setStyleSheet("color: #B85400; font-weight: bold;")
            layout.addWidget(warning)

        # исходный ↔ исправленный
        panes = QHBoxLayout()
        source_layout = QVBoxLayout()
        source_label = QLabel("Исходный текст:")
        source_layout.addWidget(source_label)
        self._source_view = QPlainTextEdit(original)
        self._source_view.setReadOnly(True)
        source_layout.addWidget(self._source_view)
        panes.addLayout(source_layout)

        result_layout = QVBoxLayout()
        result_label = QLabel("Результат (после применения отмеченных правок):")
        result_layout.addWidget(result_label)
        self._result_view = QPlainTextEdit()
        self._result_view.setReadOnly(True)
        result_layout.addWidget(self._result_view)
        panes.addLayout(result_layout)
        layout.addLayout(panes)

        layout.addWidget(QLabel("Правки (снимите галочку, чтобы отклонить):"))
        layout.addWidget(self._build_edits_list())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Заменить")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(
            "Оставить как есть"
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._refresh()

    # --- правки ---

    def _build_edits_list(self) -> QScrollArea:
        """Прокручиваемый список галочек правок."""
        container = QWidget()
        grid = QGridLayout(container)
        grid.setContentsMargins(0, 0, 0, 0)
        for row, edit in enumerate(self._edits):
            checkbox = QCheckBox(self._edit_label(edit))
            checkbox.setChecked(edit.accepted)
            checkbox.toggled.connect(
                lambda checked, index=row: self._set_edit_accepted(index, checked)
            )
            grid.addWidget(checkbox, row, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(container)
        scroll.setMaximumHeight(140)
        return scroll

    @staticmethod
    def _edit_label(edit: EditSpan) -> str:
        """Подпись правки: что на что меняется."""
        if edit.original and edit.replacement:
            return f"«{_preview(edit.original)}» -> «{_preview(edit.replacement)}»"
        if edit.original:
            return f"«{_preview(edit.original)}» — удалить"
        return f"вставить «{_preview(edit.replacement)}»"

    def _set_edit_accepted(self, index: int, accepted: bool) -> None:
        self._edits[index] = dataclasses.replace(self._edits[index], accepted=accepted)
        self._refresh()

    def _refresh(self) -> None:
        """Пересчитать предпросмотр результата по отмеченным правкам."""
        self._result_view.setPlainText(self.applied_text())

    # --- результат ---

    def applied_text(self) -> str:
        """Текст с применёнными (отмеченными) правками."""
        return apply_edits(
            self._original, [edit for edit in self._edits if edit.accepted]
        )

    def applied_edits_count(self) -> int:
        """Сколько правок отмечено."""
        return sum(1 for edit in self._edits if edit.accepted)
