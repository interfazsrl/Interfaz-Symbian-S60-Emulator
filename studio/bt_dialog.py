"""Bluetooth file exchange. A received name is never used as a path."""

import re
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QListWidget,
    QSizePolicy,
    QVBoxLayout,
)

from .design import button, label, panel

LIMIT = 16 * 1024 * 1024


def displayName(name):
    name = "".join(character for character in name if character.isprintable())
    name = re.sub(r'[<>:"/\\|?*]', "_", name).strip(" .")[:110].rstrip(" .")
    if not name or re.match(r"^(CON|PRN|NUL|AUX|COM[0-9]|LPT[0-9]) *(\.|$)", name, re.I):
        return "Bluetooth file"
    return name


class WindowsJob(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, func, *args):
        super().__init__()
        self.func, self.args = func, args

    def run(self):
        try:
            self.result.emit(self.func(*self.args))
        except Exception as errorDetails:
            self.failed.emit(str(errorDetails))


class BluetoothDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Bluetooth files")
        self.resize(536, 412)
        self.setMinimumWidth(462)
        self.host = parent
        self.pending = []
        self.job = None
        self.setSizeGripEnabled(True)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(10)
        row = QHBoxLayout()
        self.title = label("", "title")
        self.title.setWordWrap(True)
        row.addWidget(self.title, 1)
        self.status = label("", "saved")
        row.addWidget(self.status)
        box.addLayout(row)
        row = QHBoxLayout()
        self.upload = button("Send to phone", self.choose, "primary")
        self.upload.setToolTip("Up to 16 MB per file")
        row.addWidget(self.upload)
        row.addStretch()
        self.peer = button("Open another virtual phone", parent.secondPhone)
        self.peer.setToolTip("Open a different profile in a new window")
        row.addWidget(self.peer)
        box.addLayout(row)
        box.addSpacing(6)
        box.addWidget(label("RECEIVED FROM SYMBIAN", "kicker"))
        self.list = QListWidget()
        self.list.setMinimumHeight(72)
        self.list.setTextElideMode(Qt.ElideNone)
        box.addWidget(self.list, 1)
        self.list.currentRowChanged.connect(self.updateButtons)
        row = QHBoxLayout()
        self.save = button("Save as...", self.saveReceived)
        self.remove = button("Discard", self.discard)
        self.forward = button("Forward to device...", self.forwardSelected)
        row.addWidget(self.save)
        row.addWidget(self.forward)
        row.addStretch()
        row.addWidget(self.remove)
        box.addLayout(row)
        rule = panel("rule")
        rule.setFixedHeight(1)
        box.addWidget(rule)
        row = QHBoxLayout()
        self.receive = button("Receive on host", self.receiveWindows)
        self.receive.setToolTip("Receive a file from a physical device")
        row.addWidget(self.receive)
        row.addWidget(button("Host Bluetooth settings", self.windowsSettings))
        row.addStretch()
        row.addWidget(button("Close", self.close))
        box.addLayout(row)
        self.note = label("")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.note.hide()
        box.addWidget(self.note)
        self.refresh()

    def feedback(self, text):
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def windowsSettings(self):
        if not QDesktopServices.openUrl(QUrl("ms-settings:bluetooth")):
            self.feedback("Open Bluetooth settings on the host.")

    def refresh(self):
        worker = self.host.worker
        self.title.setText(self.host.phone.displayName)
        self.peer.setEnabled(self.host.canOpenPeer())
        enabled = bool(
            worker
            and worker.action == "run"
            and not worker.stopping
            and getattr(worker, "bluetooth", False)
        )
        if enabled:
            scan = getattr(worker, "btScan", 0)
        else:
            scan = 0
        self.upload.setEnabled(bool(scan & 2))
        if not self.host.hasBluetooth:
            messageText = "No Bluetooth driver"
        elif not enabled:
            if self.host.bluetooth.isChecked():
                messageText = "Phone off"
            else:
                messageText = "Bluetooth off"
        elif scan & 2:
            if scan & 1:
                visibilityLabel = "Visible"
            else:
                visibilityLabel = "Hidden"
            messageText = "Bluetooth on   /   " + visibilityLabel
        else:
            messageText = "Bluetooth off in Symbian"
        self.status.setText(messageText)
        self.updateButtons()

    def updateButtons(self):
        active = 0 <= self.list.currentRow() < len(self.pending)
        self.save.setEnabled(active)
        self.remove.setEnabled(active)
        self.forward.setEnabled(active and self.job is None)

    def choose(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Send to phone")
        if not filename:
            return
        path = Path(filename)
        try:
            if (
                len(path.name.encode("utf-16-be")) > 220
                or not path.is_file()
                or path.stat().st_size > LIMIT
            ):
                raise ValueError("Choose a file up to 16 MB with a name up to 110 characters.")
        except (ValueError, OSError) as errorDetails:
            self.feedback(str(errorDetails))
            return
        worker = self.host.worker
        if worker and not worker.stopping and worker.bluetooth and worker.btScan & 2:
            self.feedback("Waiting for the phone to accept the file...")
            worker.send("bt-upload", path)

    def incoming(self, name, data):
        name = displayName(name)
        if (
            len(self.pending) >= 16
            or sum(len(queuedData) for _, queuedData in self.pending) + len(data) > LIMIT * 4
        ):
            self.feedback("Inbox full. Save the file or cancel to discard it.")
            self.saveData(name, data)
            return
        self.pending.append((name, data))
        self.list.addItem(f"{name}    /    {len(data):,} bytes")
        self.list.setCurrentRow(len(self.pending) - 1)
        self.feedback("")
        self.refresh()
        self.show()
        self.raise_()

    def discard(self):
        itemIndex = self.list.currentRow()
        if itemIndex >= 0:
            self.pending.pop(itemIndex)
            self.list.takeItem(itemIndex)
        self.updateButtons()

    def saveReceived(self):
        itemIndex = self.list.currentRow()
        name, data = self.pending[itemIndex]
        if self.saveData(name, data):
            self.list.setCurrentRow(itemIndex)
            self.discard()

    def saveData(self, name, data):
        filename, _ = QFileDialog.getSaveFileName(self, "Save Bluetooth file", name)
        if not filename:
            return
        out = QSaveFile(filename)
        if not out.open(QIODevice.WriteOnly) or out.write(data) != len(data) or not out.commit():
            self.feedback("Could not save this file. " + out.errorString())
            return
        self.feedback("")
        return True

    def receiveWindows(self):
        from .bt_windows import receiveFile

        try:
            receiveFile()
        except (OSError, ValueError) as errorDetails:
            self.feedback(str(errorDetails))

    def forwardSelected(self):
        from .bt_windows import pairedDevices

        name, data = self.pending[self.list.currentRow()]
        self.feedback("Checking paired devices...")
        self.toForward = name, data
        self.runJob(pairedDevices, self.pick)

    def runJob(self, func, success, *args):
        job = self.job = WindowsJob(func, *args)
        self.updateButtons()
        job.result.connect(success)
        job.failed.connect(self.feedback)
        job.finished.connect(self.idle)
        job.start()

    def idle(self):
        if self.job is self.sender():
            self.job = None
            self.updateButtons()
        self.sender().deleteLater()

    def pick(self, devices):
        from .bt_windows import sendFile

        name, data = self.toForward
        self.toForward = None
        if not devices:
            self.feedback("Pair a device in Host Bluetooth settings.")
            return
        dialogWindow = QDialog(self)
        dialogWindow.setWindowTitle("Forward to device")
        box = QVBoxLayout(dialogWindow)
        filename = label(name, "stepHeading")
        filename.setWordWrap(True)
        box.addWidget(filename)
        options = QComboBox()
        for title, peerAddress in devices:
            options.addItem(f"{title}  ({peerAddress & 65535:04X})", peerAddress)
        box.addWidget(options)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("Cancel", dialogWindow.reject))
        row.addWidget(button("Send file", dialogWindow.accept, "primary"))
        box.addLayout(row)
        if dialogWindow.exec() == QDialog.Accepted:
            self.feedback("Sending via host Bluetooth...")
            self.runJob(sendFile, self.sent, options.currentData(), name, data)
        else:
            self.feedback("")

    def sent(self, result):
        self.feedback("File sent.")
