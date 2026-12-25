"""Select local files and folders together for a memory card upload."""

from pathlib import Path

from PySide6.QtCore import QDir, QStandardPaths, Qt, QUrl
from PySide6.QtGui import QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QListView,
    QToolButton,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from .design import button, label


class UploadPicker(QFileDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.paths = []
        self.setOption(QFileDialog.DontUseNativeDialog)
        self.setOption(QFileDialog.ReadOnly)
        self.setOption(QFileDialog.DontResolveSymlinks)
        self.setWindowTitle("Upload files and folders")
        self.setFileMode(QFileDialog.ExistingFiles)
        self.setViewMode(QFileDialog.Detail)
        self.setNameFilter("All files (*)")
        self.tree = self.findChild(QTreeView, "treeView")
        self.tree.setColumnWidth(0, 315)
        self.tree.setColumnWidth(1, 94)
        self.tree.setColumnWidth(2, 110)
        self.findChild(QListView, "sidebar").setMinimumWidth(132)
        places = self.sidebarUrls()
        for location in (
            QStandardPaths.DesktopLocation,
            QStandardPaths.DownloadLocation,
            QStandardPaths.DocumentsLocation,
            QStandardPaths.MusicLocation,
            QStandardPaths.PicturesLocation,
        ):
            folder = QStandardPaths.writableLocation(location)
            if folder and QDir(folder).exists():
                places.append(QUrl.fromLocalFile(folder))
        self.setSidebarUrls(places)

        # The stock filename field drops directories and the action switches
        # to Open for folder selections. Keep Qt's navigation and replace the footer.
        for name in (
            "fileNameLabel",
            "fileNameEdit",
            "fileTypeLabel",
            "fileTypeCombo",
            "buttonBox",
            "newFolderButton",
        ):
            self.findChild(QWidget, name).hide()
        self.layout().setColumnStretch(1, 1)
        footer = QHBoxLayout()
        info = QVBoxLayout()
        self.summary = label("", "saved")
        hint = label(
            "Use Ctrl or Shift to select files and folders together. Double-click a folder to open it."
        )
        hint.setWordWrap(True)
        info.addWidget(self.summary)
        info.addWidget(hint)
        footer.addLayout(info, 1)
        cancel = button("Cancel", self.reject, "subtle")
        cancel.setFocusPolicy(Qt.StrongFocus)
        footer.addWidget(cancel)
        self.upload = button("Upload", self.accept, "primary")
        self.upload.setDefault(True)
        self.upload.setFocusPolicy(Qt.StrongFocus)
        footer.addWidget(self.upload)
        self.layout().addLayout(footer, 2, 0, 1, self.layout().columnCount())

        self.location = self.findChild(QComboBox, "lookInCombo")
        self.location.setEditable(True)
        self.location.setInsertPolicy(QComboBox.NoInsert)
        self.location.setCompleter(None)
        self.location.lineEdit().textEdited.connect(self.tree.clearSelection)
        self.location.lineEdit().returnPressed.connect(self.navigate)
        QShortcut("Ctrl+L", self, activated=self.focusLocation)
        for key, name in (
            ("Alt+Up", "toParentButton"),
            ("Alt+Left", "backButton"),
            ("Alt+Right", "forwardButton"),
        ):
            QShortcut(key, self, activated=self.findChild(QToolButton, name).click)
        # Qt's detail and list views share a selection model.
        self.tree.selectionModel().selectionChanged.connect(self.updateSelection)
        self.updateSelection()
        screen = self.screen().availableGeometry()
        self.resize(min(890, screen.width() - 48), min(580, screen.height() - 70))

    def focusLocation(self):
        self.location.setFocus()
        self.location.lineEdit().selectAll()

    def navigate(self):
        self.tree.clearSelection()
        path = self.directory().absoluteFilePath(self.location.currentText())
        if QDir(path).exists():
            self.setDirectory(path)
            self.tree.setFocus()
            self.updateSelection()
        else:
            self.summary.setText("Choose an existing folder.")
            self.focusLocation()

    def selection(self):
        return [
            Path(self.tree.model().filePath(index))
            for index in self.tree.selectionModel().selectedRows()
            if index.parent() == self.tree.rootIndex()
        ]

    def updateSelection(self):
        selected = self.selection()
        valid = bool(selected) and all(path.name for path in selected)
        self.upload.setEnabled(valid)
        if not selected:
            self.summary.setText("Select one or more items.")
        elif not valid:
            self.summary.setText("Choose files or folders inside a drive.")
        else:
            if len(selected) == 1:
                self.summary.setText("1 item selected")
            else:
                self.summary.setText(f"{len(selected)} items selected")

    def accept(self):
        selected = self.selection()
        if selected and all(path.name for path in selected):
            self.paths = selected
            QDialog.accept(self)
