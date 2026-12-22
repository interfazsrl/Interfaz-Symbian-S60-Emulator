"""Match firmware components while keeping both checklists in sync."""
import os
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QTimer, QSignalBlocker
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout,
    QLineEdit, QListView, QTreeView, QVBoxLayout, QSizePolicy)

from .design import button, label, panel
from .variants import roles, identify, firmware_version, prepare
from . import early_import, rom_library


def role_name(role):
    return {'core':'Core', 'rofx':'ROFx'}.get(role, role.upper())


# Friendly examples for profiles whose discovery patterns hide important
# parts of the filename. These are never used as file filters or validators.
_EXAMPLES = {
    ('RM-55', 'core'): 'RM55PEXXXXXX.C0  or  RM-55_XXXXXXXX_PR.C0R',
    ('RM-55', 'rofs2'): 'RM55PEXXXXXX.V01  or  RM-55_XXXXXXXX_PR.v01',
    ('RM-55', 'uda'): 'rm55_XXXXXXX_V2.00.fpsx  or  RM55_XXXXXXXX_U01_uda.fpsx',
    ('RM-530', 'rofs2'): 'rm530_XXXXXXXX_18.01_<language>_QW1_prd.rofs2.fpsx',
    ('RM-530', 'uda'): 'rm530_XXXXXXXX_U007.000_prd.uda.fpsx',
    ('RM-320', 'uda'): 'RM320_XXXXXXXX_025_xxx_U01_uda.fpsx',
    ('RM-356', 'rofs3'): 'RM-356_XXXXXXXX_C01_prd.rofs3.fpsx  (e.g. C01, C02, C03, C04)',
    ('RM-356', 'uda'): 'RM-356_XXXXXXXX_026_000_U01.uda.fpsx',
    ('RM-807', 'rofs2'): 'RM-807_XXXXXXXX_04.01_<language>_79u_prd.rofs2.fpsx',
    ('RM-807', 'rofs3'): 'RM-807_XXXXXXXX_C00.01_79u_prd.rofs3.fpsx',
    ('RM-807', 'uda'): 'RM-807_XXXXXXXX_U11.01_79u.uda.fpsx',
}


def phoenix_folder(code):
    for env in ('ProgramFiles(x86)', 'ProgramFiles'):
        if os.environ.get(env):
            folder = Path(os.environ[env])/'Nokia'/'Phoenix'/'Products'/code
            if folder.is_dir():
                return str(folder)
    return ''


class Checklist:
    def __init__(self, phone, remove=None, choose=None):
        self.body = panel('manifest')
        self.body.setStyleSheet("""
            #manifest {background:#f6f4f0;border:1px solid #e6e1d9;border-radius:7px;}
            #manifest QCheckBox {font:10pt "Consolas";spacing:9px;color:#312e2b;}
            #manifest QCheckBox:checked {color:#89300d;}
            #manifest QLabel#filenameHint {font:9pt "Consolas";color:#56504a;}
            #manifest QPushButton {padding:4px 9px;font:600 9pt "Segoe UI";}
        """)
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(12,10,12,10)
        layout.setSpacing(5)
        header = QHBoxLayout()
        layout.addLayout(header)
        self.heading = label('', 'kicker')
        self.version = label('', 'saved')
        header.addWidget(self.heading)
        header.addStretch()
        header.addWidget(self.version)
        self.guide = label('Filename examples only. Versions and language codes can vary.' if phone.legacy else
                           'Filename examples only. XXXXXXXX marks the version. Language and variant codes can vary.')
        self.guide.setWordWrap(True)
        layout.addWidget(self.guide)
        self.boxes = {}
        self.hints = {}
        self.buttons = {}
        self.files = roles(phone)
        if early_import.handles(phone):
            self.guide.setText('Filename examples only. You can also select one Phoenix .vpl to fill the list.')
        labels = {
            'RM-38': {'rofs2': 'Variant / PPM', 'uda': 'Content / LFFS'},
            'RM-55': {'rofs2': 'ROFS2 / PPM', 'uda': 'Content / UDA'},
        }.get(phone.board_code, {})
        self.titles = {role: labels.get(role, role_name(role)) for role,_ in self.files}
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
                box.clicked.connect(lambda _, key=role: remove(key))
            self.boxes[role] = box
            detail.addWidget(box)
            hint_key = (phone.board_code, role)
            example = (phone.example(_EXAMPLES[hint_key]) if hint_key in _EXAMPLES
                       else name.replace(phone.version, 'XXXXXXXX'))
            hint = label(example, 'filenameHint')
            hint.setContentsMargins(23, 0, 0, 0)
            hint.setWordWrap(True)
            box.setAccessibleDescription('Example filename '+example)
            self.hints[role] = hint
            detail.addWidget(hint)
            if choose:
                pick = button('Choose', lambda _, key=role: choose(key))
                pick.setAutoDefault(False)
                pick.setAccessibleName('Choose '+self.titles[role]+' file')
                pick.setToolTip('Assign one file to '+self.titles[role]+' regardless of its name.')
                self.buttons[role] = pick
                row.addWidget(pick)
        self.remove = remove
        self.refresh({})

    def refresh(self, selected, version=''):
        needed = [role for role, optional in self.files if not optional]
        count = sum(role in selected for role in needed)
        self.heading.setText(f'REQUIRED FILES    {count} / {len(needed)}')
        self.version.setText('Firmware '+version if version else '')
        for role, optional in self.files:
            box = self.boxes[role]
            path = selected.get(role)
            box.setChecked(bool(path))
            title = self.titles[role] + (' (optional)' if optional else '')
            box.setText(title + ('   /   '+path.name.replace('&','&&') if path else ''))
            if role in self.buttons:
                self.buttons[role].setText('Change' if path else 'Choose')
            interactive = bool(self.remove and path)
            box.setAttribute(Qt.WA_TransparentForMouseEvents, not interactive)
            box.setCursor(Qt.PointingHandCursor if interactive else Qt.ArrowCursor)
            box.setToolTip((str(path) + ('\nClick to remove from selection.' if interactive else '')) if path else title)


class FirmwareDialog(QDialog):
    def __init__(self, parent, phone):
        super().__init__(parent)
        self.phone = phone
        self.files = roles(phone)
        self.chosen = {}
        self._vpl = None
        self.folder = phoenix_folder(phone.code)
        self.pairs = []
        self.version = ''
        self.setWindowTitle('Import ROM')
        self.setMinimumWidth(635)
        v = QVBoxLayout(self)
        v.setContentsMargins(22,18,22,18)
        v.setSpacing(12)
        v.addWidget(label(f'{phone.display_name}   /   {phone.code}', 'title'))
        text = 'Select files together or in batches. Use Choose beside a component to assign a file manually.'
        if early_import.handles(phone):
            text = 'Choose a Phoenix .vpl or select the images below.'
            if not phone.engine:
                text += (' The emulator checks and stores these files locally. '
                         'This model has no emulated board yet and cannot start.')
        if phone.template:
            text += (f'\nUses the {phone.template.display_name} template. '
                     f'Choose files for {phone.code}. Boot support is experimental.')
        elif phone.experimental:
            text += '\nBoot support for this profile is experimental.'
        if phone.state.exists():
            text += '\nRebuilding preserves your virtual drives.'
        description = label(text)
        description.setWordWrap(True)
        v.addWidget(description)
        self.checklist = Checklist(phone, self.remove, self.browse)
        v.addWidget(self.checklist.body)
        version_row = QHBoxLayout()
        v.addLayout(version_row)
        self.version_edit = QLineEdit()
        self.version_edit.setAccessibleName('Firmware version')
        self.version_edit.setPlaceholderText('Enter the version if it is not detected')
        self.version_edit.setMaxLength(64)
        self.version_edit.textChanged.connect(lambda _: self.update_selection())
        self.version_hint = label('')
        version_row.addWidget(label('Firmware version'))
        version_row.addWidget(self.version_edit, 1)
        version_row.addWidget(self.version_hint)
        self.note = label('')
        self.note.setWordWrap(True)
        v.addWidget(self.note)
        row = QHBoxLayout()
        v.addLayout(row)
        row.addWidget(button('Open archive', self.archive))
        if phone.engine and rom_library.current(phone):
            row.addWidget(button('Use saved ROM', self.use_saved))
        row.addStretch()
        row.addWidget(button('Cancel', self.reject, 'subtle'))
        self.choose = button('Choose files', lambda: self.browse(), 'primary')
        row.addWidget(self.choose)
        self.build = button('Import ROM', self.confirm, 'primary')
        row.addWidget(self.build)
        self.update_selection()

    def archive(self):
        if not QDesktopServices.openUrl(QUrl('http://vintagephonesarchive.go.ro/')):
            self.note.setText('Open http://vintagephonesarchive.go.ro/ in your browser.')

    def use_saved(self):
        try:
            saved = rom_library.saved_selection(self.phone)
            if not saved:
                raise ValueError('The saved ROM is unavailable. Choose the original files.')
        except (OSError, ValueError) as exc:
            self.note.setText(str(exc))
            return
        self.chosen, version = saved
        self._set_version(version)
        self.update_selection('Saved files selected. Choose Import ROM to build the phone image.')

    def _set_version(self, version):
        with QSignalBlocker(self.version_edit):
            self.version_edit.setText(version)
            self.version_edit.setReadOnly(False)

    def merge(self, paths, role=None):
        selected = self.chosen.copy()
        paths = list(paths)
        if not role and early_import.handles(self.phone) and any(p.suffix.lower()=='.vpl' for p in paths):
            if len(paths) != 1:
                return selected, 'Select one Phoenix .vpl by itself, or choose individual images.'
            try:
                # The picker previews the selection before accepting it. Reuse
                # that packing list, including its version for renamed files.
                stat = paths[0].stat()
                key = (paths[0], stat.st_mtime_ns, stat.st_size)
                if not self._vpl or self._vpl[0] != key:
                    self._vpl = (key, *early_import.from_vpl(self.phone, paths[0]))
                return self._vpl[1].copy(), ''
            except (OSError, ValueError) as exc:
                return selected, str(exc)
        self._vpl = None
        additions = {}
        extra = 0
        for path in paths:
            key = role or identify(self.phone, path)
            if key not in self.checklist.boxes:
                extra += 1
                continue
            if key in additions:
                return selected, 'Select only one file for '+role_name(key)+'.'
            if any(path==old and key!=other for other, old in selected.items()):
                return selected, path.name+' is already assigned. Uncheck it first to move it.'
            additions[key] = path
        selected.update(additions)
        notice = (f'Ignored {extra} unrecognized file(s). Use Choose beside a component to assign a file manually.'
                  if extra else '')
        return selected, notice

    def remove(self, role):
        self.chosen.pop(role, None)
        self.update_selection()

    def update_selection(self, notice=''):
        self.checklist.refresh(self.chosen)
        self.pairs = []
        detected = firmware_version(self.phone, self.chosen)
        with QSignalBlocker(self.version_edit):
            if detected or self.version_edit.isReadOnly():
                self.version_edit.setText(detected)
            self.version_edit.setReadOnly(bool(detected))
        self.version = self.version_edit.text().strip()
        self.version_hint.setText('Detected' if detected else 'Manual')
        complete = all(optional or role in self.chosen for role, optional in self.files)
        if complete and self.version:
            try:
                self.pairs = prepare(self.phone, self.chosen, self.version)
            except (ValueError, OSError) as exc:
                notice = str(exc)
        elif complete:
            notice = 'Enter the firmware version for these files.'
        ready = bool(self.pairs)
        self.build.setEnabled(ready)
        self.choose.setObjectName('' if ready else 'primary')
        self.choose.style().unpolish(self.choose)
        self.choose.style().polish(self.choose)
        (self.build if ready else self.choose).setDefault(True)
        help_text = ('Ready to import. Uncheck a file to remove it.' if ready else
                     'Select the remaining files.' if self.chosen else
                     'Choose the extracted files for '+self.phone.code+' from Phoenix or your firmware folder.')
        self.note.setText(notice or help_text)

    def confirm(self):
        self.update_selection()
        if self.pairs:
            self.accept()

    def make_picker(self, role=None):
        picker = QFileDialog(self)
        picker.setOption(QFileDialog.DontUseNativeDialog)
        picker.setWindowTitle('Firmware   /   '+self.phone.code+('   /   '+role_name(role) if role else ''))
        picker.setFileMode(QFileDialog.ExistingFile if role else QFileDialog.ExistingFiles)
        picker.setViewMode(QFileDialog.Detail)
        picker.setLabelText(QFileDialog.Accept, 'Use as '+role_name(role) if role else 'Use selection')
        picker.setOption(QFileDialog.HideNameFilterDetails)
        tree = picker.findChild(QTreeView,'treeView')
        if tree:
            tree.header().setStretchLastSection(True)
            for col, width in enumerate((370, 94, 95)):
                tree.setColumnWidth(col, width)
        sidebar = picker.findChild(QListView, 'sidebar')
        if sidebar:
            sidebar.setMinimumWidth(128)
        picker.setNameFilter('All files (*)')
        if self.folder:
            picker.setDirectory(self.folder)
        # Native Windows pickers obscure their parent. Mirror the same checklist
        # inside the Qt picker and preview changes without committing on Cancel.
        preview = Checklist(self.phone)
        picker.checklist = preview
        preview.refresh(self.chosen, self.version)
        status = label('')
        status.setWordWrap(True)
        status.hide()
        preview.body.layout().addWidget(status)
        grid = picker.layout()
        grid.addWidget(preview.body, grid.rowCount(), 0, 1, grid.columnCount())
        def refresh():
            paths = [Path(p) for p in picker.selectedFiles() if Path(p).is_file()]
            selected, message = self.merge(paths, role)
            version = self._vpl[2] if self._vpl and not message else firmware_version(self.phone, selected)
            preview.refresh(selected, version)
            self.checklist.refresh(selected, version)
            status.setText(message)
            status.setVisible(bool(message))
        timer = QTimer(picker)
        timer.setSingleShot(True)
        timer.timeout.connect(refresh)
        def changed(*_):
            timer.start(0)
        def selection_changed(added, removed):
            edit = picker.findChild(QLineEdit, 'fileNameEdit')
            if (not added and removed and edit and not edit.hasFocus()
                    and not any(view.selectionModel().hasSelection() for view in file_views)):
                edit.clear()
            changed()
        file_views = [view for view in picker.findChildren(QTreeView) + picker.findChildren(QListView)
                      if view.objectName() in ('treeView', 'listView')]
        for view in file_views:
            if view.selectionModel():
                view.selectionModel().selectionChanged.connect(selection_changed)
        for line in picker.findChildren(QLineEdit):
            line.textChanged.connect(changed)
        picker.directoryEntered.connect(changed)
        picker.finished.connect(timer.stop)
        screen = self.screen().availableGeometry()
        picker.resize(min(890,screen.width()-48), min(625,screen.height()-70))
        return picker

    def browse(self, role=None):
        picker = self.make_picker(role)
        notice = ''
        if picker.exec():
            paths = [Path(p) for p in picker.selectedFiles()]
            self.chosen, notice = self.merge(paths, role)
            if self._vpl and not notice:
                self._set_version(self._vpl[2])
            if paths:
                self.folder = str(paths[0].parent)
        picker.deleteLater()
        self._vpl = None
        self.update_selection(notice)
