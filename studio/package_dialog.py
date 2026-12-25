"""Choose one package and deliver it to active firmware profiles in order."""

import json
import shlex
import time
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .design import button, label
from .devices import PHONES, ROOT
from .runner import connect, publishHelper
from .variants import active

SIS = (".sis", ".sisx")
JAVA = (".jar", ".jad")
NO_TRANSFER = ("nokian70", "nokia7650", "nokia6630")


def delivery(phone, extension, copy=False):
    if not phone.engine or phone.engine in NO_TRANSFER:
        return "unavailable"
    if phone.legacy or extension in JAVA or copy:
        return "card"
    return "installer"


def targetText(count):
    if count > 1:
        return "Run the package after install on all the devices"
    else:
        return "Run the package"


class InstallJob(QThread):
    """Keep control and display responsive during upload and native prompts."""

    progress = Signal(str)

    def __init__(self, parent, session, path, launch):
        super().__init__(parent)
        self.session = session
        self.path = path
        self.launch = launch
        self.result = "Installation not confirmed"

    def run(self):
        try:
            self.result = self.deliver()
        except Exception as error:
            self.result = "Failed: " + str(error).split("\n", 1)[0][:180]

    def deliver(self):
        session = self.session
        with connect(required=self.path.stat().st_size) as ssh:
            with ssh.open_sftp() as sftp:
                sftp.get_channel().settimeout(30)
                publishHelper(sftp, ROOT / "studio_packages.py", "engine/studio_packages.py")
                if session.stopping:
                    return "Phone stopped"
                token = session.stage(ssh, self.path)
                try:
                    if session.stopping:
                        return "Phone stopped"
                    if self.launch:
                        launchFlag = "1"
                    else:
                        launchFlag = "0"
                    commandArguments = [
                        "python3",
                        "-B",
                        "-u",
                        "studio_packages.py",
                        session.instance,
                        token,
                        launchFlag,
                    ]
                    channel = ssh.get_transport().open_session()
                    with channel:
                        channel.set_combine_stderr(True)
                        channel.settimeout(900)
                        channel.exec_command("cd engine && " + shlex.join(commandArguments))
                        channel.shutdown_write()
                        stream = channel.makefile("rb")
                        for line in stream:
                            if line.startswith(b"STUDIO "):
                                self.progress.emit("Check the phone")
                                continue
                            if not line.startswith(b"{"):
                                continue
                            reply = json.loads(line)
                            if reply.get("error"):
                                raise RuntimeError(reply["error"])
                            return reply["result"]
                        raise RuntimeError("Phone disconnected.")
                finally:
                    # Normally removed by the phone helper. Also clean up when
                    # the connection failed between transfer and installation.
                    try:
                        sftp.remove("engine/build/instances/" + session.instance + "/" + token)
                    except OSError:
                        pass


def _tree(columns):
    view = QTreeWidget()
    view.setColumnCount(len(columns))
    view.setHeaderLabels(columns)
    view.setRootIsDecorated(False)
    view.setUniformRowHeights(True)
    view.setMinimumHeight(134)
    view.header().setStretchLastSection(False)
    view.header().setSectionResizeMode(0, QHeaderView.Stretch)
    for index in range(1, len(columns)):
        view.header().setSectionResizeMode(index, QHeaderView.ResizeToContents)
    return view


class PackageDialog(QDialog):
    def __init__(self, studio):
        super().__init__(studio)
        self.setWindowTitle("Install package")
        self.setSizeGripEnabled(True)
        self.setMinimumWidth(494)
        self.studio = studio
        self.phone = studio.phone
        self.path = None
        self.busy = False
        self.pending = []
        self.window = self.session = self.job = None
        self.boot = QTimer(self)
        self.boot.setInterval(250)
        self.boot.timeout.connect(self.checkBoot)
        self.rows = {}
        self.options = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 19, 21, 18)
        layout.setSpacing(13)
        layout.addWidget(label(self.phone.displayName + "   /   " + self.phone.code, "title"))

        fileRow = QHBoxLayout()
        self.file = QLineEdit()
        self.file.setPlaceholderText("Choose a package")
        self.file.setAccessibleName("Package")
        self.file.setReadOnly(True)
        fileRow.addWidget(self.file, 1)
        self.browse = button("Browse…", self.choose)
        fileRow.addWidget(self.browse)
        layout.addLayout(fileRow)
        self.more = QCheckBox("Also install this package on more devices")
        layout.addWidget(self.more)
        self.devices = _tree(("Device", "Firmware", "Method"))
        for phone in PHONES:
            if phone == self.phone or not phone.engine or not phone.state.is_file():
                continue
            row = QTreeWidgetItem(
                [phone.displayName + "   /   " + phone.code, active(phone)[0], ""]
            )
            row.setCheckState(0, Qt.Unchecked)
            self.devices.addTopLevelItem(row)
            row.setDisabled(delivery(phone, "") == "unavailable")
            self.options[phone] = row
        self.more.setEnabled(any(not item.isDisabled() for item in self.options.values()))
        self.devices.setVisible(False)
        layout.addWidget(self.devices, 1)
        self.runAfter = QCheckBox()
        layout.addWidget(self.runAfter)
        self.results = _tree(("Device", "Status"))
        self.results.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.results.hide()
        layout.addWidget(self.results, 1)
        self.note = label("", "saved")
        self.note.setWordWrap(True)
        self.note.hide()
        layout.addWidget(self.note)

        actions = QHBoxLayout()

        def copyPackagesToCard():
            return self.start(copy=True)

        self.copy = button(r"Copy to E:\Install", copyPackagesToCard)
        self.cancel = button("Close", self.reject, "subtle")
        self.install = button("Install", self.start, "primary")
        self.install.setMinimumWidth(94)
        for control in (self.copy, self.cancel, self.install, self.browse):
            control.setAutoDefault(False)
        actions.addWidget(self.copy)
        actions.addStretch()
        actions.addWidget(self.cancel)
        actions.addWidget(self.install)
        layout.addLayout(actions)
        self.more.toggled.connect(self.selectMore)
        self.runAfter.toggled.connect(self.updateChoices)
        self.devices.itemChanged.connect(self.updateChoices)
        studio.list.currentRowChanged.connect(self.phoneChanged)
        studio.installEventFilter(self)
        self.updateChoices()
        self.resize(540, self.sizeHint().height())

    def eventFilter(self, watched, event):
        if watched == self.studio and self.busy and event.type() == QEvent.Close:
            event.ignore()
            self.show()
            self.raise_()
            return True
        return super().eventFilter(watched, event)

    def phoneChanged(self):
        if not self.busy and self.studio.phone != self.phone:
            self.reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if self.busy:
            for phone in self.pending:
                self.setStatus(phone, "Skipped")
            self.pending.clear()
            self.cancel.setEnabled(False)
            return
        super().reject()

    def choose(self):
        if self.studio.worker:
            fileFilter = "Symbian packages (*.sis *.sisx)"
        else:
            fileFilter = "Apps and themes (*.sis *.sisx *.jar *.jad)"
        path, _ = QFileDialog.getOpenFileName(self, "Choose package", "", fileFilter)
        if path:
            self.setPackage(Path(path))

    def setPackage(self, path):
        self.path = path
        self.file.setText(path.name)
        self.file.setToolTip(str(path))
        self.results.hide()
        self.note.hide()
        self.updateChoices()

    def selectMore(self, enabled):
        self.devices.setVisible(enabled)
        self.updateChoices()
        self.resize(self.width(), self.sizeHint().height())

    def selected(self):
        phones = [self.phone]
        if self.more.isChecked():
            phones.extend(
                phone
                for phone, row in self.options.items()
                if row.checkState(0) == Qt.Checked and not row.isDisabled()
            )
        return phones

    def updateChoices(self):
        if self.path:
            ext = self.path.suffix.lower()
        else:
            ext = ""
        blocked = self.devices.blockSignals(True)
        try:
            for phone, row in self.options.items():
                route = delivery(phone, ext)
                row.setText(
                    2,
                    {"installer": "Installer", "card": "Card only", "unavailable": "No card"}[
                        route
                    ],
                )
        finally:
            self.devices.blockSignals(blocked)
        phones = self.selected()
        routes = {delivery(phone, ext) for phone in phones}
        self.runAfter.setText(targetText(len(phones)))
        native = routes == {"installer"}
        self.runAfter.setEnabled(native)
        if native:
            self.runAfter.setToolTip("")
        else:
            self.runAfter.setToolTip("A card transfer requires manual installation.")
        if not native:
            self.runAfter.setChecked(False)
        if routes == {"card"}:
            self.install.setText(r"Copy to E:\Install")
        else:
            self.install.setText("Install")
        self.install.setEnabled(bool(self.path) and "unavailable" not in routes)
        self.copy.setVisible(not self.studio.worker and "installer" in routes)
        self.copy.setEnabled(bool(self.path) and not self.runAfter.isChecked())

    def start(self, checked=False, *, copy=False):
        if self.busy or not self.path:
            return
        other = busyInstaller(self.studio)
        if other:
            other.show()
            other.raise_()
            return
        try:
            if self.path.suffix.lower() not in SIS + JAVA or not self.path.is_file():
                raise ValueError("Choose a SIS, SISX, JAR or JAD file.")
            size = self.path.stat().st_size
            if not 0 < size <= 268435456:
                raise ValueError("Choose a non-empty package up to 256 MB.")
            if self.studio.phone != self.phone:
                raise ValueError("Reopen Install package for the selected phone.")
        except (ValueError, OSError) as errorDetails:
            self.note.setText(str(errorDetails))
            self.note.show()
            return
        self.pending = self.selected()
        self.copyOnly = copy
        self.launch = not copy and self.runAfter.isChecked()
        self.busy = True
        self.results.clear()
        self.rows.clear()
        for phone in self.pending:
            row = QTreeWidgetItem([phone.displayName + "   /   " + phone.code, "Queued"])
            self.results.addTopLevelItem(row)
            self.rows[phone] = row
        self.note.hide()
        for widget in (self.more, self.devices, self.runAfter, self.install, self.copy):
            widget.hide()
        self.browse.setEnabled(False)
        self.results.show()
        self.cancel.setText("Cancel remaining")
        self.resize(self.width(), self.sizeHint().height())
        self.advance()

    def setStatus(self, phone, message):
        self.rows[phone].setText(1, message)
        self.rows[phone].setToolTip(1, message)

    def progress(self, text):
        self.setStatus(self.current, text)

    def advance(self):
        if not self.pending:
            self.busy = False
            self.window = self.session = None
            self.cancel.setText("Close")
            self.cancel.setEnabled(True)
            self.show()
            self.raise_()
            self.activateWindow()
            return
        self.show()
        phone = self.current = self.pending.pop(0)
        self.cancel.setEnabled(bool(self.pending))
        self.results.setCurrentItem(self.rows[phone])
        if not phone.state.is_file():
            self.complete("Firmware unavailable")
            return
        route = delivery(phone, self.path.suffix.lower(), self.copyOnly)
        if route == "unavailable":
            self.complete("No package transfer")
            return
        window = next(
            (
                candidateWindow
                for candidateWindow in self.studio.windows
                if candidateWindow.phone == phone and candidateWindow.worker
            ),
            None,
        )
        if window is None:
            if self.studio.phone == phone:
                window = self.studio
            elif phone not in PHONES:
                self.complete("Profile removed")
                return
            else:
                window = type(self.studio)(self.studio.profileError, auxiliary=True)
                window.openCompanions.add(window)
                window.list.setCurrentRow(PHONES.index(phone))
                window.show()
        self.window = window
        if window.phone != phone:
            self.complete("Phone changed")
            return
        if route == "card":
            if window.worker:
                self.complete("Stop the phone to copy")
                return
            self.progress(r"Copying to E:\Install")
            window.launch("package", [(self.path, self.path.name)])
            self.session = window.worker
            if not self.session:
                self.complete("Could not start transfer")
                return
            self.copyResult = "Transfer interrupted"
            self.session.success.connect(self.copied)
            self.session.failed.connect(self.copyFailed)
            self.session.finished.connect(self.copyFinished)
            return
        if not window.worker:
            window.activate()
        self.session = window.worker
        self.deadline = time.monotonic() + 180
        self.progress("Waiting for phone")
        self.boot.start()
        self.checkBoot()

    def copied(self):
        self.copyResult = r"E:\Install · Open on phone"

    def copyFailed(self, error):
        self.copyResult = "Copy failed: " + error.split("\n", 1)[0][:150]

    def copyFinished(self):
        self.complete(self.copyResult)

    def checkBoot(self):
        ownerWindow, session = self.window, self.session
        if (
            not session
            or ownerWindow.worker is not session
            or session.stopping
            or session.action != "run"
        ):
            self.complete("Phone unavailable")
        elif time.monotonic() >= self.deadline:
            self.complete("Installer timed out")
        elif (
            ownerWindow.liveReady
            and not ownerWindow.face.frame.isNull()
            and not ownerWindow.sendingPackage
        ):
            self.boot.stop()
            self.progress("Sending package")
            ownerWindow.sendingPackage = True
            ownerWindow.packageState()
            ownerWindow.record("Installer", "Sending " + self.path.name)
            # A parented dialog stays above its phone even after raise_().
            # Reveal the native prompts for the duration of this installation.
            self.hide()
            ownerWindow.show()
            ownerWindow.raise_()
            ownerWindow.activateWindow()
            self.job = InstallJob(self, session, self.path, self.launch)
            self.job.progress.connect(self.progress)
            self.job.finished.connect(self.delivered)
            self.job.start()

    def delivered(self):
        result = self.job.result
        self.job.deleteLater()
        self.job = None
        if self.window.worker is self.session:
            self.window.sendingPackage = False
            self.window.packageState()
        self.complete(result)

    def complete(self, result):
        self.boot.stop()
        self.progress(result)
        self.studio.record("Installer", self.current.code + " / " + result)
        QTimer.singleShot(0, self, self.advance)


def busyInstaller(studio):
    for window in studio.windows:
        activeDialog = getattr(window, "packageDialog", None)
        if activeDialog and activeDialog.busy:
            return activeDialog


def openInstaller(studio):
    activeDialog = busyInstaller(studio) or getattr(studio, "packageDialog", None)
    if activeDialog:
        activeDialog.show()
        activeDialog.raise_()
        activeDialog.activateWindow()
        return activeDialog
    if not studio.package.isEnabled():
        return None
    dialog = studio.packageDialog = PackageDialog(studio)

    def closed():
        studio.packageDialog = None
        dialog.deleteLater()

    dialog.finished.connect(closed)
    dialog.show()
    return dialog
