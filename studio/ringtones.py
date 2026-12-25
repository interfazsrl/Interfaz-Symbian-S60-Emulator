"""Preview the selected S60 first edition phone's own ringtones."""

import json
import re
import shlex
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QVBoxLayout,
)

from . import resources
from .audio import FRAME, RATE, PhoneAudio
from .design import button, label
from .devices import ROOT
from .ringtone_synth import renderRingtone
from .runner import connect
from .variants import active, route

MAX_AUDIO_BYTES = 8 * 1024 * 1024
MAX_LIST_BYTES = 256 * 1024
IDENTIFIER = re.compile("[a-f0-9]{32}")


def readLibrary(engine, instance, identifier, cancelled):
    if identifier and not IDENTIFIER.fullmatch(identifier):
        raise ValueError("Invalid ringtone selection.")
    arguments = ["python3", "-B", "-", engine, instance]
    maximum = MAX_LIST_BYTES
    if identifier:
        arguments.append(identifier)
        maximum = MAX_AUDIO_BYTES
    with connect(cancelled.is_set) as connection:
        if cancelled.is_set():
            raise InterruptedError
        command = "cd engine && " + shlex.join(arguments)
        stream, output, errors = connection.exec_command(command, timeout=30)
        stream.write((ROOT / "guest/ringtone_library.py").read_bytes())
        stream.channel.shutdown_write()
        payload = output.read(maximum + 1)
        if len(payload) > maximum:
            raise ValueError("Ringtone data is too large.")
        if output.channel.recv_exit_status():
            raise RuntimeError("Could not read the ringtone library.")
    if identifier:
        return payload
    tracks = json.loads(payload)
    if not isinstance(tracks, list) or len(tracks) > 512:
        raise ValueError("Invalid ringtone library.")
    for track in tracks:
        if (
            not isinstance(track, dict)
            or not isinstance(track.get("id"), str)
            or not IDENTIFIER.fullmatch(track["id"])
            or not isinstance(track.get("name"), str)
            or not 1 <= len(track["name"]) <= 256
        ):
            raise ValueError("Invalid ringtone entry.")
    return tracks


def renderTrack(engine, instance, source, cancelled):
    if isinstance(source, Path):
        with source.open("rb") as stream:
            data = stream.read(MAX_AUDIO_BYTES + 1)
        if len(data) > MAX_AUDIO_BYTES:
            raise ValueError("The selected file is too large.")
    else:
        data = readLibrary(engine, instance, source, cancelled)
    if cancelled.is_set():
        raise InterruptedError
    return renderRingtone(data, rate=RATE)


class RingtoneDialog(QDialog):
    message = Signal(str)

    def __init__(self, parent, phone, worker):
        super().__init__(parent)
        self.setWindowTitle("Ringtones")
        self.resize(450, 470)
        self.engine, self.instance = route(phone, *active(phone))
        if worker:
            self.engine = worker.engine
            self.instance = worker.instance
        preferences = resources.load(phone)
        self.buffer = preferences["buffer_ms"]
        self.audio = PhoneAudio(self)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Ringtone")
        self.cancelled = threading.Event()
        self.pending = None
        self.loading = False
        self.pcm = b""
        self.position = 0
        self.started = 0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(12)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.shutdown)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        heading = QHBoxLayout()
        heading.addWidget(label(phone.title + "  ·  Ringtones", "title"))
        heading.addStretch()
        self.browse = button("Open file…", self.choose)
        heading.addWidget(self.browse)
        layout.addLayout(heading)
        self.items = QListWidget()
        self.items.setAccessibleName("Ringtones")
        self.items.currentRowChanged.connect(self.selectionChanged)
        self.items.itemActivated.connect(self.play)
        layout.addWidget(self.items, 1)
        self.status = label("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        volumeRow = QHBoxLayout()
        volumeRow.addWidget(label("Preview volume"))
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setAccessibleName("Preview volume")
        self.volume.setRange(0, 100)
        self.volume.setValue(min(10, preferences["volume"]))
        self.level = label("")
        self.level.setMinimumWidth(45)
        self.volume.valueChanged.connect(self.setVolume)
        self.setVolume(self.volume.value())
        volumeRow.addWidget(self.volume, 1)
        volumeRow.addWidget(self.level)
        layout.addLayout(volumeRow)
        controls = QHBoxLayout()
        self.preview = button("Play", self.play, "primary")
        self.preview.setEnabled(False)
        self.stopButton = button("Stop", self.stop)
        self.stopButton.setEnabled(False)
        controls.addWidget(self.preview)
        controls.addWidget(self.stopButton)
        controls.addStretch()
        controls.addWidget(button("Close", self.reject))
        layout.addLayout(controls)
        for control in (self.preview, self.stopButton, self.browse):
            control.setAutoDefault(False)
            control.setFocusPolicy(Qt.StrongFocus)
        self.message.connect(self.audioFailed)
        if phone.state.is_file():
            self.loading = True
            self.status.setText("Reading phone ringtones…")
            self.pending = self.pool.submit(
                readLibrary, self.engine, self.instance, "", self.cancelled
            )
            self.timer.start()
        else:
            self.status.setText("Open a ringtone file or import a phone ROM.")

    def setVolume(self, value):
        self.level.setText(f"{value}%")
        self.audio.configure(value, self.buffer)

    def addTrack(self, title, source):
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, source)
        self.items.addItem(item)
        return item

    def choose(self):
        if not self.loading:
            self.stop()
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "Open ringtone",
            "",
            "Ringtones (*.mid *.midi *.rmi *.kar *.rng *.rtttl *.rtx *.wav)",
        )
        if not filename:
            return
        path = Path(filename)
        for index in range(self.items.count()):
            item = self.items.item(index)
            if item.data(Qt.UserRole) == path:
                self.items.setCurrentItem(item)
                return
        self.items.setCurrentItem(self.addTrack(path.name, path))

    def selectionChanged(self, row):
        self.stop()
        self.preview.setEnabled(row >= 0)
        if row >= 0:
            self.status.setText("Ready")

    def play(self):
        selected = self.items.currentItem()
        if selected is None:
            return
        self.stop()
        self.cancelled = threading.Event()
        self.status.setText("Preparing audio…")
        self.stopButton.setEnabled(True)
        self.preview.setEnabled(False)
        self.pending = self.pool.submit(
            renderTrack, self.engine, self.instance, selected.data(Qt.UserRole), self.cancelled
        )
        self.timer.start()

    def tick(self):
        if self.pending is not None:
            if not self.pending.done():
                return
            future = self.pending
            self.pending = None
            listing = self.loading
            self.loading = False
            try:
                result = future.result()
            except Exception:
                self.stop()
                if listing:
                    self.status.setText("Phone library unavailable. Open a file to preview it.")
                else:
                    self.status.setText("Could not play this ringtone.")
                return
            if listing:
                self.timer.stop()
                for track in result:
                    self.addTrack(track["name"], track["id"])
                if result:
                    self.items.setCurrentRow(0)
                else:
                    self.status.setText("No supported ringtones found in this ROM.")
                return
            self.pcm = result
            self.started = time.monotonic()

        elapsed = time.monotonic() - self.started
        duration = len(self.pcm) / (FRAME * RATE)
        if elapsed >= duration + self.buffer / 1000:
            self.stop()
            self.status.setText("Finished")
            return
        # Feed short blocks at playback speed. PhoneAudio has a bounded queue.
        target = min(len(self.pcm), int((elapsed + 0.024) * RATE) * FRAME)
        if target > self.position:
            end = min(target, self.position + 8192)
            self.audio.submit(self.pcm[self.position : end])
            self.position = end
        self.status.setText(f"Playing   {int(elapsed)} s / {max(1, round(duration))} s")

    def audioFailed(self, message):
        self.stop()
        self.status.setText(message)

    def stop(self):
        self.timer.stop()
        self.cancelled.set()
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None
        self.loading = False
        if self.pcm:
            self.audio.configure(0, self.buffer)
            self.audio.configure(self.volume.value(), self.buffer)
        self.pcm = b""
        self.position = 0
        self.stopButton.setEnabled(False)
        self.preview.setEnabled(self.items.currentItem() is not None)
        self.status.setText("Stopped")

    def shutdown(self):
        self.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
