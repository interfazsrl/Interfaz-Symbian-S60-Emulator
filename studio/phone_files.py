"""Browse a stopped phone's FAT images or the running phone's own file server."""

import base64
import codecs
import hashlib
import json
import re
import secrets
import shlex
import stat
import zipfile
from functools import lru_cache
from io import BytesIO
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QStyle,
    QTreeWidgetItem,
    QVBoxLayout,
)

from studio_phone_files import DRIVES, TEXT_LIMIT, writable

from .card_browser import CardBrowser, readable
from .card_transfer import _LIST_BOOTSTRAP, CardJob, batch
from .design import button, label
from .devices import ROOT
from .memory import storageLayout, storageMb
from .runner import connect, publishHelper
from .variants import active, route


@lru_cache(maxsize=1)
def _bundle():
    content = BytesIO()
    with zipfile.ZipFile(content, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / "studio_phone_files.py", "__main__.py")
        for module in (
            "studio_files.py",
            "studio_card_ops.py",
            "studio_file_actions.py",
            "studio_storage.py",
            "studio_live.py",
            "studio_probe.py",
        ):
            archive.write(ROOT / module, module)
    return content.getvalue()


def invoke(ssh, request):
    scripts = _bundle()
    message = (
        str(len(scripts)).encode() + b"\n" + scripts + json.dumps(request).encode("ascii") + b"\n"
    )
    command = shlex.join(["python3", "-B", "-c", _LIST_BOOTSTRAP])
    stdin, out, standardError = ssh.exec_command("cd engine && " + command, timeout=3600)
    stdin.write(message)
    stdin.channel.shutdown_write()
    raw = out.read()
    if out.channel.recv_exit_status():
        lines = standardError.read().decode(errors="replace").strip().splitlines()
        if lines:
            raise RuntimeError(lines[-1])
        else:
            raise RuntimeError("Could not open phone files.")
    result = json.loads(raw)
    if "error" in result:
        raise ValueError(result["error"])
    return result


class PhoneJob(CardJob):
    def __init__(self, session, drive, *args):
        super().__init__(*args)
        self.session = dict(session, drive=drive)

    def transfer(self, ssh):
        request = dict(self.session, op=self.operation, parts=self.parts, records=[])
        if self.operation == "list":
            return invoke(ssh, request)
        if self.operation in ("read", "save"):
            files = {}
            request["records"] = [dict(path=self.paths)]
            if self.operation == "save":
                request["records"][0]["id"] = "00000000"
                request["expected"] = self.destination[0]
        else:
            request["records"], files = batch(self.operation, self.paths)
        if self.operation == "upload":
            request["conflict"] = "ask"
        request["stage"] = secrets.token_hex(16)
        staging = "card-" + request["stage"]
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(120)
            if self.session["live"] and self.operation in (
                "upload",
                "save",
                "move",
                "rename",
                "delete",
            ):
                publishHelper(sftp, ROOT / "guest/file_ops.cpp", "engine/studio-guest/file_ops.cpp")
            sftp.mkdir(staging, 0o700)
            try:
                for index, (token, source) in enumerate(files.items(), 1):
                    self.progress.emit(f"Uploading {index} of {len(files)}   /   {source.name}")
                    sftp.put(str(source), staging + "/" + token)
                    timestamp = int(source.stat().st_mtime)
                    sftp.utime(staging + "/" + token, (timestamp, timestamp))
                if self.operation == "save":
                    content = self.destination[1]
                    sftp.putfo(BytesIO(content), staging + "/00000000", file_size=len(content))
                result = invoke(ssh, request)
                if result.get("conflicts"):
                    policy = self.decide(result["conflicts"])
                    if policy not in ("replace", "skip"):
                        return dict(cancelled=True)
                    request.update(conflict=policy, version=result["version"])
                    result = invoke(ssh, request)
                if self.operation == "export":
                    self.stats = result
                    self.export(sftp, staging, result["manifest"])
                return result
            finally:
                for item in sftp.listdir_attr(staging):
                    if stat.S_ISREG(item.st_mode) and re.fullmatch("[0-9]{8}", item.filename):
                        sftp.remove(staging + "/" + item.filename)
                sftp.rmdir(staging)

    def run(self):
        try:
            if self.phone.legacy:
                # Only an MMC slot is exposed by these boards. CardJob opens
                # the selected card on demand, using its actual partition offset.
                if storageLayout(self.phone)[1]:
                    availableDrives = ["E"]
                else:
                    availableDrives = []
                self.stats = dict(drives=availableDrives)
                self.result = []
                return
            with connect(self.isInterruptionRequested) as ssh:
                if not self.isInterruptionRequested():
                    self.stats = self.transfer(ssh)
                    self.free = self.stats.get("free")
                    self.result = self.stats.get("entries", [])
        except Exception as errorDetails:
            self.error = str(errorDetails) or "Could not access phone files."


def decodeText(raw):
    """Preserve encoding, byte order mark and line endings on round trip."""
    encoding, prefix = "utf-8", b""
    for bom, codec in (
        (codecs.BOM_UTF8, "utf-8"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ):
        if raw.startswith(bom):
            encoding, prefix = codec, bom
            break
    text = raw[len(prefix) :].decode(encoding)
    if any(ord(character) < 32 and character not in "\t\r\n" for character in text):
        raise ValueError("Binary data.")
    newline = re.search(r"\r\n?|\n", text)
    if newline:
        return text, encoding, prefix, newline[0]
    else:
        return text, encoding, prefix, "\n"


class TextEditor(QDialog):
    def __init__(self, parent, name, content, formatInfo):
        super().__init__(parent)
        self.name = name
        self.expected = hashlib.sha256(content).hexdigest()
        self.setWindowTitle(name)
        self.resize(690, 480)
        text, self.encoding, self.bom, self.newline = formatInfo
        outer = QVBoxLayout(self)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName(name)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.editor.setPlainText(text)
        outer.addWidget(self.editor)
        bar = QHBoxLayout()
        bar.addWidget(label(self.encoding.upper(), "kicker"))
        bar.addStretch()
        bar.addWidget(button("Cancel", self.reject))
        save = button("Save", self.save, "primary")
        save.setEnabled(False)
        self.editor.modificationChanged.connect(save.setEnabled)
        QShortcut(QKeySequence.Save, self).activated.connect(save.click)
        bar.addWidget(save)
        outer.addLayout(bar)

    def save(self):
        text = self.editor.toPlainText().replace("\n", self.newline)
        self.content = self.bom + text.encode(self.encoding)
        if len(self.content) > TEXT_LIMIT:
            QMessageBox.warning(self, self.name, "The text editor supports files up to 1 MB.")
            return
        self.accept()


class PhoneExplorer(CardBrowser):
    def __init__(self, parent, phone, worker):
        super().__init__(parent, phone)
        if worker:
            self.session = dict(
                live=True, engine=worker.engine, instance=worker.instance, storage=worker.storage
            )
        else:
            engine, name = route(phone, *active(phone))
            self.session = dict(live=False, engine=engine, instance=name, storage=storageMb(phone))
        self.setWindowTitle("File explorer")
        self.drive = ""
        self.drives = []
        self.editor = None
        self.temp = None
        volumes = storageLayout(phone)
        self.sizes = {
            letter: megabytes or getattr(volume, "default", 0)
            for letter, megabytes, volume in zip("CE", self.session["storage"], volumes)
        }
        self.home = button("Drives", self.showDrives)
        self.home.setAutoDefault(False)
        self.home.setFocusPolicy(Qt.StrongFocus)
        self.layout().itemAt(1).layout().insertWidget(3, self.home)
        bar = self.layout().itemAt(4).layout()
        self.openButton = button("Open", self.openDrive, "primary")
        self.openButton.setAutoDefault(False)
        self.openButton.setFocusPolicy(Qt.StrongFocus)
        self.editButton = button("Edit text", self.editText)
        self.editButton.setAutoDefault(False)
        bar.insertWidget(3, self.editButton)
        bar.insertWidget(0, self.openButton)
        self.address.setText(self.currentPath())
        self.setDriveView(True)
        self.controls()

    def setDriveView(self, overview):
        if overview:
            self.files.setAccessibleName("Drives")
        else:
            self.files.setAccessibleName("Phone files")
        if overview:
            self.files.setSelectionMode(QAbstractItemView.SingleSelection)
        else:
            self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setDragEnabled(not overview)
        self.files.setColumnHidden(1, overview)
        if overview:
            self.files.setHeaderLabels(["Drive", "", "Capacity", "Access"])
        else:
            self.files.setHeaderLabels(["Name", "Type", "Size", "Date modified"])
        self.files.header().setSectionsClickable(not overview)
        self.files.header().setSortIndicatorShown(not overview)
        self.openButton.setVisible(overview)
        for control in (self.home, self.upload, self.mkdir, self.download):
            control.setVisible(not overview)
        self.editButton.setVisible(not overview and not self.phone.legacy)
        self.space.clear()

    def renderFolder(self, job):
        self.setDriveView(not self.drive)
        if self.drive:
            self.capacity = self.sizes.get(self.drive, 0)
            if not writable(self.drive, []):
                self.space.setText("READ ONLY")
            elif self.session["live"]:
                self.space.setText("LIVE")
            super().renderFolder(job)
            return
        self.files.setSortingEnabled(False)
        self.files.clear()
        self.drives = [letter for letter in DRIVES if letter in job.stats["drives"]]
        if self.phone.legacy:
            storageLabel = "Memory card"
        else:
            storageLabel = "Storage"
        labels = {
            "C": "Phone memory",
            "D": "RAM disk",
            "E": storageLabel,
            "Y": "System",
            "Z": "ROM",
        }
        for letter in self.drives:
            size = self.sizes.get(letter)
            if writable(letter, []):
                access = "Read/write"
            else:
                access = "Read only"
            if size:
                capacityLabel = readable(size * 1048576)
            else:
                capacityLabel = ""
            row = QTreeWidgetItem(
                [
                    letter + ":  " + labels[letter],
                    "",
                    capacityLabel,
                    access,
                ]
            )
            row.setData(0, Qt.UserRole, letter)
            row.setIcon(0, self.style().standardIcon(QStyle.SP_DriveHDIcon))
            self.files.addTopLevelItem(row)
        if not self.drives:
            self.status.setText("No drives available.")

    def showDrives(self):
        self.start("list", drive="", parts=[])

    def goUp(self):
        if self.parts:
            super().goUp()
        else:
            self.showDrives()

    def openDrive(self):
        if self.openButton.isEnabled():
            self.openItem(self.files.currentItem(), 0)

    def openItem(self, item, column):
        if self.drive:
            super().openItem(item, column)
        elif item and item.data(0, Qt.UserRole) in self.drives:
            self.start("list", drive=item.data(0, Qt.UserRole), parts=[])

    def contextMenu(self, point):
        if self.drive:
            return super().contextMenu(point)
        if self.job or not self.ready:
            return
        menu = QMenu(self)
        menu.addAction("Open", self.openDrive).setEnabled(self.openButton.isEnabled())
        menu.addAction("Refresh\tF5", self.refresh.click)
        menu.exec(self.files.viewport().mapToGlobal(point))
        menu.deleteLater()

    def goToPath(self):
        path = self.address.text().strip().replace("/", "\\")
        if not path or path.casefold() == "drives":
            return self.showDrives()
        drive = self.drive
        if len(path) >= 2 and path[1] == ":":
            drive = path[0].upper()
            path = path[2:]
        if drive not in self.drives:
            self.status.setText("Drive unavailable.")
            return
        self.start(
            "list", drive=drive, parts=[component for component in path.split("\\") if component]
        )

    def canChange(self):
        return writable(self.drive, self.parts) and all(
            writable(self.drive, self.parts + [entryName]) for entryName in self.names()
        )

    def controls(self):
        super().controls()
        if not hasattr(self, "editButton"):
            return
        files = self.files.selectedItems()
        idle = self.job is None and self.ready
        self.home.setEnabled(idle and bool(self.drive))
        self.parentButton.setEnabled(idle and bool(self.drive))
        self.openButton.setEnabled(idle and not self.drive and bool(files))
        if not self.drive:
            self.download.setEnabled(False)
        if not writable(self.drive, self.parts):
            self.upload.setEnabled(False)
            self.mkdir.setEnabled(False)
        self.editButton.setEnabled(
            not self.phone.legacy
            and self.download.isEnabled()
            and self.canChange()
            and len(files) == 1
            and not files[0].data(0, Qt.UserRole)
            and (files[0].data(2, Qt.UserRole) or 0) <= TEXT_LIMIT
        )

    def makeJob(self, drive, *args):
        if self.phone.legacy and drive == "E":
            return CardJob(*args)
        return PhoneJob(self.session, drive, *args)

    def exportSelection(self, purpose):
        if not self.download.isEnabled():
            return
        # Keep clipboard files until the next copy or application exit.
        self.temp = TemporaryDirectory(prefix="Interfaz-Phone-", ignore_cleanup_errors=True)
        self.start("export", self.names(), self.temp.name, purpose=purpose)

    def deliver(self, job):
        super().deliver(job)
        if job.purpose == "copy":
            # A bound method can be weakly referenced by Qt. Keep the directory
            # alive even after the explorer closes, until the clipboard changes.

            def removeClipboardFiles(temp=self.temp):
                return temp.cleanup()

            QApplication.clipboard().dataChanged.connect(
                removeClipboardFiles, Qt.SingleShotConnection
            )
            self.temp = None

    def editText(self):
        if self.editButton.isEnabled():
            self.start("read", self.names())

    def openEditor(self):
        if self.editor.exec():
            self.start("save", [self.editor.name], (self.editor.expected, self.editor.content))
        else:
            self.editor.deleteLater()
            self.editor = None

    def finishedJob(self):
        job = self.job
        if not self.closing and (
            (job.operation == "read" and not job.error) or job.stats.get("cancelled")
        ):
            self.job = None
            job.deleteLater()
            self.controls()
            if job.stats.get("cancelled"):
                self.status.setText("Copy cancelled.")
                if self.temp:
                    self.temp.cleanup()
                    self.temp = None
                return
            try:
                content = base64.b64decode(job.stats["content"], validate=True)
                info = decodeText(content)
            except ValueError:
                QMessageBox.warning(self, self.windowTitle(), "Choose a UTF-8 or UTF-16 text file.")
                return
            self.editor = TextEditor(self, job.paths[0], content, info)
            self.openEditor()
            return
        super().finishedJob()
        if job.operation == "save" and self.editor:
            if job.error and not self.closing:
                self.openEditor()
            else:
                self.editor.deleteLater()
                self.editor = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None


def openExplorer(studio):
    phone, worker = studio.phone, studio.worker
    if not phone.engine or not phone.state.is_file():
        return
    if phone.legacy and (worker or not storageLayout(phone)[1]):
        return
    if worker and (worker.stopping or worker.action != "run"):
        return
    studio.used = True
    dialog = PhoneExplorer(studio, phone, worker)
    studio.phoneFilesWindow = dialog
    try:
        # Keep this phone selected and prevent starting it during offline writes.
        dialog.exec()
    finally:
        studio.phoneFilesWindow = None
        dialog.deleteLater()
        studio.face.setFocus()
