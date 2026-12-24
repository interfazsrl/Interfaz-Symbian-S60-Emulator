"""Shared file browser, transfers and navigation for phone drives."""
from pathlib import Path
from datetime import datetime, timezone
import tempfile
from PySide6.QtCore import Qt, QTimer, QSize, QMimeData, QUrl, QEvent
from PySide6.QtGui import QColor, QDrag, QPainter, QPen, QShortcut, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QInputDialog, QLineEdit, QMenu, QMessageBox, QSizePolicy, QStyle,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)
from .card_transfer import CardJob
from .design import button, label
from .memory import storage_layout, storage_mb
from .upload_picker import UploadPicker


def readable(size):
    if size is None:
        return ''
    for unit in ('bytes', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return f'{size:,} bytes' if unit == 'bytes' else f'{size:,.1f} {unit}'
        size /= 1024


class Entry(QTreeWidgetItem):
    def __init__(self, row):
        name = row['name']
        ext = Path(name).suffix[1:].upper()
        kind = 'Folder' if row['dir'] else (ext + ' file' if ext else 'File')
        modified=row.get('modified') or ''
        if modified:
            modified=datetime.fromisoformat(modified).replace(tzinfo=timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M')
        super().__init__([name, kind, readable(row['size']), modified])
        self.setData(0, Qt.UserRole, row['dir'])
        self.setData(2, Qt.UserRole, row['size'])
        self.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
        self.setToolTip(0, name)

    def __lt__(self, other):
        tree = self.treeWidget()
        col = tree.sortColumn()
        if self.data(0, Qt.UserRole) != other.data(0, Qt.UserRole):
            # Keep folders at the top even with descending sort.
            return self.data(0, Qt.UserRole) == (tree.header().sortIndicatorOrder() == Qt.AscendingOrder)
        def value(item):
            key = (item.data(2, Qt.UserRole) or 0) if col == 2 else item.text(col).casefold()
            return key, item.text(0).casefold()
        return value(self) < value(other)


class LoadingRing(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName('Loading folder')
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
        painter.setBrush(QColor('#fffdfa'))
        painter.drawEllipse(self.rect())
        ring = self.rect().adjusted(7, 7, -7, -7)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor('#ebe5de'), 3))
        painter.drawEllipse(ring)
        painter.setPen(QPen(QColor('#ff4800'), 3, Qt.SolidLine, Qt.RoundCap))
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
        self.browser.export_selection('drag')

    def dragEnterEvent(self, event):
        self.browser.dragEnterEvent(event)

    def dragMoveEvent(self, event):
        self.browser.dragEnterEvent(event)
        if event.isAccepted():
            self.setAutoScroll(True)

    def dropEvent(self, event):
        row = self.itemAt(event.position().toPoint())
        sub = row.text(0) if row and row.data(0, Qt.UserRole) else None
        self.browser.receive(event, sub)


class CardBrowser(QDialog):
    def __init__(self, parent, phone):
        super().__init__(parent)
        self.setWindowTitle('Memory card')
        self.setAcceptDrops(True)
        self.phone = phone
        self.drive = 'E'
        self.job = None
        self.closing = False
        self.parts = []
        self.ready = False
        self.back_stack, self.forward_stack = [], []
        self.cut = None
        self.drag_source = None
        self.resize(820, 532)
        self.setMinimumSize(620, 385)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label(phone.display_name, 'title'))
        head.addStretch()
        capacity = storage_mb(phone)[1] or getattr(storage_layout(phone)[1], 'default', 0)
        self.capacity = capacity
        self.space = label(f'MEMORY CARD    /    {capacity} MB', 'kicker')
        head.addWidget(self.space)
        outer.addLayout(head)
        nav = QHBoxLayout()
        self.back = button('Back', lambda: self.history(-1))
        self.forward = button('Forward', lambda: self.history(1))
        self.up = button('Up', self.go_up)
        self.up.setToolTip('Open the parent folder (Alt+Up)')
        self.address = QLineEdit()
        self.address.setAccessibleName('Current folder')
        self.address.returnPressed.connect(self.go_to_path)
        self.refresh = button('Refresh', lambda: self.start('list'))
        for b in (self.back, self.forward, self.up):
            nav.addWidget(b)
        nav.addWidget(self.address, 1)
        nav.addWidget(self.refresh)
        outer.addLayout(nav)

        self.files = FileList(self)
        self.files.setHeaderLabels(['Name', 'Type', 'Size', 'Date modified'])
        self.files.setAccessibleName('Memory card files')
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setRootIsDecorated(False)
        self.files.setUniformRowHeights(True)
        self.files.setIconSize(QSize(18, 18))
        self.files.setStyleSheet('QTreeWidget::item {height:28px;} QTreeWidget::item:selected {background:#FF4800;color:white;}')
        header = self.files.header()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col, width in ((1,108),(2,102),(3,150)):
            self.files.setColumnWidth(col,width)
        self.files.sortByColumn(0,Qt.AscendingOrder)
        self.files.setSortingEnabled(True)
        self.files.itemActivated.connect(self.open_item)
        self.files.itemSelectionChanged.connect(self.controls)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.context_menu)
        self.files.installEventFilter(self)
        outer.addWidget(self.files, 1)
        self.status = label('')
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        outer.addWidget(self.status)
        bar = QHBoxLayout()
        self.mkdir = button('New folder', self.new_folder)
        self.download = button('Download', self.get_files)
        self.download.setToolTip('Save selected files and folders on this PC')
        self.upload = button('Upload', self.add_files, 'primary')
        self.upload.setToolTip('Choose files and folders together. Subfolders are included.')
        self.close_button = button('Close', self.reject)
        for b in (self.mkdir, self.download, self.upload, self.close_button):
            b.setFocusPolicy(Qt.StrongFocus)
            if b is self.close_button:
                bar.addStretch()
            bar.addWidget(b)
        for b in (self.back,self.forward,self.up,self.refresh,self.mkdir,self.download,self.upload,self.close_button):
            b.setAutoDefault(False)
        outer.addLayout(bar)
        for key, action in [('Alt+Left',self.back.click), ('Alt+Right',self.forward.click),
                            ('Alt+Up',self.up.click), ('F5',self.refresh.click),
                            ('Ctrl+Shift+N',self.mkdir.click), ('Ctrl+L',self.focus_address)]:
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(action)
        self.controls()
        QTimer.singleShot(0, self, lambda: self.start('list'))

    def controls(self):
        idle = self.job is None
        enabled = idle and self.ready
        self.up.setEnabled(enabled and bool(self.parts))
        self.back.setEnabled(enabled and bool(self.back_stack))
        self.forward.setEnabled(enabled and bool(self.forward_stack))
        self.refresh.setEnabled(idle)
        self.close_button.setEnabled(idle or self.job.operation == 'list')
        for widget in (self.address, self.files, self.mkdir, self.upload):
            widget.setEnabled(enabled)
        self.download.setEnabled(enabled and bool(self.files.selectedItems()))

    def names(self):
        return [row.text(0) for row in self.files.selectedItems()]

    def focus_address(self):
        self.address.setFocus()
        self.address.selectAll()

    def go_to_path(self):
        path = self.address.text().strip().replace('/', '\\')
        if path[:2].upper() == self.drive + ':':
            path = path[2:]
        self.start('list', parts=[s for s in path.split('\\') if s])

    def history(self, step):
        stack = self.back_stack if step < 0 else self.forward_stack
        if stack:
            drive, parts = stack[-1]
            self.start('list', drive=drive, parts=parts, history=step)

    def go_up(self):
        self.start('list', parts=self.parts[:-1])

    def current_path(self):
        return self.drive + ':\\' + '\\'.join(self.parts) if self.drive else 'Drives'

    def open_item(self, item, column):
        if item.data(0, Qt.UserRole):
            self.start('list', parts=self.parts + [item.text(0)])
        elif self.download.isEnabled():
            self.get_files()

    def new_folder(self):
        name, ok = QInputDialog.getText(self, 'New folder', 'Folder name')
        if ok and name.strip():
            self.start('mkdir', [name.strip()])

    def add_files(self):
        picker = UploadPicker(self)
        if picker.exec() and picker.paths:
            self.start('upload', picker.paths)
        picker.deleteLater()

    def get_files(self):
        if not self.download.isEnabled():
            return
        dest = QFileDialog.getExistingDirectory(self, 'Download to folder')
        if dest:
            self.start('export', self.names(), dest)

    def rename_item(self):
        names = self.names()
        if len(names) != 1:
            return
        name, ok = QInputDialog.getText(self, 'Rename', 'New name', text=names[0])
        if ok and name.strip() and name.strip() != names[0]:
            self.start('rename', [(names[0],name.strip())])

    def delete_items(self):
        names = self.names()
        if not names:
            return
        prompt = QMessageBox(self)
        prompt.setIcon(QMessageBox.Warning)
        prompt.setWindowTitle('Delete from ' + self.drive + ':')
        prompt.setTextFormat(Qt.PlainText)
        target = f'"{names[0]}"' if len(names) == 1 else f'{len(names)} selected items'
        prompt.setText(f'Permanently delete {target} from {self.address.text()}?')
        prompt.setInformativeText('This includes all files and subfolders.')
        prompt.setDetailedText('\n'.join(names))
        delete = prompt.addButton('Delete', QMessageBox.DestructiveRole)
        prompt.setDefaultButton(prompt.addButton(QMessageBox.Cancel))
        prompt.exec()
        if prompt.clickedButton() is delete:
            self.start('delete', names)

    def can_change(self):
        return True

    def context_menu(self, point):
        if self.job or not self.ready:
            return
        items = self.files.selectedItems()
        menu = QMenu(self)
        if len(items) == 1 and items[0].data(0, Qt.UserRole):
            menu.addAction('Open', lambda: self.open_item(items[0],0))
            menu.addSeparator()
        menu.addAction('Cut\tCtrl+X', self.cut_items).setEnabled(bool(items) and self.can_change())
        menu.addAction('Copy\tCtrl+C', lambda: self.export_selection('copy')).setEnabled(bool(items))
        menu.addAction('Paste\tCtrl+V', self.paste).setEnabled(self.upload.isEnabled() and bool(self.cut or self.clipboard_paths()))
        menu.addAction('Rename\tF2', self.rename_item).setEnabled(len(items)==1 and self.can_change())
        menu.addAction('Delete\tDel', self.delete_items).setEnabled(bool(items) and self.can_change())
        menu.addSeparator()
        menu.addAction('New folder\tCtrl+Shift+N', self.mkdir.click).setEnabled(self.mkdir.isEnabled())
        menu.addAction('Select all\tCtrl+A', self.files.selectAll)
        menu.addAction('Refresh\tF5', self.refresh.click)
        menu.exec(self.files.viewport().mapToGlobal(point))
        menu.deleteLater()

    def eventFilter(self, obj, event):
        if obj is self.files and event.type()==QEvent.KeyPress and self.ready and not self.job:
            key = event.key()
            if event.modifiers()==Qt.ControlModifier:
                if key==Qt.Key_C:self.export_selection('copy');return True
                if key==Qt.Key_X and self.can_change():self.cut_items();return True
                if key==Qt.Key_V and self.upload.isEnabled():self.paste();return True
            if event.modifiers()==Qt.NoModifier:
                if key==Qt.Key_Backspace:self.up.click();return True
                if key==Qt.Key_Delete and self.can_change():self.delete_items();return True
                if key==Qt.Key_F2 and self.can_change():self.rename_item();return True
                if key==Qt.Key_Escape and self.cut:
                    self.cut=None
                    self.status.setText('Move cancelled.')
                    return True
        return super().eventFilter(obj,event)

    @staticmethod
    def clipboard_paths():
        data = QApplication.clipboard().mimeData()
        if not data or not data.hasUrls():
            return []
        return [u.toLocalFile() for u in data.urls() if u.isLocalFile()]

    def cut_items(self):
        if self.names():
            self.cut = (list(self.parts),self.names())
            QApplication.clipboard().dataChanged.connect(self.cancel_cut,Qt.SingleShotConnection)
            self.status.setText('Press Ctrl+V in another folder to move. Esc cancels.')

    def cancel_cut(self):
        self.cut = None

    def paste(self):
        if self.cut:
            source, names = self.cut
            if source != self.parts:
                self.start('move', [(name,self.parts) for name in names], parts=source)
            else:
                self.status.setText('Choose another folder to move these items.')
        else:
            paths = self.clipboard_paths()
            if paths:
                self.start('upload',paths)

    def export_selection(self, purpose):
        if not self.download.isEnabled():
            return
        # Explorer requires real local files for CF_HDROP. Keep the exported
        # snapshot available after this window closes and the card is detached.
        try:
            dest = tempfile.mkdtemp(prefix='Interfaz-Card-')
        except OSError as exc:
            QMessageBox.warning(self, self.windowTitle(), str(exc))
            return
        self.start('export', self.names(), dest, purpose=purpose)

    def deliver(self, job):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(Path(job.destination)/name)) for name in job.paths])
        if job.purpose=='copy':
            self.cancel_cut()
            QApplication.clipboard().setMimeData(mime)
            self.status.setText('Copied. Press Ctrl+V to paste.')
            return
        if not QApplication.mouseButtons() & Qt.LeftButton:
            self.status.setText('Drag cancelled. Hold the mouse button until the copy cursor appears.')
            return
        drag = QDrag(self.files)
        drag.setMimeData(mime)
        self.drag_source = list(job.paths)
        self.status.setText('Drop in a folder to copy.')
        try:
            drag.exec(Qt.CopyAction,Qt.CopyAction)
        finally:
            self.drag_source = None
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
        if self.drag_source is not None and (not sub or sub in self.drag_source):
            return
        event.setDropAction(Qt.CopyAction)
        event.accept()
        paths = [u.toLocalFile() for u in urls]
        if sub:
            self.start('upload', paths, parts=self.parts+[sub])
        else:
            self.start('upload', paths)

    def conflict_dialog(self, paths):
        prompt = QMessageBox(self)
        prompt.setIcon(QMessageBox.Question)
        prompt.setWindowTitle('Replace or skip files')
        prompt.setTextFormat(Qt.PlainText)
        count = len(paths)
        prompt.setText('The destination already contains ' +
                       ('one item with this name.' if count==1 else f'{count} items with matching names.'))
        prompt.setInformativeText('Apply this choice to all conflicts, including subfolders. Other files in existing folders are kept.')
        prompt.setDetailedText('\n'.join('\\'.join(path) for path in paths))
        replace = prompt.addButton('Replace all', QMessageBox.AcceptRole)
        skip = prompt.addButton('Skip existing', QMessageBox.ActionRole)
        cancel = prompt.addButton(QMessageBox.Cancel)
        prompt.setDefaultButton(skip)
        prompt.setEscapeButton(cancel)
        prompt.exec()
        return 'replace' if prompt.clickedButton() is replace else 'skip' if prompt.clickedButton() is skip else 'cancel'

    def resolve(self, paths):
        job = self.job
        try:
            job.answer = self.conflict_dialog(paths)
        finally:
            job.answered.set()

    def make_job(self, drive, *args):
        return CardJob(*args)

    def start(self, op, paths=(), destination=None, *, drive=None, parts=None, history=0, purpose=''):
        if self.job is not None:
            return
        drive = self.drive if drive is None else drive
        self.job = self.make_job(drive, self.phone, op, self.parts if parts is None else parts, paths, destination)
        self.job.drive = drive
        self.job.history = history
        self.job.purpose = purpose
        self.job.ask_user = True
        self.job.conflicts.connect(self.resolve,Qt.QueuedConnection)
        self.status.clear()
        self.job.progress.connect(self.status.setText)
        self.job.finished.connect(self.finished_job)
        self.controls()
        self.files.loader.setVisible(op == 'list')
        self.job.start()

    def finished_job(self):
        job, self.job = self.job, None
        self.files.loader.hide()
        job.deleteLater()
        if self.closing:
            super().reject()
            return
        if job.error:
            self.address.setText(self.current_path())
            self.controls()
            self.status.setText('Could not complete the operation. Refresh to check the folder.')
            QMessageBox.warning(self, self.windowTitle(), job.error)
            return
        if job.operation=='move':
            self.cancel_cut()
            self.start('list',purpose='moved')
            return
        current = self.drive, self.parts
        if self.ready and current != (job.drive, job.parts):
            if job.history==-1:
                self.forward_stack.append(current)
                self.back_stack.pop()
            else:
                self.back_stack.append(current)
                if job.history==1:
                    self.forward_stack.pop()
                else:
                    self.forward_stack.clear()
        if self.drive != job.drive:
            self.cancel_cut()
        self.drive, self.parts = job.drive, job.parts
        self.ready = True
        self.address.setText(self.current_path())
        self.render_folder(job)
        self.controls()
        self.files.setFocus()
        if job.purpose in ('copy','drag') and not job.stats.get('cancelled'):
            self.deliver(job)

    def render_folder(self, job):
        if isinstance(job.free, int):
            total = f' of {self.capacity} MB' if self.capacity else ''
            self.space.setText(f'{readable(job.free)} free{total}')
        self.files.setSortingEnabled(False)
        self.files.clear()
        style = self.style()
        for row in job.result:
            item = Entry(row)
            item.setIcon(0, style.standardIcon(QStyle.SP_DirIcon if row['dir'] else QStyle.SP_FileIcon))
            self.files.addTopLevelItem(item)
        self.files.setSortingEnabled(True)
        count = len(job.result)
        summary = { 'export':'Download complete.', 'rename':'Item renamed.', 'delete':'Selection deleted.',
                    'mkdir':'Folder created.', 'save':'File saved.' }.get(job.operation, '')
        if job.operation=='upload':
            summary = '    /    '.join(f'{job.stats.get(k,0)} {k}' for k in ('uploaded','replaced','skipped'))
        if job.purpose=='moved':
            summary = 'Selection moved.'
        if job.stats.get('cancelled'):
            summary = 'Copy cancelled.'
        elif job.operation=='export' and job.stats.get('skipped'):
            summary = f"Download complete. Skipped {job.stats['skipped']} existing files."
        total = '1 item' if count == 1 else f'{count} items'
        self.status.setText(total + ('    /    ' + summary if summary else ''))

    def reject(self):
        if self.job is None:
            super().reject()
        elif self.job.operation == 'list':
            self.closing = True
            self.job.requestInterruption()

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore()
            self.reject()
        else:
            super().closeEvent(event)
