"""Opt-in Windows preview, live camera sharing and JPEG transfer."""
from datetime import datetime
import os
from pathlib import Path
import time
from uuid import uuid4

from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt, QTimer, QUrl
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
    def __init__(self, parent, can_transfer: bool, live_runner=None):
        super().__init__(parent)
        self.setWindowTitle('Windows camera')
        self.resize(650, 540)
        self.transfer_path: Path | None = None
        self.photo = None
        self.can_transfer = can_transfer
        self.live_runner = live_runner
        self.sharing = False
        self.next_frame = 0.0
        self.ready = bool(live_runner and live_runner.camera_available)
        self.session = self.camera = self.sink = None
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._frame)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 17, 20, 17)
        layout.setSpacing(11)
        layout.addWidget(label('Windows camera', 'title'))
        phone = getattr(parent, 'phone', None)
        if live_runner:
            description = ('Start a preview, click Use camera in Symbian and open Camera on the phone. '
                           'Keep this window open while sharing.')
        elif phone and getattr(parent, 'worker', None):
            description = (f'{phone.display_name} supports PC preview only. Its native Camera app '
                           'cannot receive live video. You can still save a JPEG on this PC.')
        else:
            description = ('Preview a built-in or USB camera. Capture photo saves a JPEG on this PC '
                           'and stops the preview. Start a compatible phone for live video in Symbian.')
        info = label(description)
        info.setWordWrap(True)
        layout.addWidget(info)
        row = QHBoxLayout()
        self.source = QComboBox()
        self.source.setMinimumWidth(160)
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.source.setAccessibleName('Camera source')
        self.source.currentIndexChanged.connect(self._source_selected)
        self.refresh = button('Refresh', self._sources)
        self.start = button('Start preview', self._toggle, 'primary')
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
        self.capture = button('Capture photo', self._capture, 'primary')
        status_row.addWidget(self.capture)
        layout.addLayout(status_row)
        if live_runner:
            live_row = QHBoxLayout()
            self.live_note = label('')
            self.live_note.setWordWrap(True)
            self.live_note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            live_row.addWidget(self.live_note, 1)
            self.share = button('Use camera in Symbian', self._toggle_share)
            self.share.setAutoDefault(False)
            self.share.setFocusPolicy(Qt.StrongFocus)
            self.share.setCheckable(True)
            live_row.addWidget(self.share)
            layout.addLayout(live_row)
            live_runner.camera_ready.connect(self._camera_ready)
        if not can_transfer and not live_runner:
            explanation = label('Transfer requires a supported phone that has booted once and is now stopped.')
            explanation.setWordWrap(True)
            layout.addWidget(explanation)
        bottom = QHBoxLayout()
        self.choose = button('Choose JPEG', self._choose)
        self.folder = button('Open folder', self._open_folder)
        self.send = button('Send to phone', self._send, 'primary')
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
        self.source.setCurrentIndex(-1)
        if self.photo is None:
            self.status.setText('Select a camera or choose an existing JPEG.' if found else
                                'Connect a camera and click Refresh, or choose a JPEG.' if QMediaDevices else
                                'Qt Multimedia is unavailable. You can still choose a JPEG.')
        self._controls()

    def _source_selected(self, index):
        if index >= 0 and self.session is None and self.photo is None:
            self.status.setText('Click Start preview to turn on this camera.')
        self._controls()

    def _controls(self):
        live = self.session is not None
        self.source.setEnabled(not live and self.source.count() > 0)
        self.refresh.setEnabled(not live and QMediaDevices is not None)
        self.start.setEnabled(live or self.source.currentIndex() >= 0)
        self.start.setText('Stop preview' if live else 'Start preview')
        self.capture.setEnabled(live and not self.preview.image.isNull())
        self.choose.setEnabled(not live)
        self.folder.setEnabled(not live and self.photo is not None)
        self.send.setEnabled(not live and self.can_transfer and self.photo is not None)
        self._share_controls()

    def _share_controls(self):
        if not self.live_runner:
            return
        self.share.setEnabled(self.sharing or (self.ready and self.capture.isEnabled()))
        self.share.setChecked(self.sharing)
        self.share.setText('Stop sharing' if self.sharing else 'Use camera in Symbian')
        if not self.ready:
            self.live_note.setText('Live camera unavailable. You can still preview and save JPEGs on this PC.')
        elif self.sharing:
            self.live_note.setText('Sharing live video with Symbian. Open Camera on the phone.')
        elif self.capture.isEnabled():
            self.live_note.setText('Local preview only. The phone is ready to receive live video.')
        else:
            self.live_note.setText('Start a preview to use this camera in Symbian.')

    def _camera_ready(self, available):
        self.ready = available
        if not available:
            self._stop_share()
        self._share_controls()

    def _toggle_share(self):
        if self.sharing:
            self._stop_share()
        elif self.ready and self.capture.isEnabled():
            self.sharing = True
            self._share_frame(self.preview.image)
        self._share_controls()

    def _share_frame(self, image):
        now = time.monotonic()
        if self.sharing and now >= self.next_frame:
            self.next_frame = now + 0.1
            if not self.live_runner.camera_frame(image):
                self._camera_ready(False)

    def _stop_share(self):
        if self.sharing:
            self.sharing = False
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
            self._controls()
        except (RuntimeError, OSError) as exc:
            self._stop(f'Could not start this camera. {exc}')

    def _error(self, error, description):
        if self.camera is not None and self.sender() == self.camera:
            self._stop(description or 'Camera unavailable. Check Windows camera permissions.')

    def _frame(self):
        if self.sink is None:
            return
        frame = self.sink.videoFrame()
        image = frame.toImage() if frame.isValid() else QImage()
        if image.isNull() or not self.camera.isActive():
            self.capture.setEnabled(False)
            self._share_controls()
            if time.monotonic() > self.deadline:
                self._stop('No live video received. Check the camera and Windows permissions.')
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
