"""Opt-in Windows preview, live camera sharing and JPEG transfer."""
from datetime import datetime
import os
from pathlib import Path
import time
from uuid import uuid4

from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QImageReader, QPainter
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout,
                               QSizePolicy, QVBoxLayout, QWidget)

from .design import button, label
from .devices import DATA

if os.name == 'nt':
    # Use the same native capture backend in source and portable installations.
    os.environ.setdefault('QT_MEDIA_BACKEND', 'windows')

try:
    from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
except (ImportError, OSError):
    # Existing JPEGs remain usable on installations without Qt Multimedia.
    QCamera = QMediaCaptureSession = QMediaDevices = QVideoSink = None


def save_photo(image):
    folder = DATA / 'photos'
    folder.mkdir(parents=True, exist_ok=True)
    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    if not image.save(data, 'JPEG', 95):
        raise ValueError('Could not encode the captured frame as a JPEG.')
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    path = folder / f'Interfaz_{stamp}_{uuid4().hex[:8]}.jpg'
    # Exclusive creation protects existing photos even on a name collision.
    with path.open('xb') as stream:
        stream.write(bytes(data.data()))
    return path


def read_photo(path):
    if path.suffix.lower() not in ('.jpg', '.jpeg') or not path.is_file():
        raise ValueError('Choose an existing JPEG file.')
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    if not reader.canRead() or bytes(reader.format()).lower() not in (b'jpeg', b'jpg'):
        raise ValueError('This file is not a JPEG.')
    image = reader.read()
    if image.isNull():
        raise ValueError('Could not decode this JPEG.')
    return image


class Preview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 165)
        self.image = QImage()

    def display(self, image):
        self.image = image
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.setPen(Qt.NoPen)
        p.setBrush('#f1efeb')
        p.drawRoundedRect(self.rect(), 9, 9)
        if self.image.isNull():
            p.setPen('#645f58')
            p.drawText(self.rect(), Qt.AlignCenter, 'Preview off')
        else:
            area = QRect()
            area.setSize(self.image.size().scaled(self.size(), Qt.KeepAspectRatio))
            area.moveCenter(self.rect().center())
            p.drawImage(area, self.image)
        p.end()


class CameraDialog(QDialog):
    previewing = Signal(bool)
    camera_error = Signal(str)

    def __init__(self, parent, can_transfer: bool, live_runner=None):
        super().__init__(parent)
        self.setWindowTitle('Host camera')
        self.resize(650, 540)
        self.transfer_path: Path | None = None
        self.photo = None
        self.can_transfer = can_transfer
        self.live_runner = live_runner
        self.settings = getattr(parent, 'layout_settings', None)
        self.automatic = False
        self.sharing = False
        self.last_receipt = None
        self.next_frame = 0.0
        self.ready = bool(live_runner and live_runner.camera_available)
        self.session = self.camera = self.sink = None
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._frame)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 17, 20, 17)
        layout.setSpacing(11)
        layout.addWidget(label('Host camera', 'title'))
        phone = getattr(parent, 'phone', None)
        row = QHBoxLayout()
        self.source = QComboBox()
        self.source.setMinimumWidth(160)
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.source.setAccessibleName('Camera source')
        self.source.currentIndexChanged.connect(self._source_selected)
        self.source.activated.connect(self._remember_source)
        self.refresh = button('Refresh', self._sources)
        self.start = button('Start preview', self._toggle, '' if live_runner else 'primary')
        row.addWidget(self.source, 1)
        row.addWidget(self.refresh)
        row.addWidget(self.start)
        layout.addLayout(row)
        self.preview = Preview()
        layout.addWidget(self.preview, 1)
        status_row = QHBoxLayout()
        self.status = label('')
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        status_row.addWidget(self.status, 1)
        self.capture = button('Save to host' if live_runner else 'Capture photo', self._capture, '' if live_runner else 'primary')
        self.capture.setToolTip('Save a JPEG and stop the preview')
        self.shutter = None
        if live_runner and getattr(phone, 'board_code', '') in ('RM-159', 'RM-320'):
            self.shutter = button('Phone shutter', self._shutter)
            self.shutter.setAutoDefault(False)
            self.shutter.setFocusPolicy(Qt.StrongFocus)
            self.shutter.setToolTip('Press the camera key on the phone while sharing.')
            status_row.addWidget(self.shutter)
        status_row.addWidget(self.capture)
        layout.addLayout(status_row)
        if live_runner:
            live_row = QHBoxLayout()
            self.live_note = label('')
            self.live_note.setWordWrap(True)
            self.live_note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            live_row.addWidget(self.live_note, 1)
            self.share = button('Connect to phone', self._toggle_share, 'primary')
            self.share.setAutoDefault(False)
            self.share.setFocusPolicy(Qt.StrongFocus)
            self.share.setCheckable(True)
            live_row.addWidget(self.share)
            layout.addLayout(live_row)
            live_runner.camera_ready.connect(self._camera_ready)
            if hasattr(live_runner, 'camera_receipt'):
                live_runner.camera_receipt.connect(self._received)
        bottom = QHBoxLayout()
        self.choose = button('Choose JPEG', self._choose)
        self.folder = button('Open folder', self._open_folder)
        self.send = button('Send to phone', self._send, 'primary')
        if not can_transfer:
            self.send.setToolTip('Start a supported phone once, then stop it to transfer photos.')
        close = button('Close', self.reject)
        for action in (self.refresh, self.start, self.capture, self.choose, self.folder, self.send, close):
            action.setAutoDefault(False)
            action.setFocusPolicy(Qt.StrongFocus)
        bottom.addWidget(self.choose)
        bottom.addWidget(self.folder)
        bottom.addStretch()
        bottom.addWidget(close)
        bottom.addWidget(self.send)
        layout.addLayout(bottom)
        self._sources()

    def _sources(self):
        self.source.clear()
        if QMediaDevices is not None:
            for device in QMediaDevices.videoInputs():
                self.source.addItem(device.description(), bytes(device.id()))
        found = bool(self.source.count())
        self.source.setPlaceholderText('Choose a camera' if found else 'No cameras detected')
        index = -1
        if self.live_runner and found:
            saved = self.settings.value('cameraSource', '') if self.settings is not None else ''
            index = next((i for i in range(self.source.count()) if self.source.itemData(i).hex() == saved), -1)
            if index < 0 and not saved:
                default = bytes(QMediaDevices.defaultVideoInput().id()) if self.source.count() > 1 else None
                index = next((i for i in range(self.source.count()) if self.source.itemData(i) == default), 0)
        self.source.setCurrentIndex(index)
        if self.photo is None:
            self.status.setText('Camera selected. Video is off.' if self.source.currentIndex() >= 0 else
                                'Select a camera or choose an existing JPEG.' if found else
                                'Connect a camera and click Refresh, or choose a JPEG.' if QMediaDevices else
                                'Qt Multimedia is unavailable. You can still choose a JPEG.')
        self._controls()

    def _remember_source(self, index):
        if self.settings is not None and index >= 0:
            self.settings.setValue('cameraSource', self.source.itemData(index).hex())
            self.settings.sync()

    def start_automatic(self):
        if self.session is not None or not self.ready:
            return
        if self.source.currentIndex() < 0:
            self.camera_error.emit('No camera selected. Open Host camera and choose an available webcam.')
            return
        self.automatic = True
        self._toggle_share()
        if not self.sharing:
            self.automatic = False
            self.camera_error.emit(self.status.text())

    def end_automatic(self):
        if self.automatic:
            self._stop('The phone stopped requesting video.')

    def _source_selected(self, index):
        if index >= 0 and self.session is None and self.photo is None:
            self.status.setText('Camera selected. Video is off.')
        self._controls()

    def _controls(self):
        live = self.session is not None
        self.source.setEnabled(not live and self.source.count() > 0)
        self.refresh.setEnabled(not live and QMediaDevices is not None)
        self.start.setEnabled(live or self.source.currentIndex() >= 0)
        self.start.setText('Stop preview' if live else 'Preview only' if self.live_runner else 'Start preview')
        self.capture.setEnabled(live and not self.preview.image.isNull())
        self.choose.setEnabled(not live)
        self.folder.setEnabled(not live and self.photo is not None)
        self.send.setEnabled(not live and self.can_transfer and self.photo is not None)
        self._share_controls()

    def _share_controls(self):
        if not self.live_runner:
            return
        self.share.setEnabled(self.sharing or (self.ready and self.source.currentIndex() >= 0))
        self.share.setChecked(self.sharing)
        self.share.setText('Stop sharing' if self.sharing else 'Connect to phone')
        active = self.sharing and self.last_receipt is not None and time.monotonic()-self.last_receipt < 2
        if self.shutter is not None:
            self.shutter.setEnabled(active)
        if not self.ready:
            self.live_note.setText('Live camera unavailable.')
        elif self.sharing:
            self.live_note.setText('Phone receiving video' if active else 'Sharing enabled. Waiting for Camera...')
        elif self.capture.isEnabled():
            self.live_note.setText('Host preview only')
        else:
            self.live_note.clear()

    def _shutter(self):
        studio = self.parentWidget()
        phone = self.live_runner
        if self.sharing and studio.worker is phone and 'f16' not in studio.face.down:
            studio.key('f16', True)
            QTimer.singleShot(200, studio, lambda: studio.worker is phone and studio.key('f16', False))

    def _received(self):
        if self.sharing:
            self.last_receipt = time.monotonic()
            self._share_controls()

    def _camera_ready(self, available):
        self.ready = available
        if not available:
            self.end_automatic()
            self._stop_share()
        self._share_controls()

    def _toggle_share(self):
        if self.sharing:
            if self.automatic:
                self.end_automatic()
            else:
                self._stop_share()
        elif self.ready and self.source.currentIndex() >= 0:
            if self.session is None:
                self._toggle()
            if self.session is None:
                self._share_controls()
                return
            self.sharing = True
            self.next_frame = 0
            if self.capture.isEnabled():
                self._share_frame(self.preview.image)
        self._share_controls()

    def _share_frame(self, image):
        now = time.monotonic()
        if self.sharing and now >= self.next_frame:
            self.next_frame = now + 0.1
            if self.last_receipt is not None and now - self.last_receipt >= 2:
                self.last_receipt = None
                self._share_controls()
            if not self.live_runner.camera_frame(image):
                self._camera_ready(False)

    def _stop_share(self):
        if self.sharing:
            self.sharing = False
            self.last_receipt = None
            self.live_runner.camera_frame(None)

    def _toggle(self):
        if self.session is not None:
            self._stop('Preview stopped.')
            return
        if self.source.currentIndex() < 0:
            return
        selected = self.source.currentData()
        device = next((d for d in QMediaDevices.videoInputs() if bytes(d.id()) == selected), None)
        if device is None:
            self._sources()
            self.status.setText('The selected camera was disconnected. Choose another source.')
            return
        self.photo = None
        self.preview.display(QImage())
        self.status.setToolTip('')
        self.status.setText('Starting preview...')
        try:
            self.session = QMediaCaptureSession(self)
            self.camera = QCamera(device, self.session)
            self.sink = QVideoSink(self.session)
            self.session.setCamera(self.camera)
            self.session.setVideoSink(self.sink)
            self.camera.errorOccurred.connect(self._error, Qt.QueuedConnection)
            self.deadline = time.monotonic() + 10
            self.camera.start()
            self.timer.start()
            self.previewing.emit(True)
            self._controls()
        except (RuntimeError, OSError) as exc:
            self._stop(f'Could not start this camera. {exc}')

    def _error(self, error, description):
        if self.camera is not None and self.sender() == self.camera:
            self._failed(description or 'Camera unavailable. Check camera permissions on the host.')

    def _failed(self, message):
        if self.automatic:
            self.camera_error.emit(message)
        self._stop(message)

    def _frame(self):
        if self.sink is None:
            return
        frame = self.sink.videoFrame()
        image = frame.toImage() if frame.isValid() else QImage()
        if image.isNull() or not self.camera.isActive():
            self.capture.setEnabled(False)
            self._share_controls()
            if time.monotonic() > self.deadline:
                self._failed('No live video received. Check the camera and its permissions on the host.')
            return
        if self.preview.image.isNull():
            self.status.setText(f'Live preview   /   {image.width()} x {image.height()}')
        if not self.capture.isEnabled():
            self.capture.setEnabled(True)
            self._share_controls()
        self.deadline = time.monotonic() + 4
        self.preview.display(image)
        if self.sharing:
            self._share_frame(image)

    def _stop(self, message):
        self.automatic = False
        self.timer.stop()
        self._stop_share()
        session, camera = self.session, self.camera
        self.session = self.camera = self.sink = None
        if camera is not None:
            camera.stop()
        if session is not None:
            session.setVideoSink(None)
            session.setCamera(None)
            session.deleteLater()
            self.preview.display(QImage())
            self.previewing.emit(False)
        self.status.setText(message)
        self._controls()

    def _capture(self):
        if self.camera is None or self.preview.image.isNull():
            return
        image = self.preview.image.copy()
        self._stop('Preview stopped.')
        try:
            self._select(save_photo(image), image, 'Saved')
        except (OSError, ValueError) as exc:
            self.status.setText(f'Could not save photo. {exc}')

    def _choose(self):
        folder = DATA / 'photos'
        name, _ = QFileDialog.getOpenFileName(self, 'Choose a JPEG',
                                              str(folder) if folder.is_dir() else '',
                                              'JPEG images (*.jpg *.jpeg)')
        if name:
            path = Path(name)
            try:
                self._select(path, read_photo(path), 'Selected')
            except (OSError, ValueError) as exc:
                self.photo = None
                self.preview.display(QImage())
                self.status.setToolTip('')
                self.status.setText(str(exc))
                self._controls()

    def _select(self, path, image, action):
        self.photo = path
        self.preview.display(image)
        self.status.setText(f'{action}   /   {path.name}')
        self.status.setToolTip(str(path))
        self._controls()

    def _open_folder(self):
        if self.photo:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.photo.parent)))

    def _send(self):
        if not self.can_transfer or not self.photo or self.session is not None:
            return
        if not self.photo.is_file():
            self.status.setText('The photo is no longer available. Choose a JPEG again.')
            self.send.setEnabled(False)
            return
        self.transfer_path = self.photo
        self.accept()

    def done(self, result):
        self._stop('')
        self.preview.display(QImage())
        if result != QDialog.Accepted:
            self.transfer_path = None
        super().done(result)

    def hideEvent(self, event):
        if self.session is not None:
            self._stop('Preview stopped.')
        super().hideEvent(event)
