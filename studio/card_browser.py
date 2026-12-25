"""Shared file browser, transfers and navigation for phone drives."""

import tempfile
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDrag, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .card_transfer import CardJob
from .design import button, label
from .memory import storageLayout, storageMb
from .upload_picker import UploadPicker


def readable(size):
    if size is None:
        return ""
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "bytes":
                return f"{size:,} bytes"
            else:
                return f"{size:,.1f} {unit}"
        size = size / 1024


class Entry(QTreeWidgetItem):
    def __init__(self, row):
        name = row["name"]
        ext = Path(name).suffix[1:].upper()
        if row["dir"]:
            kind = "Folder"
        elif ext:
            kind = ext + " file"
        else:
            kind = "File"
        modified = row.get("modified") or ""
        if modified:
            modified = (
                datetime.fromisoformat(modified)
                .replace(tzinfo=timezone.utc)
                .astimezone()
                .strftime("%Y-%m-%d %H:%M")
            )
        super().__init__([name, kind, readable(row["size"]), modified])
        self.setData(0, Qt.UserRole, row["dir"])
        self.setData(2, Qt.UserRole, row["size"])
        self.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
        self.setToolTip(0, name)

    def __lt__(self, other):
        tree = self.treeWidget()
        column = tree.sortColumn()
        if self.data(0, Qt.UserRole) != other.data(0, Qt.UserRole):
            # Keep folders at the top even with descending sort.
            return self.data(0, Qt.UserRole) == (
                tree.header().sortIndicatorOrder() == Qt.AscendingOrder
            )

        def value(item):
            if column == 2:
                key = item.data(2, Qt.UserRole) or 0
            else:
                key = item.text(column).casefold()
            return key, item.text(0).casefold()

        return value(self) < value(other)


class LoadingRing(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName("Loading folder")
        self.setFixedSize(44, 44)
        self.angle = 0
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.advance)
        self.hide()

    def advance(self):
        self.angle = (self.angle + 12) % 360
        self.update()

    def showEvent(self, event):
        self.timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#fffdfa"))
        painter.drawEllipse(self.rect())
        ring = self.rect().adjusted(7, 7, -7, -7)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor("#ebe5de"), 3))
        painter.drawEllipse(ring)
        painter.setPen(QPen(QColor("#ff4800"), 3, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(ring, -self.angle * 16, 105 * 16)


class FileList(QTreeWidget):
    def __init__(self, browser):
        super().__init__(browser)
        self.browser = browser
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setDropIndicatorShown(False)
        self.loader = LoadingRing(self.viewport())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.loader.move(self.viewport().rect().center() - self.loader.rect().center())

    def startDrag(self, actions):
        self.browser.exportSelection("drag")

    def dragEnterEvent(self, event):
        self.browser.dragEnterEvent(event)

    def dragMoveEvent(self, event):
        self.browser.dragEnterEvent(event)
        if event.isAccepted():
            self.setAutoScroll(True)

    def dropEvent(self, event):
        row = self.itemAt(event.position().toPoint())
        if row and row.data(0, Qt.UserRole):
            sub = row.text(0)
        else:
            sub = None
        self.browser.receive(event, sub)


class CardBrowser(QDialog):
    def __init__(self, parent, phone):
        super().__init__(parent)
        self.setWindowTitle("Memory card")
        self.setAcceptDrops(True)
        self.phone = phone
        self.drive = "E"
        self.job = None
        self.closing = False
        self.parts = []
        self.ready = False
        self.backStack, self.forwardStack = [], []
        self.cut = None
        self.dragSource = None
        self.resize(820, 532)
        self.setMinimumSize(620, 385)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label(phone.displayName, "title"))
        head.addStretch()
        capacity = storageMb(phone)[1] or getattr(storageLayout(phone)[1], "default", 0)
        self.capacity = capacity
        self.space = label(f"MEMORY CARD    /    {capacity} MB", "kicker")
        head.addWidget(self.space)
        outer.addLayout(head)
        nav = QHBoxLayout()

        def goBack():
            return self.history(-1)

        self.back = button("Back", goBack)

        def goForward():
            return self.history(1)

        self.forward = button("Forward", goForward)
        self.parentButton = button("Up", self.goUp)
        self.parentButton.setToolTip("Open the parent folder (Alt+Up)")
        self.address = QLineEdit()
        self.address.setAccessibleName("Current folder")
        self.address.returnPressed.connect(self.goToPath)

        def refreshDirectory():
            return self.start("list")

        self.refresh = button("Refresh", refreshDirectory)
        for toolbarButton in (self.back, self.forward, self.parentButton):
            nav.addWidget(toolbarButton)
        nav.addWidget(self.address, 1)
        nav.addWidget(self.refresh)
        outer.addLayout(nav)

        self.files = FileList(self)
        self.files.setHeaderLabels(["Name", "Type", "Size", "Date modified"])
        self.files.setAccessibleName("Memory card files")
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.setIconSize(QSize(18, 18))
        self.files.setStyleSheet(
            "QTreeWidget::item {height:28px;} QTreeWidget::item:selected {background:#FF4800;color:white;}"
        )
        header = self.files.header()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for column, width in ((1, 108), (2, 102), (3, 150)):
            self.files.setColumnWidth(column, width)
        self.files.sortByColumn(0, Qt.AscendingOrder)
        self.files.setSortingEnabled(True)
        self.files.itemActivated.connect(self.openItem)
        self.files.itemSelectionChanged.connect(self.controls)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.contextMenu)
        self.files.installEventFilter(self)
        outer.addWidget(self.files, 1)
        self.status = label("")
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        outer.addWidget(self.status)
        bar = QHBoxLayout()
        self.mkdir = button("New folder", self.newFolder)
        self.download = button("Download", self.getFiles)
        self.download.setToolTip("Save selected files and folders on this PC")
        self.upload = button("Upload", self.addFiles, "primary")
        self.upload.setToolTip("Choose files and folders together. Subfolders are included.")
        self.closeButton = button("Close", self.reject)
        for toolbarButton in (self.mkdir, self.download, self.upload, self.closeButton):
            toolbarButton.setFocusPolicy(Qt.StrongFocus)
            if toolbarButton is self.closeButton:
                bar.addStretch()
            bar.addWidget(toolbarButton)
        for toolbarButton in (
            self.back,
            self.forward,
            self.parentButton,
            self.refresh,
            self.mkdir,
            self.download,
            self.upload,
            self.closeButton,
        ):
            toolbarButton.setAutoDefault(False)
        outer.addLayout(bar)
        for key, action in [
            ("Alt+Left", self.back.click),
            ("Alt+Right", self.forward.click),
            ("Alt+Up", self.parentButton.click),
            ("F5", self.refresh.click),
            ("Ctrl+Shift+N", self.mkdir.click),
            ("Ctrl+L", self.focusAddress),
        ]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(action)
        self.controls()

        def loadInitialDirectory():
            return self.start("list")

        QTimer.singleShot(0, self, loadInitialDirectory)

    def controls(self):
        idle = self.job is None
        enabled = idle and self.ready
        self.parentButton.setEnabled(enabled and bool(self.parts))
        self.back.setEnabled(enabled and bool(self.backStack))
        self.forward.setEnabled(enabled and bool(self.forwardStack))
        self.refresh.setEnabled(idle)
        self.closeButton.setEnabled(idle or self.job.operation == "list")
        for widget in (self.address, self.files, self.mkdir, self.upload):
            widget.setEnabled(enabled)
        self.download.setEnabled(enabled and bool(self.files.selectedItems()))

    def names(self):
        return [row.text(0) for row in self.files.selectedItems()]

    def focusAddress(self):
        self.address.setFocus()
        self.address.selectAll()

    def goToPath(self):
        path = self.address.text().strip().replace("/", "\\")
        if path[:2].upper() == self.drive + ":":
            path = path[2:]
        self.start("list", parts=[component for component in path.split("\\") if component])

    def history(self, step):
        if step < 0:
            stack = self.backStack
        else:
            stack = self.forwardStack
        if stack:
            drive, parts = stack[-1]
            self.start("list", drive=drive, parts=parts, history=step)

    def goUp(self):
        self.start("list", parts=self.parts[:-1])

    def currentPath(self):
        if self.drive:
            return self.drive + ":\\" + "\\".join(self.parts)
        else:
            return "Drives"

    def openItem(self, item, column):
        if item.data(0, Qt.UserRole):
            self.start("list", parts=self.parts + [item.text(0)])
        elif self.download.isEnabled():
            self.getFiles()

    def newFolder(self):
        name, accepted = QInputDialog.getText(self, "New folder", "Folder name")
        if accepted and name.strip():
            self.start("mkdir", [name.strip()])

    def addFiles(self):
        picker = UploadPicker(self)
        if picker.exec() and picker.paths:
            self.start("upload", picker.paths)
        picker.deleteLater()

    def getFiles(self):
        if not self.download.isEnabled():
            return
        dest = QFileDialog.getExistingDirectory(self, "Download to folder")
        if dest:
            self.start("export", self.names(), dest)

    def renameItem(self):
        names = self.names()
        if len(names) != 1:
            return
        name, accepted = QInputDialog.getText(self, "Rename", "New name", text=names[0])
        if accepted and name.strip() and name.strip() != names[0]:
            self.start("rename", [(names[0], name.strip())])

    def deleteItems(self):
        names = self.names()
        if not names:
            return
        prompt = QMessageBox(self)
        prompt.setIcon(QMessageBox.Warning)
        prompt.setWindowTitle("Delete from " + self.drive + ":")
        prompt.setTextFormat(Qt.PlainText)
        if len(names) == 1:
            target = f'"{names[0]}"'
        else:
            target = f"{len(names)} selected items"
        prompt.setText(f"Permanently delete {target} from {self.address.text()}?")
        prompt.setInformativeText("This includes all files and subfolders.")
        prompt.setDetailedText("\n".join(names))
        delete = prompt.addButton("Delete", QMessageBox.DestructiveRole)
        prompt.setDefaultButton(prompt.addButton(QMessageBox.Cancel))
        prompt.exec()
        if prompt.clickedButton() is delete:
            self.start("delete", names)

    def canChange(self):
        return True

    def contextMenu(self, point):
        if self.job or not self.ready:
            return
        items = self.files.selectedItems()
        menu = QMenu(self)
        if len(items) == 1 and items[0].data(0, Qt.UserRole):

            def openSelectedItem():
                return self.openItem(items[0], 0)

            menu.addAction("Open", openSelectedItem)
            menu.addSeparator()
        menu.addAction("Cut\tCtrl+X", self.cutItems).setEnabled(bool(items) and self.canChange())

        def copySelectedItems():
            return self.exportSelection("copy")

        menu.addAction("Copy\tCtrl+C", copySelectedItems).setEnabled(bool(items))
        menu.addAction("Paste\tCtrl+V", self.paste).setEnabled(
            self.upload.isEnabled() and bool(self.cut or self.clipboardPaths())
        )
        menu.addAction("Rename\tF2", self.renameItem).setEnabled(
            len(items) == 1 and self.canChange()
        )
        menu.addAction("Delete\tDel", self.deleteItems).setEnabled(bool(items) and self.canChange())
        menu.addSeparator()
        menu.addAction("New folder\tCtrl+Shift+N", self.mkdir.click).setEnabled(
            self.mkdir.isEnabled()
        )
        menu.addAction("Select all\tCtrl+A", self.files.selectAll)
        menu.addAction("Refresh\tF5", self.refresh.click)
        menu.exec(self.files.viewport().mapToGlobal(point))
        menu.deleteLater()

    def eventFilter(self, obj, event):
        if obj is self.files and event.type() == QEvent.KeyPress and self.ready and not self.job:
            key = event.key()
            if event.modifiers() == Qt.ControlModifier:
                if key == Qt.Key_C:
                    self.exportSelection("copy")
                    return True
                if key == Qt.Key_X and self.canChange():
                    self.cutItems()
                    return True
                if key == Qt.Key_V and self.upload.isEnabled():
                    self.paste()
                    return True
            if event.modifiers() == Qt.NoModifier:
                if key == Qt.Key_Backspace:
                    self.parentButton.click()
                    return True
                if key == Qt.Key_Delete and self.canChange():
                    self.deleteItems()
                    return True
                if key == Qt.Key_F2 and self.canChange():
                    self.renameItem()
                    return True
                if key == Qt.Key_Escape and self.cut:
                    self.cut = None
                    self.status.setText("Move cancelled.")
                    return True
        return super().eventFilter(obj, event)

    @staticmethod
    def clipboardPaths():
        data = QApplication.clipboard().mimeData()
        if not data or not data.hasUrls():
            return []
        return [fileUrl.toLocalFile() for fileUrl in data.urls() if fileUrl.isLocalFile()]

    def cutItems(self):
        if self.names():
            self.cut = (list(self.parts), self.names())
            QApplication.clipboard().dataChanged.connect(self.cancelCut, Qt.SingleShotConnection)
            self.status.setText("Press Ctrl+V in another folder to move. Esc cancels.")

    def cancelCut(self):
        self.cut = None

    def paste(self):
        if self.cut:
            source, names = self.cut
            if source != self.parts:
                self.start("move", [(name, self.parts) for name in names], parts=source)
            else:
                self.status.setText("Choose another folder to move these items.")
        else:
            paths = self.clipboardPaths()
            if paths:
                self.start("upload", paths)

    def exportSelection(self, purpose):
        if not self.download.isEnabled():
            return
        # Explorer requires real local files for CF_HDROP. Keep the exported
        # snapshot available after this window closes and the card is detached.
        try:
            dest = tempfile.mkdtemp(prefix="Interfaz-Card-")
        except OSError as errorDetails:
            QMessageBox.warning(self, self.windowTitle(), str(errorDetails))
            return
        self.start("export", self.names(), dest, purpose=purpose)

    def deliver(self, job):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(Path(job.destination) / name)) for name in job.paths])
        if job.purpose == "copy":
            self.cancelCut()
            QApplication.clipboard().setMimeData(mime)
            self.status.setText("Copied. Press Ctrl+V to paste.")
            return
        if not QApplication.mouseButtons() & Qt.LeftButton:
            self.status.setText(
                "Drag cancelled. Hold the mouse button until the copy cursor appears."
            )
            return
        drag = QDrag(self.files)
        drag.setMimeData(mime)
        self.dragSource = list(job.paths)
        self.status.setText("Drop in a folder to copy.")
        try:
            drag.exec(Qt.CopyAction, Qt.CopyAction)
        finally:
            self.dragSource = None
            drag.deleteLater()

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if self.upload.isEnabled() and urls and all(url.isLocalFile() for url in urls):
            event.setDropAction(Qt.CopyAction)
            event.accept()

    def dropEvent(self, event):
        self.receive(event)

    def receive(self, event, sub=None):
        urls = event.mimeData().urls()
        if not self.upload.isEnabled() or not urls or not all(url.isLocalFile() for url in urls):
            return
        if self.dragSource is not None and (not sub or sub in self.dragSource):
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        paths = [fileUrl.toLocalFile() for fileUrl in urls]
        if sub:
            self.start("upload", paths, parts=self.parts + [sub])
        else:
            self.start("upload", paths)

    def conflictDialog(self, paths):
        prompt = QMessageBox(self)
        prompt.setIcon(QMessageBox.Question)
        prompt.setWindowTitle("Replace or skip files")
        prompt.setTextFormat(Qt.PlainText)
        count = len(paths)
        if count == 1:
            conflictSummary = "one item with this name."
        else:
            conflictSummary = f"{count} items with matching names."
        prompt.setText("The destination already contains " + conflictSummary)
        prompt.setInformativeText(
            "Apply this choice to all conflicts, including subfolders. Other files in existing folders are kept."
        )
        prompt.setDetailedText("\n".join("\\".join(path) for path in paths))
        replace = prompt.addButton("Replace all", QMessageBox.AcceptRole)
        skip = prompt.addButton("Skip existing", QMessageBox.ActionRole)
        cancel = prompt.addButton(QMessageBox.Cancel)
        prompt.setDefaultButton(skip)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        if prompt.clickedButton() is replace:
            return "replace"
        elif prompt.clickedButton() is skip:
            return "skip"
        else:
            return "cancel"

    def resolve(self, paths):
        job = self.job
        try:
            job.answer = self.conflictDialog(paths)
        finally:
            job.answered.set()

    def makeJob(self, drive, *args):
        return CardJob(*args)

    def start(
        self,
        operation,
        paths=(),
        destination=None,
        *,
        drive=None,
        parts=None,
        history=0,
        purpose="",
    ):
        if self.job is not None:
            return
        if drive is None:
            drive = self.drive
        else:
            drive = drive
        if parts is None:
            jobParts = self.parts
        else:
            jobParts = parts
        self.job = self.makeJob(drive, self.phone, operation, jobParts, paths, destination)
        self.job.drive = drive
        self.job.history = history
        self.job.purpose = purpose
        self.job.askUser = True
        self.job.conflicts.connect(self.resolve, Qt.QueuedConnection)
        self.status.clear()
        self.job.progress.connect(self.status.setText)
        self.job.finished.connect(self.finishedJob)
        self.controls()
        self.files.loader.setVisible(operation == "list")
        self.job.start()

    def finishedJob(self):
        job, self.job = self.job, None
        self.files.loader.hide()
        job.deleteLater()
        if self.closing:
            super().reject()
            return
        if job.error:
            self.address.setText(self.currentPath())
            self.controls()
            self.status.setText("Could not complete the operation. Refresh to check the folder.")
            QMessageBox.warning(self, self.windowTitle(), job.error)
            return
        if job.operation == "move":
            self.cancelCut()
            self.start("list", purpose="moved")
            return
        current = self.drive, self.parts
        if self.ready and current != (job.drive, job.parts):
            if job.history == -1:
                self.forwardStack.append(current)
                self.backStack.pop()
            else:
                self.backStack.append(current)
                if job.history == 1:
                    self.forwardStack.pop()
                else:
                    self.forwardStack.clear()
        if self.drive != job.drive:
            self.cancelCut()
        self.drive, self.parts = job.drive, job.parts
        self.ready = True
        self.address.setText(self.currentPath())
        self.renderFolder(job)
        self.controls()
        self.files.setFocus()
        if job.purpose in ("copy", "drag") and not job.stats.get("cancelled"):
            self.deliver(job)

    def renderFolder(self, job):
        if isinstance(job.free, int):
            if self.capacity:
                total = f" of {self.capacity} MB"
            else:
                total = ""
            self.space.setText(f"{readable(job.free)} free{total}")
        self.files.setSortingEnabled(False)
        self.files.clear()
        style = self.style()
        for row in job.result:
            item = Entry(row)
            if row["dir"]:
                iconType = QStyle.SP_DirIcon
            else:
                iconType = QStyle.SP_FileIcon
            item.setIcon(0, style.standardIcon(iconType))
            self.files.addTopLevelItem(item)
        self.files.setSortingEnabled(True)
        count = len(job.result)
        summary = {
            "export": "Download complete.",
            "rename": "Item renamed.",
            "delete": "Selection deleted.",
            "mkdir": "Folder created.",
            "save": "File saved.",
        }.get(job.operation, "")
        if job.operation == "upload":
            summary = "    /    ".join(
                f"{job.stats.get(statName, 0)} {statName}"
                for statName in ("uploaded", "replaced", "skipped")
            )
        if job.purpose == "moved":
            summary = "Selection moved."
        if job.stats.get("cancelled"):
            summary = "Copy cancelled."
        elif job.operation == "export" and job.stats.get("skipped"):
            summary = f"Download complete. Skipped {job.stats['skipped']} existing files."
        if count == 1:
            total = "1 item"
        else:
            total = f"{count} items"
        if summary:
            summarySuffix = "    /    " + summary
        else:
            summarySuffix = ""
        self.status.setText(total + summarySuffix)

    def reject(self):
        if self.job is None:
            super().reject()
        elif self.job.operation == "list":
            self.closing = True
            self.job.requestInterruption()

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
