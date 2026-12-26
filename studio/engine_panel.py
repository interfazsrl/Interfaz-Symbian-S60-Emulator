"""Local verification results shared by startup and phone actions."""

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .design import button, label, night, themeCss
from .devices import PHONES
from .environment import compare
from .runner import warmEngine


def summary(rows):
    counts = {}
    for row in rows:
        counts[row.state] = counts.get(row.state, 0) + 1
    if counts.get("Failed"):
        return "Engine check failed"
    if counts.get("Different"):
        count = counts["Different"]
        if count == 1:
            return "1 difference"
        return f"{count} differences"
    if counts.get("Unknown"):
        return "Incomplete check"
    if counts.get("Pending"):
        return "Partial check"
    return "Matches reference"


def displayValue(value):
    if len(value) == 64:
        return value[:16] + "…"
    return value.removeprefix("Windows ")


def statusOrder(row):
    return {"Failed": 0, "Different": 1, "Unknown": 2}.get(row.state, 3)


class EngineDialog(QDialog):
    def __init__(self, host, retry):
        super().__init__(host)
        self.setWindowTitle("Engine check")
        self.resize(820, 620)
        self.setMinimumSize(580, 360)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)
        self.title = label("", "title")
        layout.addWidget(self.title)
        self.problem = label("", "saved")
        self.problem.setWordWrap(True)
        self.problem.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.problem)
        self.table = QTreeWidget()
        self.table.setHeaderLabels(["Component", "Reference", "This PC", "Status"])
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setUniformRowHeights(True)
        self.table.setStyleSheet("QTreeView::item { padding: 4px 2px; }")
        header = self.table.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setMinimumSectionSize(96)
        layout.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.retry = button("Check now", retry)
        footer.addWidget(self.retry)
        footer.addStretch()
        footer.addWidget(button("Close", self.close))
        layout.addLayout(footer)

    def render(self, title, rows, errors, busy):
        if busy:
            self.title.setText("Checking engine…")
        else:
            self.title.setText(title)
        self.retry.setEnabled(not busy)
        self.problem.setText("\n".join(message[:360] for message in errors.values()))
        self.problem.setVisible(bool(errors))
        scroll = self.table.verticalScrollBar().value()
        self.table.clear()
        accent = QColor("#a2370e")
        if night():
            accent = QColor("#ff9c73")
        for row in sorted(rows, key=statusOrder):
            values = [row.name, row.reference, row.actual, row.state]
            item = QTreeWidgetItem([displayValue(value) for value in values])
            for index, value in enumerate(values):
                item.setToolTip(index, value.removeprefix("Windows "))
            if row.state in ("Different", "Failed", "Unknown"):
                item.setForeground(3, accent)
                font = item.font(3)
                font.setBold(True)
                item.setFont(3, font)
            self.table.addTopLevelItem(item)
        self.table.verticalScrollBar().setValue(scroll)


class EnginePanel(QObject):
    finished = Signal(dict, dict)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.facts = {}
        self.errors = {}
        self.busy = False
        self.dialog = None
        self.indicator = button("", self.open)
        self.indicator.setToolTip("Engine check")
        host.menuBar().setCornerWidget(self.indicator, Qt.TopRightCorner)
        self.indicator.hide()
        self.finished.connect(self.complete)

    def check(self, *, force=False):
        if self.busy:
            return
        self.busy = True
        self.refresh()
        started = warmEngine(PHONES, self.publish, force=force)
        if started is None:
            self.busy = False
            self.refresh()
            return
        self.host.used = self.host.used or started

    def retry(self):
        self.check(force=True)

    def publish(self, facts, errors):
        # The window can close while the background check is still finishing.
        try:
            self.finished.emit(facts, errors)
        except RuntimeError:
            return

    @Slot(dict, dict)
    def complete(self, facts, errors):
        self.busy = False
        self.facts = facts
        self.errors = errors
        self.refresh()

    @Slot(dict, dict)
    def receive(self, facts, errors):
        # A check of a single phone must not hide a fault in another family.
        for key in facts:
            self.errors.pop(key, None)
        self.errors.update(errors)
        self.facts.update(facts)
        self.refresh()

    def refresh(self):
        rows = compare(self.facts)
        title = summary(rows)
        warning = any(row.state in ("Different", "Failed", "Unknown") for row in rows)
        self.indicator.setStyleSheet(
            themeCss(
                "QPushButton { color: #a2370e; background: transparent; "
                "border: none; padding: 3px 12px; }"
                "QPushButton:hover { background: #ffe8de; }"
            )
        )
        if self.facts.get("acceleration") == "TCG":
            self.indicator.setText("TCG · " + title)
        elif title == "Engine check failed":
            self.indicator.setText(title)
        else:
            self.indicator.setText("Engine · " + title)
        self.indicator.setVisible(warning)
        if self.dialog is not None:
            self.dialog.render(title, rows, self.errors, self.busy)

    def open(self):
        if self.dialog is None:
            self.dialog = EngineDialog(self.host, self.retry)
        self.refresh()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def close(self):
        if self.dialog is not None:
            self.dialog.close()
