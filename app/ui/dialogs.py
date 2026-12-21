"""Modal dialogs used by queue actions (Phase 3)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.i18n import Translator
from app.ui.widgets import repolish

#: Preset reasons from PRD §9.3 (stored as stable codes and localised on display).
PRESET_UNFOLLOW_REASONS: tuple[str, ...] = (
    "reason.not_in_suitable_list",
    "reason.inactive_public_data",
    "reason.duplicate_or_invalid",
    "reason.manual_unfollow_choice",
)
CUSTOM_REASON_VALUE = "custom"


class UnfollowReasonDialog(QDialog):
    """Ask for the unfollow suggestion reason before adding to the queue."""

    def __init__(self, translator: Translator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._translator = translator
        tr = translator.tr
        self.setWindowTitle(tr("dialog.unfollow_reason.title"))
        self.setModal(True)
        self.setMinimumWidth(470)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)

        self.title_label = QLabel(tr("dialog.unfollow_reason.title"))
        self.title_label.setObjectName("dialogTitle")
        self.title_label.setWordWrap(True)
        self.prompt_label = QLabel(tr("dialog.unfollow_reason.prompt"))
        self.prompt_label.setObjectName("muted")
        self.prompt_label.setWordWrap(True)
        self.reason_label = QLabel(tr("dialog.unfollow_reason.label"))
        self.reason_label.setObjectName("fieldLabel")

        self.reason_combo = QComboBox()
        for key in PRESET_UNFOLLOW_REASONS:
            self.reason_combo.addItem(tr(key), key)
        self.reason_combo.addItem(tr("dialog.unfollow_reason.custom_option"), CUSTOM_REASON_VALUE)
        self.reason_combo.currentIndexChanged.connect(self._on_reason_changed)

        self.custom_edit = QLineEdit()
        self.custom_edit.setPlaceholderText(tr("dialog.unfollow_reason.custom_placeholder"))
        self.custom_edit.setMaxLength(300)
        self.custom_edit.setVisible(False)
        self.custom_edit.textChanged.connect(self._on_custom_text_changed)

        self.error_label = QLabel(tr("dialog.unfollow_reason.error"))
        self.error_label.setObjectName("feedbackError")
        self.error_label.setVisible(False)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.cancel_button = QPushButton(tr("dialog.common.cancel"))
        self.cancel_button.setObjectName("secondaryButton")
        self.cancel_button.setCursor(self.cursor())
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button = QPushButton(tr("dialog.unfollow_reason.ok"))
        self.ok_button.setObjectName("primaryButton")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._on_accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)

        layout.addWidget(self.title_label)
        layout.addWidget(self.prompt_label)
        layout.addSpacing(2)
        layout.addWidget(self.reason_label)
        layout.addWidget(self.reason_combo)
        layout.addWidget(self.custom_edit)
        layout.addWidget(self.error_label)
        layout.addSpacing(4)
        layout.addLayout(buttons)

    # --------------------------------------------------------------- helpers
    def _is_custom(self) -> bool:
        return self.reason_combo.currentData() == CUSTOM_REASON_VALUE

    def _on_reason_changed(self, _index: int) -> None:
        self.custom_edit.setVisible(self._is_custom())
        self.error_label.setVisible(False)
        self._set_custom_invalid(False)
        if self._is_custom():
            self.custom_edit.setFocus()
        self.adjustSize()

    def _on_custom_text_changed(self, _text: str) -> None:
        if self.custom_edit.text().strip():
            self.error_label.setVisible(False)
            self._set_custom_invalid(False)

    def _set_custom_invalid(self, invalid: bool) -> None:
        self.custom_edit.setProperty("invalid", "true" if invalid else "false")
        repolish(self.custom_edit)

    def selected_reason(self) -> str:
        if self._is_custom():
            return self.custom_edit.text().strip()
        return str(self.reason_combo.currentData())

    def _on_accept(self) -> None:
        if not self.selected_reason():
            self.error_label.setVisible(True)
            self._set_custom_invalid(True)
            self.custom_edit.setFocus()
            return
        self.accept()


def ask_unfollow_reason(parent: QWidget | None, translator: Translator) -> str | None:
    """Show the dialog; return the selected reason code/text or ``None`` if cancelled."""
    dialog = UnfollowReasonDialog(translator, parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.selected_reason()
    return None


class ConfirmDialog(QDialog):
    """Generic confirmation dialog (used for destructive backup actions)."""

    def __init__(
        self,
        translator: Translator,
        *,
        title: str,
        message: str,
        confirm_label: str,
        danger: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._translator = translator
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(480)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("dialogTitle")
        self.title_label.setWordWrap(True)
        self.message_label = QLabel(message)
        self.message_label.setObjectName("muted")
        self.message_label.setWordWrap(True)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.cancel_button = QPushButton(translator.tr("dialog.common.cancel"))
        self.cancel_button.setObjectName("secondaryButton")
        self.cancel_button.setCursor(self.cursor())
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button = QPushButton(confirm_label)
        self.confirm_button.setObjectName("dangerButton" if danger else "primaryButton")
        self.confirm_button.setCursor(self.cursor())
        self.confirm_button.setDefault(True)
        self.confirm_button.clicked.connect(self.accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.confirm_button)

        layout.addWidget(self.title_label)
        layout.addWidget(self.message_label)
        layout.addSpacing(4)
        layout.addLayout(buttons)


def ask_confirmation(
    parent: QWidget | None,
    translator: Translator,
    *,
    title: str,
    message: str,
    confirm_label: str,
    danger: bool = False,
) -> bool:
    """Show a confirmation dialog and return ``True`` only if accepted."""
    dialog = ConfirmDialog(
        translator,
        title=title,
        message=message,
        confirm_label=confirm_label,
        danger=danger,
        parent=parent,
    )
    return dialog.exec() == QDialog.DialogCode.Accepted


__all__ = [
    "CUSTOM_REASON_VALUE",
    "PRESET_UNFOLLOW_REASONS",
    "ConfirmDialog",
    "UnfollowReasonDialog",
    "ask_confirmation",
    "ask_unfollow_reason",
]
