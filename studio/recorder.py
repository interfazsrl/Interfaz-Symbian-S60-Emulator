"""Record the virtual phone only. Never capture the desktop or microphone."""

import json
import queue
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
)

import studio_gravity

from . import resources
from .design import button, label, panel
from .recording_media import FPS, Media, screenSize


@dataclass(frozen=True)
class Tracks:
    screen: bool
    keys: bool
    audio: bool
    touch: bool
    gravity: bool


def _sessionFolder(parent, code):
    name = re.sub("[^a-zA-Z0-9_-]", "_", code) + datetime.now().strftime(" %Y-%m-%d %H%M%S")
    for count in range(1, 1000):
        if count == 1:
            folderName = name
        else:
            folderName = f"{name}-{count}"
        folder = parent / folderName
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            continue
    raise FileExistsError("Choose a different recording folder.")


class Capture:
    """Bounded recording queue, independent of display, transport and audio playback."""

    def __init__(self, base, face, worker, tracks):
        self.face = face
        self.tracks = tracks
        self.point = self.vector = None
        self.pose = worker.pose
        self.sensor = worker.controls.copy()
        self.pending = queue.Queue(maxsize=512)
        self.pictures = threading.BoundedSemaphore(6)
        self.last = -1
        self.error = self.end = None
        self.folder = _sessionFolder(base, worker.model.code)
        if tracks.screen:
            size = screenSize(face.frame, face.quarters(lcd=True))
        else:
            size = None
        self.media = Media(self.folder, size, tracks.audio)
        self.events = None
        self.started = time.monotonic()
        if tracks.keys or tracks.touch or tracks.gravity:
            try:
                self.events = (self.folder / "Events.jsonl").open("x", encoding="utf-8")
            except OSError:
                self.media.close(0)
                raise
            self._event(
                0,
                "session",
                format=1,
                model=worker.model.code,
                firmware=worker.version,
                screen=size,
                audio=tracks.audio,
            )
        if tracks.gravity:
            self._gravity(0)
        self.sample(0)
        self.thread = threading.Thread(target=self._write, name="session-recorder")
        self.thread.start()

    def elapsed(self):
        return time.monotonic() - self.started

    def _submit(self, item):
        if self.end is not None or self.error:
            return
        try:
            self.pending.put_nowait(item)
        except queue.Full:
            self.error = "Recording stopped. The destination is too slow."

    def _write(self):
        try:
            while True:
                try:
                    kind, *args = self.pending.get(timeout=0.04)
                except queue.Empty:
                    if self.end is not None and self.pending.empty():
                        return
                    continue
                if kind == "event":
                    self.events.write(json.dumps(args[0], separators=(",", ":")) + "\n")
                elif kind == "audio":
                    self.media.audio(*args)
                else:
                    self.media.tick(*args)
                    self.pictures.release()
        except Exception as errorDetails:
            self.error = str(errorDetails) or "Could not save the recording."

    def stop(self):
        if self.end is not None:
            return
        timestamp = self.elapsed()
        if self.events is not None:
            self._event(timestamp, "stop")
        self.end = timestamp
        self.thread.join()
        try:
            self.media.close(timestamp)
        except Exception as errorDetails:
            self.error = str(errorDetails) or "Could not finish the recording."
        if self.events is not None:
            try:
                self.events.close()
            except OSError as errorDetails:
                self.error = str(errorDetails)

    def sample(self, timestamp=None):
        """Copy the current LCD by reference, not the skin or host widgets."""
        if not (self.tracks.screen or self.tracks.audio):
            return
        if timestamp is None:
            timestamp = self.elapsed()
        tick = int(timestamp * FPS)
        if self.last == tick or self.face.frame.isNull() or not self.pictures.acquire(False):
            return
        self.last = tick
        if self.tracks.screen:
            frame = QImage(self.face.frame)
        else:
            frame = None
        self._submit(
            ("tick", timestamp, frame, self.face.quarters(lcd=True), self.point, self.vector)
        )

    def audio(self, timestamp, pcm):
        # Direct connection from the SSH thread. Do not access any widgets here.
        if self.tracks.audio and timestamp >= self.started:
            self._submit(("audio", timestamp - self.started, pcm))

    def _event(self, timestamp, kind, **values):
        self._submit(("event", dict(t_us=round(timestamp * 1_000_000), type=kind, **values)))

    def _gravity(self, timestamp):
        vector = studio_gravity.acceleration(self.sensor, self.pose)
        if self.vector != vector:
            self.vector = vector
            self._event(timestamp, "gravity", milli_g=vector)

    def input(self, message):
        timestamp = self.elapsed()
        operation, *args = message
        if operation == "key" and self.tracks.keys:
            self._event(timestamp, "key", code=args[0], down=args[1])
        elif operation == "ptr" and (self.tracks.keys or self.tracks.touch):
            control, positionY, down = args
            self._event(timestamp, "touch", x=control, y=positionY, down=down)
            if self.tracks.touch:
                if down:
                    self.point = (control, positionY)
                else:
                    self.point = None
                self.sample(timestamp)
        elif self.tracks.gravity and operation in (
            "gravity-view",
            "resources-config",
            "gravity-preview",
        ):
            if operation == "gravity-view":
                self.pose = args[0]
            else:
                self.sensor = args[0]
            self._gravity(timestamp)


class _Folder(QLineEdit):
    def setFolder(self, path):
        self.setToolTip(str(path))
        self.setText(
            self.fontMetrics().elidedText(str(path), Qt.ElideMiddle, max(10, self.width() - 34))
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setFolder(self.toolTip())


class SessionRecorder(QDialog):
    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.worker = self.capture = self.lastFolder = None
        self.setWindowTitle("Session Recorder")
        self.setWindowFlag(Qt.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumWidth(440)
        self.resize(500, 324)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        title = QHBoxLayout()
        title.addWidget(label(studio.phone.displayName, "title"), 1)
        self.status = label("", "saved")
        title.addWidget(self.status)
        layout.addLayout(title)
        layout.addWidget(panel("rule"))
        tracks = QHBoxLayout()
        tracks.setSpacing(26)
        layout.addLayout(tracks)

        def group(name, choices):
            column = QVBoxLayout()
            column.setSpacing(10)
            column.addWidget(label(name, "kicker"))
            for field in choices:
                column.addWidget(field)
                field.toggled.connect(self.updateButtons)
            column.addStretch()
            tracks.addLayout(column, 1)

        self.screen = QCheckBox("Screen recording")
        self.inputs = QCheckBox("Input recording")
        self.sound = QCheckBox("Record audio")
        self.touch = QCheckBox("Touch")
        self.gravity = QCheckBox("Accelerometer")
        self.screen.setChecked(True)
        self.sound.setChecked(True)
        self.touch.setToolTip("Record touch events and show contact on the video.")
        self.gravity.setToolTip("Record gravity and show a small tilt indicator.")
        self.inputs.setToolTip("Save key and touch events with timestamps.")
        self.screen.setToolTip("Record the phone screen as an AVI file.")
        self.sound.setToolTip("Phone audio only. Saves a WAV file without screen recording.")
        group("CAPTURE", (self.screen, self.inputs, self.sound))
        group("SENSORS", (self.touch, self.gravity))
        layout.addStretch()

        self.destination = self.defaultFolder()
        self.path = _Folder()
        self.path.setFolder(self.destination)
        self.path.setReadOnly(True)
        self.path.setFocusPolicy(Qt.NoFocus)
        self.path.setAccessibleName("Recording folder")
        self.browse = button("Browse…", self.chooseFolder)
        location = QHBoxLayout()
        location.addWidget(self.path, 1)
        location.addWidget(self.browse)
        layout.addLayout(location)
        layout.addWidget(panel("rule"))
        bar = QHBoxLayout()
        self.openFolder = button("Open folder", self.reveal)
        bar.addWidget(self.openFolder)
        bar.addStretch()
        self.startButton = button("Start", self.start, "primary")
        self.stopButton = button("Stop", self.stop)
        for action in (self.startButton, self.stopButton):
            action.setMinimumWidth(86)
            bar.addWidget(action)
        layout.addLayout(bar)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.poll)
        self.timer.start(250)
        self.bind(studio.worker)
        self.updateButtons()

    def defaultFolder(self):
        project = getattr(self.studio, "projectDir", None)
        if project is not None:
            return Path(project) / "Recordings"
        movies = QStandardPaths.writableLocation(QStandardPaths.MoviesLocation)
        if movies:
            moviesDirectory = Path(movies)
        else:
            moviesDirectory = Path.home()
        return moviesDirectory / "Interfaz"

    def bind(self, worker):
        if worker and (worker.action != "run" or worker.stopping):
            worker = None
        if self.worker is worker:
            return
        if self.worker is not None:
            self.stop()
            self.worker.finished.disconnect(self.phoneEnded)
        self.worker = worker
        if worker is not None:
            worker.finished.connect(self.phoneEnded)
        self.updateButtons()

    def phoneEnded(self):
        if self.sender() is self.worker:
            self.bind(None)

    def ready(self):
        return bool(
            self.worker and not self.worker.stopping and not self.studio.face.frame.isNull()
        )

    def updateButtons(self):
        capturing = self.capture is not None
        phone = self.studio.phone
        for field in (self.screen, self.inputs, self.sound, self.browse):
            field.setEnabled(not capturing)
        self.gravity.setEnabled(not capturing and resources.hasAccelerometer(phone))
        self.touch.setEnabled(not capturing and phone.touch)
        self.openFolder.setEnabled(bool(self.lastFolder or self.destination.is_dir()))
        self.startButton.setEnabled(
            not capturing
            and self.ready()
            and any(
                control.isEnabled() and control.isChecked()
                for control in (self.screen, self.inputs, self.sound, self.touch, self.gravity)
            )
        )
        self.stopButton.setEnabled(capturing)
        if not capturing:
            if not self.ready():
                self.status.setText("Start the phone first")
            elif self.lastFolder:
                self.status.setText("Saved")
            else:
                self.status.setText("")

    def chooseFolder(self):
        selected = QFileDialog.getExistingDirectory(self, "Recording folder", str(self.destination))
        if selected:
            self.destination = Path(selected)
            self.lastFolder = None
            self.path.setFolder(self.destination)
            self.updateButtons()

    def reveal(self):
        if self.capture:
            folder = self.capture.folder
        else:
            folder = self.lastFolder or self.destination
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def start(self):
        if self.capture or not self.startButton.isEnabled() or not self.ready():
            return
        tracks = Tracks(
            self.screen.isChecked(),
            self.inputs.isChecked(),
            self.sound.isChecked(),
            self.touch.isEnabled() and self.touch.isChecked(),
            self.gravity.isEnabled() and self.gravity.isChecked(),
        )
        try:
            self.capture = Capture(self.destination, self.studio.face, self.worker, tracks)
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return
        self.worker.recordInput.connect(self.capture.input)
        if tracks.audio:
            self.worker.audio.samples.connect(self.capture.audio, Qt.DirectConnection)
        self.timer.start(16)
        self.status.setText("Recording")
        self.updateButtons()
        self.openFolder.setEnabled(True)
        self.studio.activateWindow()
        self.studio.face.setFocus()

    def stop(self):
        if self.capture is None:
            return
        capture = self.capture
        self.worker.recordInput.disconnect(capture.input)
        if capture.tracks.audio:
            self.worker.audio.samples.disconnect(capture.audio)
        capture.stop()
        self.capture = None
        self.lastFolder = capture.folder
        self.timer.start(250)
        self.updateButtons()
        if capture.error:
            self.status.setText("Recording failed")
            QMessageBox.warning(self, self.windowTitle(), capture.error)

    def poll(self):
        if not self.capture:
            if self.status.text() == "Start the phone first" and self.ready():
                self.updateButtons()
        elif self.capture.error or not self.ready():
            self.stop()
        else:
            self.capture.sample()

    def done(self, result):
        self.bind(None)
        self.timer.stop()
        if getattr(self.studio, "recorderWindow", None) is self:
            self.studio.recorderWindow = None
        super().done(result)


def openRecorder(studio):
    dialog = getattr(studio, "recorderWindow", None)
    if dialog is None:
        dialog = studio.recorderWindow = SessionRecorder(studio)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.showNormal()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
