"""Shared virtual SIM settings."""
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from .design import button, label


DEFAULT_OPERATOR = 'Interfaz NET'


def operator_name(settings):
    value = settings.value('operatorName', '', type=str).strip()
    if not value.isprintable() or len(value.encode('utf-16-be')) > 32:
        return DEFAULT_OPERATOR
    return value or DEFAULT_OPERATOR


class OperatorDialog(QDialog):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle('Virtual SIM')
        self.setMinimumWidth(372)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label('Operator name', 'title'))
        self.name = QLineEdit(operator_name(settings))
        self.name.setMaxLength(16)
        self.name.setPlaceholderText(DEFAULT_OPERATOR)
        self.name.selectAll()
        layout.addWidget(self.name)
        actions = QHBoxLayout()
        actions.addWidget(button('Default', self.reset_name))
        actions.addStretch()
        actions.addWidget(button('Cancel', self.reject, 'subtle'))
        save = button('Save', self.accept, 'primary')
        save.setDefault(True)
        actions.addWidget(save)
        layout.addLayout(actions)

    def reset_name(self):
        self.name.setText(DEFAULT_OPERATOR)
        self.name.selectAll()
        self.name.setFocus()

    def accept(self):
        name = self.name.text().strip()
        if name and not name.isprintable():
            self.name.selectAll()
            self.name.setFocus()
            return
        self.settings.setValue('operatorName', name or DEFAULT_OPERATOR)
        self.settings.sync()
        super().accept()
