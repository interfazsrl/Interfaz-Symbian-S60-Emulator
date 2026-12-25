"""Opt-in Windows preview, live camera sharing and JPEG transfer."""

import os
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QBuffer, QIODevice, QRect, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QImageReader, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .design import button, label
from .devices import DATA

if os.name == "nt":
    # Use the same native capture backend in source and portable installations.
    os.environ.setdefault("QT_MEDIA_BACKEND", "windows")

try:
    from PySide6.QtMultimedia import QCamera, QMediaCaptureSession, QMediaDevices, QVideoSink
except (ImportError, OSError):
    # Existing JPEGs remain usable on installations without Qt Multimedia.
    QCamera = QMediaCaptureSession = QMediaDevices = QVideoSink = None


def savePhoto(image):
    folder = DATA / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    if not image.save(data, "JPEG", 95):
        raise ValueError("Could not encode the captured frame as a JPEG.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"Interfaz_{stamp}_{uuid4().hex[:8]}.jpg"
    # Exclusive creation protects existing photos even on a name collision.
    with path.open("xb") as stream:
        stream.write(bytes(data.data()))
    return path


def readPhoto(path):
    if path.suffix.lower() not in (".jpg", ".jpeg") or not path.is_file():
        raise ValueError("Choose an existing JPEG file.")
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    if not reader.canRead() or bytes(reader.format()).lower() not in (b"jpeg", b"jpg"):
        raise ValueError("This file is not a JPEG.")
    image = reader.read()
    if image.isNull():
        raise ValueError("Could not decode this JPEG.")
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
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.setPen(Qt.NoPen)
        painter.setBrush("#f1efeb")
        painter.drawRoundedRect(self.rect(), 9, 9)
        if self.image.isNull():
            painter.setPen("#645f58")
            painter.drawText(self.rect(), Qt.AlignCenter, "Preview off")
        else:
            area = QRect()
            area.setSize(self.image.size().scaled(self.size(), Qt.KeepAspectRatio))
            area.moveCenter(self.rect().center())
            painter.drawImage(area, self.image)
        painter.end()


class CameraDialog(QDialog):
    previewing = Signal(bool)
    cameraError = Signal(str)

    def __init__(self, parent, canTransfer: bool, liveRunner=None):
        super().__init__(parent)
        self.setWindowTitle("Host camera")
        self.resize(650, 540)
        self.transferPath: Path | None = None
        self.photo = None
        self.canTransfer = canTransfer
        self.liveRunner = liveRunner
        self.settings = getattr(parent, "layoutSettings", None)
        self.automatic = False
        self.sharing = False
        self.lastReceipt = None
        self.nextFrame = 0.0
        self.ready = bool(liveRunner and liveRunner.cameraAvailable)
        self.session = self.camera = self.sink = None
        self.timer = QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self._frame)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 17, 20, 17)
        layout.setSpacing(11)
        layout.addWidget(label("Host camera", "title"))
        phone = getattr(parent, "phone", None)
        row = QHBoxLayout()
        self.source = QComboBox()
        self.source.setMinimumWidth(160)
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.source.setAccessibleName("Camera source")
        self.source.currentIndexChanged.connect(self._sourceSelected)
        self.source.activated.connect(self._rememberSource)
        self.refresh = button("Refresh", self._sources)
        if liveRunner:
            previewStyle = ""
        else:
            previewStyle = "primary"
        self.start = button("Start preview", self._toggle, previewStyle)
        row.addWidget(self.source, 1)
        row.addWidget(self.refresh)
        row.addWidget(self.start)
        layout.addLayout(row)
        self.preview = Preview()
        layout.addWidget(self.preview, 1)
        statusRow = QHBoxLayout()
        self.status = label("")
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        statusRow.addWidget(self.status, 1)
        if liveRunner:
            captureLabel = "Save to host"
            captureStyle = ""
        else:
            captureLabel = "Capture photo"
            captureStyle = "primary"
        self.capture = button(
            captureLabel,
            self._capture,
            captureStyle,
        )
        self.capture.setToolTip("Save a JPEG and stop the preview")
        self.shutter = None
        if liveRunner and getattr(phone, "boardCode", "") in ("RM-159", "RM-320"):
            self.shutter = button("Phone shutter", self._shutter)
            self.shutter.setAutoDefault(False)
            self.shutter.setFocusPolicy(Qt.StrongFocus)
            self.shutter.setToolTip("Press the camera key on the phone while sharing.")
            statusRow.addWidget(self.shutter)
        statusRow.addWidget(self.capture)
        layout.addLayout(statusRow)
        if liveRunner:
            liveRow = QHBoxLayout()
            self.liveNote = label("")
            self.liveNote.setWordWrap(True)
            self.liveNote.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            liveRow.addWidget(self.liveNote, 1)
            self.share = button("Connect to phone", self._toggleShare, "primary")
            self.share.setAutoDefault(False)
            self.share.setFocusPolicy(Qt.StrongFocus)
            self.share.setCheckable(True)
            liveRow.addWidget(self.share)
            layout.addLayout(liveRow)
            liveRunner.cameraReady.connect(self._cameraReady)
            if hasattr(liveRunner, "cameraReceipt"):
                liveRunner.cameraReceipt.connect(self._received)
        bottom = QHBoxLayout()
        self.choose = button("Choose JPEG", self._choose)
        self.folder = button("Open folder", self._openFolder)
        self.send = button("Send to phone", self._send, "primary")
        if not canTransfer:
            self.send.setToolTip("Start a supported phone once, then stop it to transfer photos.")
        close = button("Close", self.reject)
        for action in (
            self.refresh,
            self.start,
            self.capture,
            self.choose,
            self.folder,
            self.send,
            close,
        ):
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
        if found:
            self.source.setPlaceholderText("Choose a camera")
        else:
            self.source.setPlaceholderText("No cameras detected")
        index = -1
        if self.liveRunner and found:
            if self.settings is not None:
                saved = self.settings.value("cameraSource", "")
            else:
                saved = ""
            index = next(
                (
                    deviceIndex
                    for deviceIndex in range(self.source.count())
                    if self.source.itemData(deviceIndex).hex() == saved
                ),
                -1,
            )
            if index < 0 and not saved:
                if self.source.count() > 1:
                    default = bytes(QMediaDevices.defaultVideoInput().id())
                else:
                    default = None
                index = next(
                    (
                        deviceIndex
                        for deviceIndex in range(self.source.count())
                        if self.source.itemData(deviceIndex) == default
                    ),
                    0,
                )
        self.source.setCurrentIndex(index)
        if self.photo is None:
            if self.source.currentIndex() >= 0:
                cameraStatus = "Camera selected. Video is off."
            elif found:
                cameraStatus = "Select a camera or choose an existing JPEG."
            elif QMediaDevices:
                cameraStatus = "Connect a camera and click Refresh, or choose a JPEG."
            else:
                cameraStatus = "Qt Multimedia is unavailable. You can still choose a JPEG."
            self.status.setText(cameraStatus)
        self._controls()

    def _rememberSource(self, index):
        if self.settings is not None and index >= 0:
            self.settings.setValue("cameraSource", self.source.itemData(index).hex())
            self.settings.sync()

    def startAutomatic(self):
        if self.session is not None or not self.ready:
            return
        if self.source.currentIndex() < 0:
            self.cameraError.emit(
                "No camera selected. Open Host camera and choose an available webcam."
            )
            return
        self.automatic = True
        self._toggleShare()
        if not self.sharing:
            self.automatic = False
            self.cameraError.emit(self.status.text())

    def endAutomatic(self):
        if self.automatic:
            self._stop("The phone stopped requesting video.")

    def _sourceSelected(self, index):
        if index >= 0 and self.session is None and self.photo is None:
            self.status.setText("Camera selected. Video is off.")
        self._controls()

    def _controls(self):
        live = self.session is not None
        self.source.setEnabled(not live and self.source.count() > 0)
        self.refresh.setEnabled(not live and QMediaDevices is not None)
        self.start.setEnabled(live or self.source.currentIndex() >= 0)
        if live:
            previewLabel = "Stop preview"
        elif self.liveRunner:
            previewLabel = "Preview only"
        else:
            previewLabel = "Start preview"
        self.start.setText(previewLabel)
        self.capture.setEnabled(live and not self.preview.image.isNull())
        self.choose.setEnabled(not live)
        self.folder.setEnabled(not live and self.photo is not None)
        self.send.setEnabled(not live and self.canTransfer and self.photo is not None)
        self._shareControls()

    def _shareControls(self):
        if not self.liveRunner:
            return
        self.share.setEnabled(self.sharing or (self.ready and self.source.currentIndex() >= 0))
        self.share.setChecked(self.sharing)
        if self.sharing:
            self.share.setText("Stop sharing")
        else:
            self.share.setText("Connect to phone")
        active = (
            self.sharing
            and self.lastReceipt is not None
            and time.monotonic() - self.lastReceipt < 2
        )
        if self.shutter is not None:
            self.shutter.setEnabled(active)
        if not self.ready:
            self.liveNote.setText("Live camera unavailable.")
        elif self.sharing:
            if active:
                self.liveNote.setText("Phone receiving video")
            else:
                self.liveNote.setText("Sharing enabled. Waiting for Camera...")
        elif self.capture.isEnabled():
            self.liveNote.setText("Host preview only")
        else:
            self.liveNote.clear()

    def _shutter(self):
        studio = self.parentWidget()
        phone = self.liveRunner
        if self.sharing and studio.worker is phone and "f16" not in studio.face.down:
            studio.key("f16", True)

            def releaseShutterKey():
                return studio.worker is phone and studio.key("f16", False)

            QTimer.singleShot(200, studio, releaseShutterKey)

    def _received(self):
        if self.sharing:
            self.lastReceipt = time.monotonic()
            self._shareControls()

    def _cameraReady(self, available):
        self.ready = available
        if not available:
            self.endAutomatic()
            self._stopShare()
        self._shareControls()

    def _toggleShare(self):
        if self.sharing:
            if self.automatic:
                self.endAutomatic()
            else:
                self._stopShare()
        elif self.ready and self.source.currentIndex() >= 0:
            if self.session is None:
                self._toggle()
            if self.session is None:
                self._shareControls()
                return
            self.sharing = True
            self.nextFrame = 0
            if self.capture.isEnabled():
                self._shareFrame(self.preview.image)
        self._shareControls()

    def _shareFrame(self, image):
        now = time.monotonic()
        if self.sharing and now >= self.nextFrame:
            self.nextFrame = now + 0.1
            if self.lastReceipt is not None and now - self.lastReceipt >= 2:
                self.lastReceipt = None
                self._shareControls()
            if not self.liveRunner.cameraFrame(image):
                self._cameraReady(False)

    def _stopShare(self):
        if self.sharing:
            self.sharing = False
            self.lastReceipt = None
            self.liveRunner.cameraFrame(None)

    def _toggle(self):
        if self.session is not None:
            self._stop("Preview stopped.")
            return
        if self.source.currentIndex() < 0:
            return
        selected = self.source.currentData()
        device = next(
            (
                cameraDevice
                for cameraDevice in QMediaDevices.videoInputs()
                if bytes(cameraDevice.id()) == selected
            ),
            None,
        )
        if device is None:
            self._sources()
            self.status.setText("The selected camera was disconnected. Choose another source.")
            return
        self.photo = None
        self.preview.display(QImage())
        self.status.setToolTip("")
        self.status.setText("Starting preview...")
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
        except (RuntimeError, OSError) as errorDetails:
            self._stop(f"Could not start this camera. {errorDetails}")

    def _error(self, error, description):
        if self.camera is not None and self.sender() == self.camera:
            self._failed(description or "Camera unavailable. Check camera permissions on the host.")

    def _failed(self, message):
        if self.automatic:
            self.cameraError.emit(message)
        self._stop(message)

    def _frame(self):
        if self.sink is None:
            return
        frame = self.sink.videoFrame()
        if frame.isValid():
            image = frame.toImage()
        else:
            image = QImage()
        if image.isNull() or not self.camera.isActive():
            self.capture.setEnabled(False)
            self._shareControls()
            if time.monotonic() > self.deadline:
                self._failed(
                    "No live video received. Check the camera and its permissions on the host."
                )
            return
        if self.preview.image.isNull():
            self.status.setText(f"Live preview   /   {image.width()} x {image.height()}")
        if not self.capture.isEnabled():
            self.capture.setEnabled(True)
            self._shareControls()
        self.deadline = time.monotonic() + 4
        self.preview.display(image)
        if self.sharing:
            self._shareFrame(image)

    def _stop(self, message):
        self.automatic = False
        self.timer.stop()
        self._stopShare()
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
        self._stop("Preview stopped.")
        try:
            self._select(savePhoto(image), image, "Saved")
        except (OSError, ValueError) as errorDetails:
            self.status.setText(f"Could not save photo. {errorDetails}")

    def _choose(self):
        folder = DATA / "photos"
        if folder.is_dir():
            initialDirectory = str(folder)
        else:
            initialDirectory = ""
        name, _ = QFileDialog.getOpenFileName(
            self,
            "Choose a JPEG",
            initialDirectory,
            "JPEG images (*.jpg *.jpeg)",
        )
        if name:
            path = Path(name)
            try:
                self._select(path, readPhoto(path), "Selected")
            except (OSError, ValueError) as errorDetails:
                self.photo = None
                self.preview.display(QImage())
                self.status.setToolTip("")
                self.status.setText(str(errorDetails))
                self._controls()

    def _select(self, path, image, action):
        self.photo = path
        self.preview.display(image)
        self.status.setText(f"{action}   /   {path.name}")
        self.status.setToolTip(str(path))
        self._controls()

    def _openFolder(self):
        if self.photo:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.photo.parent)))

    def _send(self):
        if not self.canTransfer or not self.photo or self.session is not None:
            return
        if not self.photo.is_file():
            self.status.setText("The photo is no longer available. Choose a JPEG again.")
            self.send.setEnabled(False)
            return
        self.transferPath = self.photo
        self.accept()

    def done(self, result):
        self._stop("")
        self.preview.display(QImage())
        if result != QDialog.Accepted:
            self.transferPath = None
        super().done(result)

    def hideEvent(self, event):
        if self.session is not None:
            self._stop("Preview stopped.")
        super().hideEvent(event)
