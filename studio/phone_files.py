"""Browse a stopped phone's FAT images or the running phone's own file server."""
import base64
import codecs
from functools import lru_cache
import hashlib
from io import BytesIO
import json
import re
import secrets
import shlex
import stat
from tempfile import TemporaryDirectory
import zipfile

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QHBoxLayout, QMenu,
                               QMessageBox, QPlainTextEdit, QStyle, QTreeWidgetItem, QVBoxLayout)

from studio_phone_files import DRIVES, TEXT_LIMIT, writable
from .card_browser import CardBrowser, readable
from .card_transfer import _LIST_BOOTSTRAP, CardJob, batch
from .design import button, label
from .devices import ROOT
from .memory import storage_layout, storage_mb
from .runner import connect, publish_helper
from .variants import active, route


@lru_cache(maxsize=1)
def _bundle():
    content = BytesIO()
    with zipfile.ZipFile(content, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.write(ROOT / 'studio_phone_files.py', '__main__.py')
        for module in ('studio_files.py', 'studio_card_ops.py', 'studio_file_actions.py',
                       'studio_storage.py', 'studio_live.py', 'studio_probe.py'):
            archive.write(ROOT / module, module)
    return content.getvalue()


def invoke(ssh, request):
    scripts = _bundle()
    message = str(len(scripts)).encode() + b'\n' + scripts + json.dumps(request).encode('ascii') + b'\n'
    command = shlex.join(['python3', '-B', '-c', _LIST_BOOTSTRAP])
    stdin, out, err = ssh.exec_command('cd engine && ' + command, timeout=3600)
    stdin.write(message)
    stdin.channel.shutdown_write()
    raw = out.read()
    if out.channel.recv_exit_status():
        lines = err.read().decode(errors='replace').strip().splitlines()
        raise RuntimeError(lines[-1] if lines else 'Could not open phone files.')
    result = json.loads(raw)
    if 'error' in result:
        raise ValueError(result['error'])
    return result


class PhoneJob(CardJob):
    def __init__(self, session, drive, *args):
        super().__init__(*args)
        self.session = dict(session, drive=drive)

    def transfer(self, ssh):
        request = dict(self.session, op=self.operation, parts=self.parts, records=[])
        if self.operation == 'list':
            return invoke(ssh, request)
        if self.operation in ('read', 'save'):
            files = {}
            request['records'] = [dict(path=self.paths)]
            if self.operation == 'save':
                request['records'][0]['id'] = '00000000'
                request['expected'] = self.destination[0]
        else:
            request['records'], files = batch(self.operation, self.paths)
        if self.operation == 'upload':
            request['conflict'] = 'ask'
        request['stage'] = secrets.token_hex(16)
        staging = 'card-' + request['stage']
        with ssh.open_sftp() as sftp:
            sftp.get_channel().settimeout(120)
            if self.session['live'] and self.operation in ('upload', 'save', 'move', 'rename', 'delete'):
                publish_helper(sftp, ROOT/'guest/file_ops.cpp', 'engine/studio-guest/file_ops.cpp')
            sftp.mkdir(staging, 0o700)
            try:
                for index, (token, source) in enumerate(files.items(), 1):
                    self.progress.emit(f'Uploading {index} of {len(files)}   /   {source.name}')
                    sftp.put(str(source), staging + '/' + token)
                    timestamp = int(source.stat().st_mtime)
                    sftp.utime(staging + '/' + token, (timestamp, timestamp))
                if self.operation == 'save':
                    content = self.destination[1]
                    sftp.putfo(BytesIO(content), staging + '/00000000', file_size=len(content))
                result = invoke(ssh, request)
                if result.get('conflicts'):
                    policy = self.decide(result['conflicts'])
                    if policy not in ('replace', 'skip'):
                        return dict(cancelled=True)
                    request.update(conflict=policy, version=result['version'])
                    result = invoke(ssh, request)
                if self.operation == 'export':
                    self.stats = result
                    self.export(sftp, staging, result['manifest'])
                return result
            finally:
                for item in sftp.listdir_attr(staging):
                    if stat.S_ISREG(item.st_mode) and re.fullmatch('[0-9]{8}', item.filename):
                        sftp.remove(staging + '/' + item.filename)
                sftp.rmdir(staging)

    def run(self):
        try:
            if self.phone.legacy:
                # Only an MMC slot is exposed by these boards. CardJob opens
                # the selected card on demand, using its actual partition offset.
                self.stats = dict(drives=['E'] if storage_layout(self.phone)[1] else [])
                self.result = []
                return
            with connect(self.isInterruptionRequested) as ssh:
                if not self.isInterruptionRequested():
                    self.stats = self.transfer(ssh)
                    self.free = self.stats.get('free')
                    self.result = self.stats.get('entries', [])
        except Exception as exc:
            self.error = str(exc) or 'Could not access phone files.'


def decode_text(raw):
    """Preserve encoding, byte order mark and line endings on round trip."""
    encoding, prefix = 'utf-8', b''
    for bom, codec in ((codecs.BOM_UTF8, 'utf-8'), (codecs.BOM_UTF16_LE, 'utf-16-le'),
                       (codecs.BOM_UTF16_BE, 'utf-16-be')):
        if raw.startswith(bom):
            encoding, prefix = codec, bom
            break
    text = raw[len(prefix):].decode(encoding)
    if any(ord(c) < 32 and c not in '\t\r\n' for c in text):
        raise ValueError('Binary data.')
    newline = re.search(r'\r\n?|\n', text)
    return text, encoding, prefix, newline[0] if newline else '\n'


class TextEditor(QDialog):
    def __init__(self, parent, name, content, format_info):
        super().__init__(parent)
        self.name = name
        self.expected = hashlib.sha256(content).hexdigest()
        self.setWindowTitle(name)
        self.resize(690, 480)
        text, self.encoding, self.bom, self.newline = format_info
        outer = QVBoxLayout(self)
        self.editor = QPlainTextEdit()
        self.editor.setAccessibleName(name)
        self.editor.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.editor.setPlainText(text)
        outer.addWidget(self.editor)
        bar = QHBoxLayout()
        bar.addWidget(label(self.encoding.upper(), 'kicker'))
        bar.addStretch()
        bar.addWidget(button('Cancel', self.reject))
        save = button('Save', self.save, 'primary')
        save.setEnabled(False)
        self.editor.modificationChanged.connect(save.setEnabled)
        QShortcut(QKeySequence.Save, self).activated.connect(save.click)
        bar.addWidget(save)
        outer.addLayout(bar)

    def save(self):
        text = self.editor.toPlainText().replace('\n', self.newline)
        self.content = self.bom + text.encode(self.encoding)
        if len(self.content) > TEXT_LIMIT:
            QMessageBox.warning(self, self.name, 'The text editor supports files up to 1 MB.')
            return
        self.accept()


class PhoneExplorer(CardBrowser):
    def __init__(self, parent, phone, worker):
        super().__init__(parent, phone)
        if worker:
            self.session = dict(live=True, engine=worker.engine, instance=worker.instance, storage=worker.storage)
        else:
            engine, name = route(phone, *active(phone))
            self.session = dict(live=False, engine=engine, instance=name, storage=storage_mb(phone))
        self.setWindowTitle('File explorer')
        self.drive = ''
        self.drives = []
        self.editor = None
        self.temp = None
        volumes = storage_layout(phone)
        self.sizes = {letter: mb or getattr(volume, 'default', 0)
                      for letter, mb, volume in zip('CE', self.session['storage'], volumes)}
        self.home = button('Drives', self.show_drives)
        self.home.setAutoDefault(False)
        self.home.setFocusPolicy(Qt.StrongFocus)
        self.layout().itemAt(1).layout().insertWidget(3, self.home)
        bar = self.layout().itemAt(4).layout()
        self.open_button = button('Open', self.open_drive, 'primary')
        self.open_button.setAutoDefault(False)
        self.open_button.setFocusPolicy(Qt.StrongFocus)
        self.edit_button = button('Edit text', self.edit_text)
        self.edit_button.setAutoDefault(False)
        bar.insertWidget(3, self.edit_button)
        bar.insertWidget(0, self.open_button)
        self.address.setText(self.current_path())
        self.set_drive_view(True)
        self.controls()

    def set_drive_view(self, overview):
        self.files.setAccessibleName('Drives' if overview else 'Phone files')
        self.files.setSelectionMode(QAbstractItemView.SingleSelection if overview else QAbstractItemView.ExtendedSelection)
        self.files.setDragEnabled(not overview)
        self.files.setColumnHidden(1, overview)
        self.files.setHeaderLabels(['Drive', '', 'Capacity', 'Access'] if overview else
                                   ['Name', 'Type', 'Size', 'Date modified'])
        self.files.header().setSectionsClickable(not overview)
        self.files.header().setSortIndicatorShown(not overview)
        self.open_button.setVisible(overview)
        for control in (self.home, self.upload, self.mkdir, self.download):
            control.setVisible(not overview)
        self.edit_button.setVisible(not overview and not self.phone.legacy)
        self.space.clear()

    def render_folder(self, job):
        self.set_drive_view(not self.drive)
        if self.drive:
            self.capacity = self.sizes.get(self.drive, 0)
            if not writable(self.drive, []):
                self.space.setText('READ ONLY')
            elif self.session['live']:
                self.space.setText('LIVE')
            super().render_folder(job)
            return
        self.files.setSortingEnabled(False)
        self.files.clear()
        self.drives = [letter for letter in DRIVES if letter in job.stats['drives']]
        labels = {'C': 'Phone memory', 'D': 'RAM disk', 'E': 'Memory card' if self.phone.legacy else 'Storage',
                  'Y': 'System', 'Z': 'ROM'}
        for letter in self.drives:
            size = self.sizes.get(letter)
            access = 'Read/write' if writable(letter, []) else 'Read only'
            row = QTreeWidgetItem([letter + ':  ' + labels[letter], '', readable(size * 1048576) if size else '', access])
            row.setData(0, Qt.UserRole, letter)
            row.setIcon(0, self.style().standardIcon(QStyle.SP_DriveHDIcon))
            self.files.addTopLevelItem(row)
        if not self.drives:
            self.status.setText('No drives available.')

    def show_drives(self):
        self.start('list', drive='', parts=[])

    def go_up(self):
        if self.parts:
            super().go_up()
        else:
            self.show_drives()

    def open_drive(self):
        if self.open_button.isEnabled():
            self.open_item(self.files.currentItem(), 0)

    def open_item(self, item, column):
        if self.drive:
            super().open_item(item, column)
        elif item and item.data(0, Qt.UserRole) in self.drives:
            self.start('list', drive=item.data(0, Qt.UserRole), parts=[])

    def context_menu(self, point):
        if self.drive:
            return super().context_menu(point)
        if self.job or not self.ready:
            return
        menu = QMenu(self)
        menu.addAction('Open', self.open_drive).setEnabled(self.open_button.isEnabled())
        menu.addAction('Refresh\tF5', self.refresh.click)
        menu.exec(self.files.viewport().mapToGlobal(point))
        menu.deleteLater()

    def go_to_path(self):
        path = self.address.text().strip().replace('/', '\\')
        if not path or path.casefold() == 'drives':
            return self.show_drives()
        drive = self.drive
        if len(path) >= 2 and path[1] == ':':
            drive = path[0].upper()
            path = path[2:]
        if drive not in self.drives:
            self.status.setText('Drive unavailable.')
            return
        self.start('list', drive=drive, parts=[s for s in path.split('\\') if s])

    def can_change(self):
        return writable(self.drive, self.parts) and all(writable(self.drive, self.parts + [n]) for n in self.names())

    def controls(self):
        super().controls()
        if not hasattr(self, 'edit_button'):
            return
        files = self.files.selectedItems()
        idle = self.job is None and self.ready
        self.home.setEnabled(idle and bool(self.drive))
        self.up.setEnabled(idle and bool(self.drive))
        self.open_button.setEnabled(idle and not self.drive and bool(files))
        if not self.drive:
            self.download.setEnabled(False)
        if not writable(self.drive, self.parts):
            self.upload.setEnabled(False)
            self.mkdir.setEnabled(False)
        self.edit_button.setEnabled(not self.phone.legacy and self.download.isEnabled() and self.can_change() and len(files) == 1
                                    and not files[0].data(0, Qt.UserRole)
                                    and (files[0].data(2, Qt.UserRole) or 0) <= TEXT_LIMIT)

    def make_job(self, drive, *args):
        if self.phone.legacy and drive == 'E':
            return CardJob(*args)
        return PhoneJob(self.session, drive, *args)

    def export_selection(self, purpose):
        if not self.download.isEnabled():
            return
        # Keep clipboard files until the next copy or application exit.
        self.temp = TemporaryDirectory(prefix='Interfaz-Phone-', ignore_cleanup_errors=True)
        self.start('export', self.names(), self.temp.name, purpose=purpose)

    def deliver(self, job):
        super().deliver(job)
        if job.purpose == 'copy':
            # A bound method can be weakly referenced by Qt. Keep the directory
            # alive even after the explorer closes, until the clipboard changes.
            QApplication.clipboard().dataChanged.connect(
                lambda temp=self.temp: temp.cleanup(), Qt.SingleShotConnection)
            self.temp = None

    def edit_text(self):
        if self.edit_button.isEnabled():
            self.start('read', self.names())

    def open_editor(self):
        if self.editor.exec():
            self.start('save', [self.editor.name], (self.editor.expected, self.editor.content))
        else:
            self.editor.deleteLater()
            self.editor = None

    def finished_job(self):
        job = self.job
        if not self.closing and ((job.operation == 'read' and not job.error) or job.stats.get('cancelled')):
            self.job = None
            job.deleteLater()
            self.controls()
            if job.stats.get('cancelled'):
                self.status.setText('Copy cancelled.')
                if self.temp:
                    self.temp.cleanup()
                    self.temp = None
                return
            try:
                content = base64.b64decode(job.stats['content'], validate=True)
                info = decode_text(content)
            except ValueError:
                QMessageBox.warning(self, self.windowTitle(), 'Choose a UTF-8 or UTF-16 text file.')
                return
            self.editor = TextEditor(self, job.paths[0], content, info)
            self.open_editor()
            return
        super().finished_job()
        if job.operation == 'save' and self.editor:
            if job.error and not self.closing:
                self.open_editor()
            else:
                self.editor.deleteLater()
                self.editor = None
        if self.temp:
            self.temp.cleanup()
            self.temp = None


def open_explorer(studio):
    phone, worker = studio.phone, studio.worker
    if not phone.engine or not phone.state.is_file():
        return
    if phone.legacy and (worker or not storage_layout(phone)[1]):
        return
    if worker and (worker.stopping or worker.action != 'run'):
        return
    studio.used = True
    dialog = PhoneExplorer(studio, phone, worker)
    studio.phone_files_window = dialog
    try:
        # Keep this phone selected and prevent starting it during offline writes.
        dialog.exec()
    finally:
        studio.phone_files_window = None
        dialog.deleteLater()
        studio.face.setFocus()
