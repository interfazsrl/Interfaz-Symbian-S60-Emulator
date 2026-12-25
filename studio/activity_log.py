"""A rolling activity history for one emulator window."""

from PySide6.QtCore import Qt, QTime
from PySide6.QtGui import QKeySequence, QShortcut, QTextDocument, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from .design import button, label


class ActivityLog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Activity log")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.resize(760, 470)
        self.setMinimumSize(440, 270)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search activity")
        self.search.setAccessibleName("Search activity")
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search, 1)

        def findPreviousMatch():
            return self.find(backwards=True)

        self.previous = button("Previous", findPreviousMatch)
        self.next = button("Next", self.find)
        top.addWidget(self.previous)
        top.addWidget(self.next)
        layout.addLayout(top)

        self.log = QPlainTextEdit()
        self.log.setObjectName("files")
        self.log.setAccessibleName("Activity log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1500)
        self.log.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        layout.addWidget(self.log, 1)

        bottom = QHBoxLayout()
        self.status = label("", "saved")
        bottom.addWidget(self.status)
        bottom.addStretch()
        self.copy = button("Copy all", self.copyText)
        self.clear = button("Clear", self.log.clear)
        close = button("Close", self.close, "primary")
        for control in (self.previous, self.next, self.copy, self.clear, close):
            control.setAutoDefault(False)
            control.setFocusPolicy(Qt.StrongFocus)
        for control in (self.copy, self.clear, close):
            bottom.addWidget(control)
        layout.addLayout(bottom)

        def restartSearch():
            return self.find(restart=True)

        self.search.textChanged.connect(restartSearch)
        self.search.returnPressed.connect(self.find)

        def updateCopyLabel(selected):
            if selected:
                return self.copy.setText("Copy selection")
            else:
                return self.copy.setText("Copy all")

        self.log.copyAvailable.connect(updateCopyLabel)
        self.log.textChanged.connect(self.updateActions)
        QShortcut(QKeySequence.Find, self, self.focusSearch)
        QShortcut(QKeySequence.FindNext, self, self.find)

        def findPreviousFromShortcut():
            return self.find(backwards=True)

        QShortcut(QKeySequence.FindPrevious, self, findPreviousFromShortcut)
        self.updateActions()

    def record(self, phone: str, source: str, message: str):
        stamp = QTime.currentTime().toString("HH:mm:ss")
        entry = f"{stamp}  [{phone}]  {source}  {message}"
        scroll = self.log.verticalScrollBar()
        follow = (
            self.isVisible()
            and scroll.value() == scroll.maximum()
            and not self.log.textCursor().hasSelection()
        )
        # A soft line break keeps a multiline message in one bounded block.
        self.log.appendPlainText("\u2028".join(entry.splitlines()))
        if follow:
            scroll.setValue(scroll.maximum())

    def updateActions(self):
        populated = not self.log.document().isEmpty()
        self.copy.setEnabled(populated)
        self.clear.setEnabled(populated)
        for control in (self.previous, self.next):
            control.setEnabled(populated and bool(self.search.text()))
        self.status.clear()

    def focusSearch(self):
        self.search.setFocus()
        self.search.selectAll()

    def find(self, backwards=False, restart=False):
        self.updateActions()
        cursor = self.log.textCursor()
        if not self.next.isEnabled():
            cursor.clearSelection()
            self.log.setTextCursor(cursor)
            return
        if backwards:
            flags = QTextDocument.FindBackward
        else:
            flags = QTextDocument.FindFlags()
        query = self.search.text()
        doc = self.log.document()
        if restart:
            searchStart = 0
        else:
            searchStart = cursor
        match = doc.find(query, searchStart, flags)
        if match.isNull() and not restart:
            if backwards:
                wrapStart = doc.characterCount() - 1
            else:
                wrapStart = 0
            match = doc.find(query, wrapStart, flags)
        if match.isNull():
            self.status.setText("No matches")
            cursor.clearSelection()
            self.log.setTextCursor(cursor)
        else:
            self.log.setTextCursor(match)
            self.log.ensureCursorVisible()

    def copyText(self):
        if self.log.textCursor().hasSelection():
            self.log.copy()
        else:
            QApplication.clipboard().setText(self.log.toPlainText())
