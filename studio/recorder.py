"""Record the virtual phone only. Never capture the desktop or microphone."""
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import queue
import re
import threading
import time

from PySide6.QtCore import QStandardPaths, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit,
                               QMessageBox, QVBoxLayout)

import studio_gravity
from . import resources
from .design import button, label, panel
from .recording_media import FPS, Media, screen_size


@dataclass(frozen=True)
class Tracks:
    screen: bool
    keys: bool
    audio: bool
    touch: bool
    gravity: bool


def _session_folder(parent, code):
    name = re.sub('[^a-zA-Z0-9_-]', '_', code) + datetime.now().strftime(' %Y-%m-%d %H%M%S')
    for count in range(1, 1000):
        folder = parent / (name if count == 1 else f'{name}-{count}')
        try:
            folder.mkdir(parents=True)
            return folder
        except FileExistsError:
            continue
    raise FileExistsError('Choose a different recording folder.')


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
        self.folder = _session_folder(base, worker.model.code)
        size = screen_size(face.frame, face.quarters(lcd=True)) if tracks.screen else None
        self.media = Media(self.folder, size, tracks.audio)
        self.events = None
        self.started = time.monotonic()
        if tracks.keys or tracks.touch or tracks.gravity:
            try:
                self.events = (self.folder / 'Events.jsonl').open('x', encoding='utf-8')
            except OSError:
                self.media.close(0)
                raise
            self._event(0, 'session', format=1, model=worker.model.code, firmware=worker.version,
                        screen=size, audio=tracks.audio)
        if tracks.gravity:
            self._gravity(0)
        self.sample(0)
        self.thread = threading.Thread(target=self._write, name='session-recorder')
        self.thread.start()

    def elapsed(self):
        return time.monotonic() - self.started

    def _submit(self, item):
        if self.end is not None or self.error:
            return
        try:
            self.pending.put_nowait(item)
        except queue.Full:
            self.error = 'Recording stopped. The destination is too slow.'

    def _write(self):
        try:
            while True:
                try:
                    kind, *args = self.pending.get(timeout=.04)
                except queue.Empty:
                    if self.end is not None and self.pending.empty():
                        return
                    continue
                if kind == 'event':
                    self.events.write(json.dumps(args[0], separators=(',', ':')) + '\n')
                elif kind == 'audio':
                    self.media.audio(*args)
                else:
                    self.media.tick(*args)
                    self.pictures.release()
        except Exception as exc:
            self.error = str(exc) or 'Could not save the recording.'

    def stop(self):
        if self.end is not None:
            return
        at = self.elapsed()
        if self.events is not None:
            self._event(at, 'stop')
        self.end = at
        self.thread.join()
        try:
            self.media.close(at)
        except Exception as exc:
            self.error = str(exc) or 'Could not finish the recording.'
        if self.events is not None:
            try:
                self.events.close()
            except OSError as exc:
                self.error = str(exc)

    def sample(self, at=None):
        """Copy the current LCD by reference, not the skin or host widgets."""
        if not (self.tracks.screen or self.tracks.audio):
            return
        if at is None:
            at = self.elapsed()
        tick = int(at * FPS)
        if self.last == tick or self.face.frame.isNull() or not self.pictures.acquire(False):
            return
        self.last = tick
        frame = QImage(self.face.frame) if self.tracks.screen else None
        self._submit(('tick', at, frame, self.face.quarters(lcd=True), self.point, self.vector))

    def audio(self, timestamp, pcm):
        # Direct connection from the SSH thread. Do not access any widgets here.
        if self.tracks.audio and timestamp >= self.started:
            self._submit(('audio', timestamp - self.started, pcm))

    def _event(self, at, kind, **values):
        self._submit(('event', dict(t_us=round(at * 1_000_000), type=kind, **values)))

    def _gravity(self, at):
        vector = studio_gravity.acceleration(self.sensor, self.pose)
        if self.vector != vector:
            self.vector = vector
            self._event(at, 'gravity', milli_g=vector)

    def input(self, message):
        at = self.elapsed()
        op, *args = message
        if op == 'key' and self.tracks.keys:
            self._event(at, 'key', code=args[0], down=args[1])
        elif op == 'ptr' and (self.tracks.keys or self.tracks.touch):
            x, y, down = args
            self._event(at, 'touch', x=x, y=y, down=down)
            if self.tracks.touch:
                self.point = (x, y) if down else None
                self.sample(at)
        elif self.tracks.gravity and op in ('gravity-view', 'resources-config', 'gravity-preview'):
            if op == 'gravity-view':
                self.pose = args[0]
            else:
                self.sensor = args[0]
            self._gravity(at)


class _Folder(QLineEdit):
    def set_folder(self, path):
        self.setToolTip(str(path))
        self.setText(self.fontMetrics().elidedText(str(path), Qt.ElideMiddle, max(10, self.width() - 34)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_folder(self.toolTip())


class SessionRecorder(QDialog):
    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.worker = self.capture = self.last_folder = None
        self.setWindowTitle('Session Recorder')
        self.setWindowFlag(Qt.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumWidth(440)
        self.resize(500, 324)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(14)
        title = QHBoxLayout()
        title.addWidget(label(studio.phone.display_name, 'title'), 1)
        self.status = label('', 'saved')
        title.addWidget(self.status)
        layout.addLayout(title)
        layout.addWidget(panel('rule'))
        tracks = QHBoxLayout()
        tracks.setSpacing(26)
        layout.addLayout(tracks)

        def group(name, choices):
            column = QVBoxLayout()
            column.setSpacing(10)
            column.addWidget(label(name, 'kicker'))
            for field in choices:
                column.addWidget(field)
                field.toggled.connect(self.update_buttons)
            column.addStretch()
            tracks.addLayout(column, 1)

        self.screen = QCheckBox('Screen recording')
        self.inputs = QCheckBox('Input recording')
        self.sound = QCheckBox('Record audio')
        self.touch = QCheckBox('Touch')
        self.gravity = QCheckBox('Accelerometer')
        self.screen.setChecked(True)
        self.sound.setChecked(True)
        self.touch.setToolTip('Record touch events and show contact on the video.')
        self.gravity.setToolTip('Record gravity and show a small tilt indicator.')
        self.inputs.setToolTip('Save key and touch events with timestamps.')
        self.screen.setToolTip('Record the phone screen as an AVI file.')
        self.sound.setToolTip('Phone audio only. Saves a WAV file without screen recording.')
        group('CAPTURE', (self.screen, self.inputs, self.sound))
        group('SENSORS', (self.touch, self.gravity))
        layout.addStretch()

        self.destination = self.default_folder()
        self.path = _Folder()
        self.path.set_folder(self.destination)
        self.path.setReadOnly(True)
        self.path.setFocusPolicy(Qt.NoFocus)
        self.path.setAccessibleName('Recording folder')
        self.browse = button('Browse…', self.choose_folder)
        location = QHBoxLayout()
        location.addWidget(self.path, 1)
        location.addWidget(self.browse)
        layout.addLayout(location)
        layout.addWidget(panel('rule'))
        bar = QHBoxLayout()
        self.open_folder = button('Open folder', self.reveal)
        bar.addWidget(self.open_folder)
        bar.addStretch()
        self.start_button = button('Start', self.start, 'primary')
        self.stop_button = button('Stop', self.stop)
        for action in (self.start_button, self.stop_button):
            action.setMinimumWidth(86)
            bar.addWidget(action)
        layout.addLayout(bar)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.poll)
        self.timer.start(250)
        self.bind(studio.worker)
        self.update_buttons()

    def default_folder(self):
        project = getattr(self.studio, 'project_dir', None)
        if project is not None:
            return Path(project) / 'Recordings'
        movies = QStandardPaths.writableLocation(QStandardPaths.MoviesLocation)
        return (Path(movies) if movies else Path.home()) / 'Interfaz'

    def bind(self, worker):
        if worker and (worker.action != 'run' or worker.stopping):
            worker = None
        if self.worker is worker:
            return
        if self.worker is not None:
            self.stop()
            self.worker.finished.disconnect(self.phone_ended)
        self.worker = worker
        if worker is not None:
            worker.finished.connect(self.phone_ended)
        self.update_buttons()

    def phone_ended(self):
        if self.sender() is self.worker:
            self.bind(None)

    def ready(self):
        return bool(self.worker and not self.worker.stopping and not self.studio.face.frame.isNull())

    def update_buttons(self):
        capturing = self.capture is not None
        phone = self.studio.phone
        for field in (self.screen, self.inputs, self.sound, self.browse):
            field.setEnabled(not capturing)
        self.gravity.setEnabled(not capturing and resources.has_accelerometer(phone))
        self.touch.setEnabled(not capturing and phone.touch)
        self.open_folder.setEnabled(bool(self.last_folder or self.destination.is_dir()))
        self.start_button.setEnabled(not capturing and self.ready() and any(
            x.isEnabled() and x.isChecked() for x in
            (self.screen, self.inputs, self.sound, self.touch, self.gravity)))
        self.stop_button.setEnabled(capturing)
        if not capturing:
            self.status.setText('Start the phone first' if not self.ready() else
                                'Saved' if self.last_folder else '')

    def choose_folder(self):
        selected = QFileDialog.getExistingDirectory(self, 'Recording folder', str(self.destination))
        if selected:
            self.destination = Path(selected)
            self.last_folder = None
            self.path.set_folder(self.destination)
            self.update_buttons()

    def reveal(self):
        folder = self.capture.folder if self.capture else self.last_folder or self.destination
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def start(self):
        if self.capture or not self.start_button.isEnabled() or not self.ready():
            return
        tracks = Tracks(self.screen.isChecked(), self.inputs.isChecked(), self.sound.isChecked(),
                        self.touch.isEnabled() and self.touch.isChecked(),
                        self.gravity.isEnabled() and self.gravity.isChecked())
        try:
            self.capture = Capture(self.destination, self.studio.face, self.worker, tracks)
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self, self.windowTitle(), str(error))
            return
        self.worker.record_input.connect(self.capture.input)
        if tracks.audio:
            self.worker.audio.samples.connect(self.capture.audio, Qt.DirectConnection)
        self.timer.start(16)
        self.status.setText('Recording')
        self.update_buttons()
        self.open_folder.setEnabled(True)
        self.studio.activateWindow()
        self.studio.face.setFocus()

    def stop(self):
        if self.capture is None:
            return
        capture = self.capture
        self.worker.record_input.disconnect(capture.input)
        if capture.tracks.audio:
            self.worker.audio.samples.disconnect(capture.audio)
        capture.stop()
        self.capture = None
        self.last_folder = capture.folder
        self.timer.start(250)
        self.update_buttons()
        if capture.error:
            self.status.setText('Recording failed')
            QMessageBox.warning(self, self.windowTitle(), capture.error)

    def poll(self):
        if not self.capture:
            if self.status.text() == 'Start the phone first' and self.ready():
                self.update_buttons()
        elif self.capture.error or not self.ready():
            self.stop()
        else:
            self.capture.sample()

    def done(self, result):
        self.bind(None)
        self.timer.stop()
        if getattr(self.studio, 'recorder_window', None) is self:
            self.studio.recorder_window = None
        super().done(result)


def open_recorder(studio):
    dialog = getattr(studio, 'recorder_window', None)
    if dialog is None:
        dialog = studio.recorder_window = SessionRecorder(studio)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.showNormal()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
