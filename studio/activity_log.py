"""A rolling activity history for one emulator window."""
from PySide6.QtCore import QTime, Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextDocument, QTextOption
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout

from .design import button, label


class ActivityLog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('Activity log')
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.resize(760, 470)
        self.setMinimumSize(440, 270)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search activity')
        self.search.setAccessibleName('Search activity')
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search, 1)
        self.previous = button('Previous', lambda: self.find(backwards=True))
        self.next = button('Next', self.find)
        top.addWidget(self.previous)
        top.addWidget(self.next)
        layout.addLayout(top)

        self.log = QPlainTextEdit()
        self.log.setObjectName('files')
        self.log.setAccessibleName('Activity log')
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1500)
        self.log.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.addWidget(self.log, 1)

        bottom = QHBoxLayout()
        self.status = label('', 'saved')
        bottom.addWidget(self.status)
        bottom.addStretch()
        self.copy = button('Copy all', self.copy_text)
        self.clear = button('Clear', self.log.clear)
        close = button('Close', self.close, 'primary')
        for control in (self.previous, self.next, self.copy, self.clear, close):
            control.setAutoDefault(False)
            control.setFocusPolicy(Qt.StrongFocus)
        for control in (self.copy, self.clear, close):
            bottom.addWidget(control)
        layout.addLayout(bottom)

        self.search.textChanged.connect(lambda: self.find(restart=True))
        self.search.returnPressed.connect(self.find)
        self.log.copyAvailable.connect(
            lambda selected: self.copy.setText('Copy selection' if selected else 'Copy all'))
        self.log.textChanged.connect(self.update_actions)
        QShortcut(QKeySequence.Find, self, self.focus_search)
        QShortcut(QKeySequence.FindNext, self, self.find)
        QShortcut(QKeySequence.FindPrevious, self, lambda: self.find(backwards=True))
        self.update_actions()

    def record(self, phone: str, source: str, message: str):
        stamp = QTime.currentTime().toString('HH:mm:ss')
        entry = f'{stamp}  [{phone}]  {source}  {message}'
        scroll = self.log.verticalScrollBar()
        follow = (self.isVisible() and scroll.value() == scroll.maximum()
                  and not self.log.textCursor().hasSelection())
        # A soft line break keeps a multiline message in one bounded block.
        self.log.appendPlainText('\u2028'.join(entry.splitlines()))
        if follow:
            scroll.setValue(scroll.maximum())

    def update_actions(self):
        populated = not self.log.document().isEmpty()
        self.copy.setEnabled(populated)
        self.clear.setEnabled(populated)
        for control in (self.previous, self.next):
            control.setEnabled(populated and bool(self.search.text()))
        self.status.clear()

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def find(self, backwards=False, restart=False):
        self.update_actions()
        cursor = self.log.textCursor()
        if not self.next.isEnabled():
            cursor.clearSelection()
            self.log.setTextCursor(cursor)
            return
        flags = QTextDocument.FindBackward if backwards else QTextDocument.FindFlags()
        query = self.search.text()
        doc = self.log.document()
        match = doc.find(query, 0 if restart else cursor, flags)
        if match.isNull() and not restart:
            match = doc.find(query, doc.characterCount() - 1 if backwards else 0, flags)
        if match.isNull():
            self.status.setText('No matches')
            cursor.clearSelection()
            self.log.setTextCursor(cursor)
        else:
            self.log.setTextCursor(match)
            self.log.ensureCursorVisible()

    def copy_text(self):
        if self.log.textCursor().hasSelection():
            self.log.copy()
        else:
            QApplication.clipboard().setText(self.log.toPlainText())
