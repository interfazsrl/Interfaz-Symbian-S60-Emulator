"""Bluetooth file exchange. A received name is never used as a path."""
from pathlib import Path
import re
from PySide6.QtCore import Signal, QThread, QIODevice, QSaveFile, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QListWidget,
    QComboBox, QFileDialog, QSizePolicy)
from .design import label,button,panel

LIMIT = 16*1024*1024


def display_name(name):
    name = ''.join(c for c in name if c.isprintable())
    name = re.sub(r'[<>:"/\\|?*]', '_', name).strip(' .')[:110].rstrip(' .')
    if not name or re.match(r'^(CON|PRN|NUL|AUX|COM[0-9]|LPT[0-9]) *(\.|$)',name,re.I):
        return 'Bluetooth file'
    return name


class WindowsJob(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, func, *args):
        super().__init__()
        self.func,self.args = func,args

    def run(self):
        try:
            self.result.emit(self.func(*self.args))
        except Exception as exc:
            self.failed.emit(str(exc))


class BluetoothDialog(QDialog):
    def __init__(self,parent):
        super().__init__(parent)
        self.setWindowTitle('Bluetooth files')
        self.resize(536,412)
        self.setMinimumWidth(462)
        self.host = parent
        self.pending = []
        self.job = None
        self.setSizeGripEnabled(True)
        box = QVBoxLayout(self)
        box.setContentsMargins(22,18,22,18)
        box.setSpacing(10)
        row = QHBoxLayout()
        self.title = label('', 'title')
        self.title.setWordWrap(True)
        row.addWidget(self.title,1)
        self.status = label('', 'saved')
        row.addWidget(self.status)
        box.addLayout(row)
        row = QHBoxLayout()
        self.upload = button('Send to phone',self.choose,'primary')
        self.upload.setToolTip('Up to 16 MB per file')
        row.addWidget(self.upload)
        row.addStretch()
        self.peer = button('Open another virtual phone',parent.second_phone)
        self.peer.setToolTip('Open a different profile in a new window')
        row.addWidget(self.peer)
        box.addLayout(row)
        box.addSpacing(6)
        box.addWidget(label('RECEIVED FROM SYMBIAN', 'kicker'))
        self.list = QListWidget()
        self.list.setMinimumHeight(72)
        self.list.setTextElideMode(Qt.ElideNone)
        box.addWidget(self.list,1)
        self.list.currentRowChanged.connect(self.update_buttons)
        row = QHBoxLayout()
        self.save = button('Save as...',self.save_received)
        self.remove = button('Discard',self.discard)
        self.forward = button('Forward to device...',self.forward_selected)
        row.addWidget(self.save)
        row.addWidget(self.forward)
        row.addStretch()
        row.addWidget(self.remove)
        box.addLayout(row)
        rule = panel('rule')
        rule.setFixedHeight(1)
        box.addWidget(rule)
        row = QHBoxLayout()
        self.receive = button('Receive on host',self.receive_windows)
        self.receive.setToolTip('Receive a file from a physical device')
        row.addWidget(self.receive)
        row.addWidget(button('Host Bluetooth settings', self.windows_settings))
        row.addStretch()
        row.addWidget(button('Close',self.close))
        box.addLayout(row)
        self.note = label('')
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.note.hide()
        box.addWidget(self.note)
        self.refresh()

    def feedback(self, text):
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def windows_settings(self):
        if not QDesktopServices.openUrl(QUrl('ms-settings:bluetooth')):
            self.feedback('Open Bluetooth settings on the host.')

    def refresh(self):
        w = self.host.worker
        self.title.setText(self.host.phone.display_name)
        self.peer.setEnabled(self.host.can_open_peer())
        enabled = bool(w and w.action=='run' and not w.stopping and getattr(w,'bluetooth',False))
        scan = getattr(w,'bt_scan',0) if enabled else 0
        self.upload.setEnabled(bool(scan & 2))
        if not self.host.has_bluetooth:
            msg = 'No Bluetooth driver'
        elif not enabled:
            msg = 'Phone off' if self.host.bluetooth.isChecked() else 'Bluetooth off'
        elif scan & 2:
            msg = 'Bluetooth on   /   '+('Visible' if scan & 1 else 'Hidden')
        else:
            msg = 'Bluetooth off in Symbian'
        self.status.setText(msg)
        self.update_buttons()

    def update_buttons(self):
        active = 0 <= self.list.currentRow() < len(self.pending)
        self.save.setEnabled(active)
        self.remove.setEnabled(active)
        self.forward.setEnabled(active and self.job is None)

    def choose(self):
        filename,_ = QFileDialog.getOpenFileName(self,'Send to phone')
        if not filename:
            return
        path = Path(filename)
        try:
            if len(path.name.encode('utf-16-be'))>220 or not path.is_file() or path.stat().st_size>LIMIT:
                raise ValueError('Choose a file up to 16 MB with a name up to 110 characters.')
        except (ValueError,OSError) as exc:
            self.feedback(str(exc))
            return
        w = self.host.worker
        if w and not w.stopping and w.bluetooth and w.bt_scan & 2:
            self.feedback('Waiting for the phone to accept the file...')
            w.send('bt-upload',path)

    def incoming(self,name,data):
        name = display_name(name)
        if len(self.pending)>=16 or sum(len(d) for _,d in self.pending)+len(data)>LIMIT*4:
            self.feedback('Inbox full. Save the file or cancel to discard it.')
            self.save_data(name,data)
            return
        self.pending.append((name,data))
        self.list.addItem(f'{name}    /    {len(data):,} bytes')
        self.list.setCurrentRow(len(self.pending)-1)
        self.feedback('')
        self.refresh()
        self.show()
        self.raise_()

    def discard(self):
        idx = self.list.currentRow()
        if idx>=0:
            self.pending.pop(idx)
            self.list.takeItem(idx)
        self.update_buttons()

    def save_received(self):
        idx = self.list.currentRow()
        name,data = self.pending[idx]
        if self.save_data(name,data):
            self.list.setCurrentRow(idx)
            self.discard()

    def save_data(self,name,data):
        filename,_ = QFileDialog.getSaveFileName(self,'Save Bluetooth file',name)
        if not filename:
            return
        out = QSaveFile(filename)
        if not out.open(QIODevice.WriteOnly) or out.write(data)!=len(data) or not out.commit():
            self.feedback('Could not save this file. '+out.errorString())
            return
        self.feedback('')
        return True

    def receive_windows(self):
        from .bt_windows import receive_file
        try:
            receive_file()
        except (OSError,ValueError) as exc:
            self.feedback(str(exc))

    def forward_selected(self):
        from .bt_windows import paired_devices
        name,data = self.pending[self.list.currentRow()]
        self.feedback('Checking paired devices...')
        self.to_forward = name,data
        self.run_job(paired_devices,self.pick)

    def run_job(self,func,success,*args):
        job = self.job = WindowsJob(func,*args)
        self.update_buttons()
        job.result.connect(success)
        job.failed.connect(self.feedback)
        job.finished.connect(self.idle)
        job.start()

    def idle(self):
        if self.job is self.sender():
            self.job = None
            self.update_buttons()
        self.sender().deleteLater()

    def pick(self,devices):
        from .bt_windows import send_file
        name,data = self.to_forward
        self.to_forward = None
        if not devices:
            self.feedback('Pair a device in Host Bluetooth settings.')
            return
        dlg = QDialog(self)
        dlg.setWindowTitle('Forward to device')
        box = QVBoxLayout(dlg)
        filename = label(name, 'stepHeading')
        filename.setWordWrap(True)
        box.addWidget(filename)
        options = QComboBox()
        for title,addr in devices:
            options.addItem(f'{title}  ({addr & 65535:04X})',addr)
        box.addWidget(options)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button('Cancel',dlg.reject))
        row.addWidget(button('Send file',dlg.accept,'primary'))
        box.addLayout(row)
        if dlg.exec()==QDialog.Accepted:
            self.feedback('Sending via host Bluetooth...')
            self.run_job(send_file, self.sent, options.currentData(), name, data)
        else:
            self.feedback('')

    def sent(self,result):
        self.feedback('File sent.')
