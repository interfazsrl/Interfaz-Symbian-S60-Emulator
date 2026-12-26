"""Match firmware components while keeping both checklists in sync."""

import os
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QSizePolicy,
    QTreeView,
    QVBoxLayout,
)

from . import early_import, rom_library
from .design import button, label, panel
from .variants import firmwareVersion, identify, importVersion, prepare, roles


def roleName(role):
    return {"core": "Core", "rofx": "ROFx"}.get(role, role.upper())


# Friendly examples for profiles whose discovery patterns hide important
# parts of the filename. These are never used as file filters or validators.
_EXAMPLES = {
    ("RM-244", "core"): "rm244_2003436_prd.c00",
    ("RM-244", "rofs2"): "rm244_2003436_prd.v05",
    ("RM-244", "uda"): "rm244_2003436.01U",
    ("RM-55", "core"): "RM55PEXXXXXX.C0  or  RM-55_XXXXXXXX_PR.C0R",
    ("RM-55", "rofs2"): "RM55PEXXXXXX.V01  or  RM-55_XXXXXXXX_PR.v01",
    ("RM-55", "uda"): "rm55_XXXXXXX_V2.00.fpsx  or  RM55_XXXXXXXX_U01_uda.fpsx",
    ("RM-530", "rofs2"): "rm530_XXXXXXXX_18.01_<language>_QW1_prd.rofs2.fpsx",
    ("RM-530", "uda"): "rm530_XXXXXXXX_U007.000_prd.uda.fpsx",
    ("RM-320", "uda"): "RM320_XXXXXXXX_025_xxx_U01_uda.fpsx",
    ("RM-356", "rofs3"): "RM-356_XXXXXXXX_C01_prd.rofs3.fpsx  (e.g. C01, C02, C03, C04)",
    ("RM-356", "uda"): "RM-356_XXXXXXXX_026_000_U01.uda.fpsx",
    ("RM-807", "rofs2"): "RM-807_XXXXXXXX_04.01_<language>_79u_prd.rofs2.fpsx",
    ("RM-807", "rofs3"): "RM-807_XXXXXXXX_C00.01_79u_prd.rofs3.fpsx",
    ("RM-807", "uda"): "RM-807_XXXXXXXX_U11.01_79u.uda.fpsx",
}


def phoenixFolder(code):
    for variableName in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(variableName):
            folder = Path(os.environ[variableName]) / "Nokia" / "Phoenix" / "Products" / code
            if folder.is_dir():
                return str(folder)
    return ""


class Checklist:
    def __init__(self, phone, remove=None, choose=None):
        self.body = panel("manifest")
        self.body.setStyleSheet("""
            #manifest {background:#f6f4f0;border:1px solid #e6e1d9;border-radius:7px;}
            #manifest QCheckBox {font:10pt "Consolas";spacing:9px;color:#312e2b;}
            #manifest QCheckBox:checked {color:#89300d;}
            #manifest QLabel#filenameHint {font:9pt "Consolas";color:#56504a;}
            #manifest QPushButton {padding:4px 9px;font:600 9pt "Segoe UI";}
        """)
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(5)
        header = QHBoxLayout()
        layout.addLayout(header)
        self.heading = label("", "kicker")
        self.version = label("", "saved")
        header.addWidget(self.heading)
        header.addStretch()
        header.addWidget(self.version)
        if phone.legacy:
            filenameGuide = "Filename examples only. Versions and language codes can vary."
        else:
            filenameGuide = "Filename examples only. XXXXXXXX marks the version. Language and variant codes can vary."
        self.guide = label(filenameGuide)
        self.guide.setWordWrap(True)
        layout.addWidget(self.guide)
        self.boxes = {}
        self.hints = {}
        self.buttons = {}
        self.files = roles(phone)
        if early_import.handles(phone):
            self.guide.setText(
                "Filename examples only. You can also select one Phoenix .vpl to fill the list."
            )
        labels = {
            "RM-38": {"rofs2": "Variant / PPM", "uda": "Content / LFFS"},
            "RM-55": {"rofs2": "ROFS2 / PPM", "uda": "Content / UDA"},
        }.get(phone.boardCode, {})
        self.titles = {role: labels.get(role, roleName(role)) for role, _ in self.files}
        for (role, _), (name, _) in zip(self.files, phone.files, strict=True):
            row = QHBoxLayout()
            layout.addLayout(row)
            detail = QVBoxLayout()
            detail.setSpacing(0)
            row.addLayout(detail, 1)
            box = QCheckBox()
            box.setFocusPolicy(Qt.NoFocus)
            box.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            if remove:

                def removeSelectedFile(_, key=role):
                    return remove(key)

                box.clicked.connect(removeSelectedFile)
            self.boxes[role] = box
            detail.addWidget(box)
            productKey = (phone.code, role)
            hintKey = (phone.boardCode, role)
            if productKey in _EXAMPLES:
                example = _EXAMPLES[productKey]
            elif hintKey in _EXAMPLES:
                example = phone.example(_EXAMPLES[hintKey])
            else:
                example = name.replace(phone.version, "XXXXXXXX")
            hint = label(example, "filenameHint")
            hint.setContentsMargins(23, 0, 0, 0)
            hint.setWordWrap(True)
            box.setAccessibleDescription("Example filename " + example)
            self.hints[role] = hint
            detail.addWidget(hint)
            if choose:

                def chooseFirmwareFile(_, key=role):
                    return choose(key)

                pick = button("Choose", chooseFirmwareFile)
                pick.setAutoDefault(False)
                pick.setAccessibleName("Choose " + self.titles[role] + " file")
                pick.setToolTip(
                    "Assign one file to " + self.titles[role] + " regardless of its name."
                )
                self.buttons[role] = pick
                row.addWidget(pick)
        self.remove = remove
        self.refresh({})

    def refresh(self, selected, version=""):
        needed = [role for role, optional in self.files if not optional]
        count = sum(role in selected for role in needed)
        self.heading.setText(f"REQUIRED FILES    {count} / {len(needed)}")
        if version:
            self.version.setText("Firmware " + version)
        else:
            self.version.setText("")
        for role, optional in self.files:
            box = self.boxes[role]
            path = selected.get(role)
            box.setChecked(bool(path))
            if optional:
                optionalSuffix = " (optional)"
            else:
                optionalSuffix = ""
            title = self.titles[role] + optionalSuffix
            if path:
                filenameSuffix = "   /   " + path.name.replace("&", "&&")
            else:
                filenameSuffix = ""
            box.setText(title + filenameSuffix)
            if role in self.buttons:
                if path:
                    self.buttons[role].setText("Change")
                else:
                    self.buttons[role].setText("Choose")
            interactive = bool(self.remove and path)
            box.setAttribute(Qt.WA_TransparentForMouseEvents, not interactive)
            if interactive:
                box.setCursor(Qt.PointingHandCursor)
            else:
                box.setCursor(Qt.ArrowCursor)
            if path:
                if interactive:
                    selectionToolTip = str(path) + "\nClick to remove from selection."
                else:
                    selectionToolTip = str(path) + ""
            else:
                selectionToolTip = title
            box.setToolTip(selectionToolTip)


class FirmwareDialog(QDialog):
    def __init__(self, parent, phone):
        super().__init__(parent)
        self.phone = phone
        self.files = roles(phone)
        self.chosen = {}
        self._vpl = None
        self.folder = phoenixFolder(phone.code)
        self.pairs = []
        self.version = ""
        self.setWindowTitle("Import ROM")
        self.setMinimumWidth(635)
        dialogLayout = QVBoxLayout(self)
        dialogLayout.setContentsMargins(22, 18, 22, 18)
        dialogLayout.setSpacing(12)
        dialogLayout.addWidget(label(f"{phone.displayName}   /   {phone.code}", "title"))
        text = "Select files together or in batches. Use Choose beside a component to assign a file manually."
        if early_import.handles(phone):
            text = "Choose a Phoenix .vpl or select the images below."
            if not phone.engine:
                text = text + (
                    " The emulator checks and stores these files locally. "
                    "This model has no emulated board yet and cannot start."
                )
        if phone.template:
            text = text + (
                f"\nUses the {phone.template.displayName} template. "
                f"Choose files for {phone.code}. Boot support is experimental."
            )
        elif phone.experimental:
            text = text + "\nBoot support for this profile is experimental."
        if phone.state.exists():
            text = text + "\nRebuilding preserves your virtual drives."
        description = label(text)
        description.setWordWrap(True)
        dialogLayout.addWidget(description)
        self.checklist = Checklist(phone, self.remove, self.browse)
        dialogLayout.addWidget(self.checklist.body)
        versionRow = QHBoxLayout()
        dialogLayout.addLayout(versionRow)
        self.versionEdit = QLineEdit()
        self.versionEdit.setAccessibleName("Firmware version")
        self.versionEdit.setPlaceholderText("Enter the version if it is not detected")
        self.versionEdit.setMaxLength(64)

        def refreshSelection(_):
            return self.updateSelection()

        self.versionEdit.textChanged.connect(refreshSelection)
        self.versionHint = label("")
        versionRow.addWidget(label("Firmware version"))
        versionRow.addWidget(self.versionEdit, 1)
        versionRow.addWidget(self.versionHint)
        self.note = label("")
        self.note.setWordWrap(True)
        dialogLayout.addWidget(self.note)
        row = QHBoxLayout()
        dialogLayout.addLayout(row)
        row.addWidget(button("Open archive", self.archive))
        if phone.engine and rom_library.current(phone):
            row.addWidget(button("Use saved ROM", self.useSaved))
        row.addStretch()
        row.addWidget(button("Cancel", self.reject, "subtle"))

        def browseForFirmware():
            return self.browse()

        self.choose = button("Choose files", browseForFirmware, "primary")
        row.addWidget(self.choose)
        self.build = button("Import ROM", self.confirm, "primary")
        row.addWidget(self.build)
        self.updateSelection()

    def archive(self):
        if not QDesktopServices.openUrl(QUrl("http://vintagephonesarchive.go.ro/")):
            self.note.setText("Open http://vintagephonesarchive.go.ro/ in your browser.")

    def useSaved(self):
        try:
            saved = rom_library.savedSelection(self.phone)
            if not saved:
                raise ValueError("The saved ROM is unavailable. Choose the original files.")
        except (OSError, ValueError) as errorDetails:
            self.note.setText(str(errorDetails))
            return
        self.chosen, version = saved
        self._setVersion(version)
        self.updateSelection("Saved files selected. Choose Import ROM to build the phone image.")

    def _setVersion(self, version):
        with QSignalBlocker(self.versionEdit):
            self.versionEdit.setText(version)
            self.versionEdit.setReadOnly(False)

    def merge(self, paths, role=None):
        selected = self.chosen.copy()
        paths = list(paths)
        if (
            not role
            and early_import.handles(self.phone)
            and any(selectedPath.suffix.lower() == ".vpl" for selectedPath in paths)
        ):
            if len(paths) != 1:
                return selected, "Select one Phoenix .vpl by itself, or choose individual images."
            try:
                # The picker previews the selection before accepting it. Reuse
                # that packing list, including its version for renamed files.
                stat = paths[0].stat()
                key = (paths[0], stat.st_mtime_ns, stat.st_size)
                if not self._vpl or self._vpl[0] != key:
                    self._vpl = (key, *early_import.fromVpl(self.phone, paths[0]))
                return self._vpl[1].copy(), ""
            except (OSError, ValueError) as errorDetails:
                return selected, str(errorDetails)
        self._vpl = None
        additions = {}
        extra = 0
        for path in paths:
            key = role or identify(self.phone, path)
            if key not in self.checklist.boxes:
                extra = extra + 1
                continue
            if key in additions:
                return selected, "Select only one file for " + roleName(key) + "."
            if any(path == old and key != other for other, old in selected.items()):
                return selected, path.name + " is already assigned. Uncheck it first to move it."
            additions[key] = path
        selected.update(additions)
        if extra:
            notice = f"Ignored {extra} unrecognized file(s). Use Choose beside a component to assign a file manually."
        else:
            notice = ""
        return selected, notice

    def remove(self, role):
        self.chosen.pop(role, None)
        self.updateSelection()

    def updateSelection(self, notice=""):
        self.checklist.refresh(self.chosen)
        self.pairs = []
        detected = firmwareVersion(self.phone, self.chosen)
        with QSignalBlocker(self.versionEdit):
            if detected or self.versionEdit.isReadOnly():
                self.versionEdit.setText(detected)
            self.versionEdit.setReadOnly(bool(detected))
        self.version = importVersion(self.phone, self.versionEdit.text())
        if detected:
            self.versionHint.setText("Detected")
        else:
            self.versionHint.setText("Manual")
        complete = all(optional or role in self.chosen for role, optional in self.files)
        if complete and self.version:
            try:
                self.pairs = prepare(self.phone, self.chosen, self.version)
            except (ValueError, OSError) as errorDetails:
                notice = str(errorDetails)
        elif complete:
            notice = "Enter the firmware version for these files."
        ready = bool(self.pairs)
        self.build.setEnabled(ready)
        if ready:
            self.choose.setObjectName("")
        else:
            self.choose.setObjectName("primary")
        self.choose.style().unpolish(self.choose)
        self.choose.style().polish(self.choose)
        if ready:
            (self.build).setDefault(True)
        else:
            (self.choose).setDefault(True)
        if ready:
            helpText = "Ready to import. Uncheck a file to remove it."
        elif self.chosen:
            helpText = "Select the remaining files."
        else:
            helpText = (
                "Choose the extracted files for "
                + self.phone.code
                + " from Phoenix or your firmware folder."
            )
        self.note.setText(notice or helpText)

    def confirm(self):
        self.updateSelection()
        if self.pairs:
            with QSignalBlocker(self.versionEdit):
                self.versionEdit.setText(self.version)
            self.accept()

    def makePicker(self, role=None):
        picker = QFileDialog(self)
        picker.setOption(QFileDialog.DontUseNativeDialog)
        if role:
            roleSuffix = "   /   " + roleName(role)
        else:
            roleSuffix = ""
        picker.setWindowTitle("Firmware   /   " + self.phone.code + roleSuffix)
        if role:
            picker.setFileMode(QFileDialog.ExistingFile)
        else:
            picker.setFileMode(QFileDialog.ExistingFiles)
        picker.setViewMode(QFileDialog.Detail)
        if role:
            picker.setLabelText(QFileDialog.Accept, ("Use as " + roleName(role)))
        else:
            picker.setLabelText(QFileDialog.Accept, "Use selection")
        picker.setOption(QFileDialog.HideNameFilterDetails)
        tree = picker.findChild(QTreeView, "treeView")
        if tree:
            tree.header().setStretchLastSection(True)
            for column, width in enumerate((370, 94, 95)):
                tree.setColumnWidth(column, width)
        sidebar = picker.findChild(QListView, "sidebar")
        if sidebar:
            sidebar.setMinimumWidth(128)
        picker.setNameFilter("All files (*)")
        if self.folder:
            picker.setDirectory(self.folder)
        # Native Windows pickers obscure their parent. Mirror the same checklist
        # inside the Qt picker and preview changes without committing on Cancel.
        preview = Checklist(self.phone)
        picker.checklist = preview
        preview.refresh(self.chosen, self.version)
        status = label("")
        status.setWordWrap(True)
        status.hide()
        preview.body.layout().addWidget(status)
        grid = picker.layout()
        grid.addWidget(preview.body, grid.rowCount(), 0, 1, grid.columnCount())

        def refresh():
            paths = [
                Path(selectedPath)
                for selectedPath in picker.selectedFiles()
                if Path(selectedPath).is_file()
            ]
            selected, message = self.merge(paths, role)
            if self._vpl and not message:
                version = self._vpl[2]
            else:
                version = firmwareVersion(self.phone, selected)
            preview.refresh(selected, version)
            self.checklist.refresh(selected, version)
            status.setText(message)
            status.setVisible(bool(message))

        timer = QTimer(picker)
        timer.setSingleShot(True)
        timer.timeout.connect(refresh)

        def changed(*_):
            timer.start(0)

        def selectionChanged(added, removed):
            edit = picker.findChild(QLineEdit, "fileNameEdit")
            if (
                not added
                and removed
                and edit
                and not edit.hasFocus()
                and not any(view.selectionModel().hasSelection() for view in fileViews)
            ):
                edit.clear()
            changed()

        fileViews = [
            view
            for view in picker.findChildren(QTreeView) + picker.findChildren(QListView)
            if view.objectName() in ("treeView", "listView")
        ]
        for view in fileViews:
            if view.selectionModel():
                view.selectionModel().selectionChanged.connect(selectionChanged)
        for line in picker.findChildren(QLineEdit):
            line.textChanged.connect(changed)
        picker.directoryEntered.connect(changed)
        picker.finished.connect(timer.stop)
        screen = self.screen().availableGeometry()
        picker.resize(min(890, screen.width() - 48), min(625, screen.height() - 70))
        return picker

    def browse(self, role=None):
        picker = self.makePicker(role)
        notice = ""
        if picker.exec():
            paths = [Path(selectedPath) for selectedPath in picker.selectedFiles()]
            self.chosen, notice = self.merge(paths, role)
            if self._vpl and not notice:
                self._setVersion(self._vpl[2])
            if paths:
                self.folder = str(paths[0].parent)
        picker.deleteLater()
        self._vpl = None
        self.updateSelection(notice)
