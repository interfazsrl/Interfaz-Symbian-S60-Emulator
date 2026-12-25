"""Modeless phone tools and cross-window monitors. All exports are explicit."""

import csv
import math
import re
from collections import deque
from datetime import datetime
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .design import button, label
from .resource_panel import MISSING, Trend, number, rate, size


def percent(percentage):
    if number(percentage):
        return f"{percentage:.1f}%"
    else:
        return MISSING


def csvCell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def linkInfo(worker):
    if worker:
        gateway = worker.gateway
    else:
        gateway = None
    if gateway:
        data = gateway.stats()
    else:
        data = {}
    if data.get("connected"):
        state = "Connected"
    elif worker and worker.online:
        state = "Disconnected"
    else:
        state = "Off"
    return state, data


class Tool(QDialog):
    def __init__(self, host, title, *, globalView=False):
        super().__init__(host)
        self.host = host
        self.worker = None
        self.setWindowTitle(title)
        self.resize(790, 490)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 18, 20, 16)
        self.body.setSpacing(12)
        self.head = QHBoxLayout()
        self.body.addLayout(self.head)
        if globalView:
            headerTitle = title
        else:
            headerTitle = host.phone.displayName
        self.head.addWidget(label(headerTitle, "title"))
        self.status = label("", "saved")
        self.head.addWidget(self.status)
        self.head.addStretch()
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        self.body.addLayout(self.actions)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.finished.connect(self.release)

    def bind(self, worker):
        if worker is not self.worker:
            self.detach()
            self.worker = worker
            if worker:
                self.attach()
        if worker:
            self.status.setText("Running")
        else:
            self.status.setText("Stopped")

    def release(self):
        self.timer.stop()
        # Closing a window must not start a fresh status query during teardown.
        if self.worker is not None:
            self.detach()
            self.worker = None

    def detach(self):
        pass

    def attach(self):
        pass

    def tick(self):
        pass

    def table(self, headers):
        grid = QTreeWidget()
        grid.setHeaderLabels(headers)
        grid.setRootIsDecorated(False)
        grid.setUniformRowHeights(True)
        grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        grid.setStyleSheet("QTreeWidget::item{padding:6px 5px;}")
        grid.header().setStretchLastSection(False)
        grid.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        grid.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.body.addWidget(grid, 1)
        return grid

    def footer(self, *buttons):
        row = QHBoxLayout()
        self.body.addLayout(row)
        for actionButton in buttons:
            row.addWidget(actionButton)
        row.addStretch()
        row.addWidget(button("Close", self.close))

    def export(self, filename, headers, rows):
        path, _ = QFileDialog.getSaveFileName(
            self, "Export", str((self.host.projectDir or Path.home()) / filename), "CSV (*.csv)"
        )
        if not path:
            return
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as out:
                writer = csv.writer(out)
                writer.writerow(headers)
                writer.writerows(map(csvCell, row) for row in rows)
        except OSError as errorDetails:
            QMessageBox.warning(self, "Export", str(errorDetails))


def frameSummary(durations):
    if not durations:
        return None, None, None, 0
    values = sorted(durations)
    p99 = values[math.ceil(0.99 * len(values)) - 1]
    worst = values[-math.ceil(len(values) * 0.01) :]
    return (
        sum(values) / len(values),
        p99,
        len(worst) * 1000 / sum(worst),
        sum(brightness > 50 for brightness in values),
    )


class Profiler(Tool):
    """Measure changed frames delivered to the UI, including transport delays."""

    def __init__(self, host):
        super().__init__(host, "Game Profiler")
        self.process = QComboBox()
        self.process.setMinimumWidth(210)
        self.process.addItem("Whole phone", None)
        self.process.setVisible(not host.phone.legacy)
        self.head.addWidget(self.process)
        self.charts = []
        grid = QGridLayout()
        self.body.addLayout(grid, 1)
        for index, (name, color) in enumerate(
            [
                ("Display FPS", "#ff5700"),
                ("Frame time", "#327ec8"),
                ("Emulator CPU", "#22865e"),
                ("Emulator RAM", "#8757c1"),
            ]
        ):
            chart = Trend(name, color)
            self.charts.append(chart)
            grid.addWidget(chart, index // 2, index % 2)
        self.values = []
        metrics = QHBoxLayout()
        self.body.addLayout(metrics)
        for title in ("1% low", "P99 frame", "Frames > 50 ms", "Peak RAM"):
            group = QVBoxLayout()
            group.addWidget(label(title, "saved"))
            value = label(MISSING, "title")
            self.values.append(value)
            group.addWidget(value)
            metrics.addLayout(group, 1)
        self.rows = deque(maxlen=36000)
        self.recentFrames = deque(maxlen=12000)
        self.exportButton = button("Export CSV", self.write)
        self.footer(button("Reset", self.reset), self.exportButton)
        self.process.currentIndexChanged.connect(self.reset)
        self.tasks = {}
        self.sample = {}
        self.reset()

    def attach(self):
        self.reset()
        self.worker.resourceSample.connect(self.receive)
        self.worker.send("resources-watch", True)
        if not self.host.phone.legacy:
            self.worker.send("resources-processes", True)
        self.timer.start(1000)

    def detach(self):
        self.timer.stop()
        if self.worker:
            self.worker.resourceSample.disconnect(self.receive)
            self.worker.send("resources-watch", False)
            if not self.host.phone.legacy:
                self.worker.send("resources-processes", False)
        self.tasks, self.sample = {}, {}

    def reset(self):
        self.start = self.last = monotonic()
        self.previous = None
        self.frames = 0
        self.intervals = []
        self.recentFrames.clear()
        self.slowFrames = 0
        self.peak = None
        self.rows.clear()
        self.exportButton.setEnabled(False)
        for chart in self.charts:
            chart.samples.clear()
            chart.push(None, MISSING)
        for field in self.values:
            field.setText(MISSING)
        if self.process.currentData() is not None:
            scope = "App"
        else:
            scope = "Emulator"
        for chart, suffix in zip(self.charts[2:], [" CPU", " RAM"]):
            chart.title = scope + suffix
            chart.setAccessibleName(chart.title)

    def receive(self, sample):
        if self.sender() is not self.worker:
            return
        self.sample = sample
        self.received = monotonic()
        if "processes" in sample and not self.host.phone.legacy:
            self.tasks = {
                processInfo["pid"]: processInfo
                for processInfo in sample["processes"]
                if isinstance(processInfo, dict)
                and "pid" in processInfo
                and isinstance(processInfo.get("name"), str)
            }
            current = self.process.currentData()
            name = self.process.currentText()
            with QSignalBlocker(self.process):
                self.process.clear()
                self.process.addItem("Whole phone", None)

                def processSortKey(item):
                    return item[1]["name"].lower()

                for pid, proc in sorted(self.tasks.items(), key=processSortKey):
                    self.process.addItem(f"{proc['name']}  ·  {pid}", pid)
                if current is not None:
                    if current not in self.tasks:
                        self.process.addItem(name, current)
                    self.process.setCurrentIndex(self.process.findData(current))

    def frame(self):
        if self.worker is None:
            return
        now = monotonic()
        if self.previous is not None and now > self.previous:
            delta = (now - self.previous) * 1000
            self.intervals.append(delta)
            self.recentFrames.append((now, delta))
        self.previous = now
        self.frames = self.frames + 1

    def tick(self):
        now = monotonic()
        fps = self.frames / max(0.001, now - self.last)
        while self.recentFrames and now - self.recentFrames[0][0] > 60:
            self.recentFrames.popleft()
        average, _, _, slow = frameSummary(self.intervals)
        _, p99, low, _ = frameSummary([delta for _, delta in self.recentFrames])
        self.slowFrames = self.slowFrames + slow
        self.frames, self.last, self.intervals = 0, now, []
        pid = self.process.currentData()
        valid = self.sample and now - self.received < 5
        if valid:
            if pid is None:
                sample = self.sample
            else:
                sample = self.tasks.get(pid, {})
        else:
            sample = {}
        cpu = sample.get("cpu_pct")
        ram = sample.get("rss_mb")
        if pid is not None and number(sample.get("ram_kb")):
            ram = sample["ram_kb"] / 1024
        if number(ram):
            self.peak = max(self.peak or 0, ram)
        if average:
            averageLabel = f"{average:.1f} ms"
        else:
            averageLabel = MISSING
        for chart, value, text in zip(
            self.charts,
            [fps, average, cpu, ram],
            [f"{fps:.1f}", averageLabel, percent(cpu), size(ram)],
        ):
            chart.push(value, text)
        if low:
            lowFrameRateLabel = f"{low:.1f} FPS"
        else:
            lowFrameRateLabel = MISSING
        if p99:
            tailLatencyLabel = f"{p99:.1f} ms"
        else:
            tailLatencyLabel = MISSING
        for field, text in zip(
            self.values,
            [
                lowFrameRateLabel,
                tailLatencyLabel,
                str(self.slowFrames),
                size(self.peak),
            ],
        ):
            field.setText(text)
        self.rows.append(
            (
                round(now - self.start, 3),
                self.process.currentText(),
                round(fps, 2),
                average,
                p99,
                low,
                slow,
                cpu,
                ram,
            )
        )
        self.exportButton.setEnabled(True)

    def write(self):
        self.export(
            "profile.csv",
            [
                "Seconds",
                "CPU/RAM scope",
                "Display FPS",
                "Frame ms",
                "P99 ms (60 s)",
                "1% low FPS (60 s)",
                "Frames > 50 ms",
                "CPU %",
                "RAM MB",
            ],
            list(self.rows),
        )


class Debugger(Tool):
    def __init__(self, host):
        super().__init__(host, "Live Debugger")
        self.pause = button("Pause phone", self.toggle)

        def requestRegisters():
            return self.worker.send("debug", "registers")

        self.registers = button("Registers", requestRegisters)
        self.head.addWidget(self.pause)
        self.head.addWidget(self.registers)
        self.lines = deque(maxlen=5000)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter messages")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.refresh)
        self.actions.addWidget(self.filter)
        self.errors = QCheckBox("Errors only")
        self.errors.toggled.connect(self.refresh)
        self.actions.addWidget(self.errors)
        self.onPanic = QCheckBox("Pause on panic")
        self.actions.addWidget(self.onPanic)
        self.freeze = QCheckBox("Freeze log")
        self.freeze.toggled.connect(self.refresh)
        self.actions.addWidget(self.freeze)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(5000)
        self.output.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.body.addWidget(self.output, 1)
        self.footer(button("Clear", self.clear), button("Export CSV", self.write))
        self.paused(False)

    def attach(self):
        worker = self.worker
        worker.debugLines.connect(self.serial)
        worker.debugPaused.connect(self.paused)
        worker.debugPanic.connect(self.panic)
        worker.activity.connect(self.record)
        worker.message.connect(self.message)
        worker.failed.connect(self.failure)
        worker.send("debug", "open")
        self.paused(False)

    def detach(self):
        worker = self.worker
        if worker:
            worker.send("debug", "close")
            for signal, slot in (
                (worker.debugLines, self.serial),
                (worker.debugPaused, self.paused),
                (worker.debugPanic, self.panic),
                (worker.activity, self.record),
                (worker.message, self.message),
                (worker.failed, self.failure),
            ):
                signal.disconnect(slot)
        self.pause.setEnabled(False)
        self.registers.setEnabled(False)

    def toggle(self):
        if self.worker:
            self.host.release()
            self.pause.setEnabled(False)
            if self.stopped:
                self.worker.send("debug", "resume")
            else:
                self.worker.send("debug", "pause")

    def panic(self):
        if (
            self.sender() is self.worker
            and self.onPanic.isChecked()
            and not self.stopped
            and self.pause.isEnabled()
        ):
            self.toggle()

    def paused(self, state):
        self.stopped = state
        if state:
            self.pause.setText("Resume phone")
        else:
            self.pause.setText("Pause phone")
        if state:
            self.status.setText("Paused")
        elif self.worker:
            self.status.setText("Running")
        else:
            self.status.setText("Stopped")
        self.pause.setEnabled(self.worker is not None)
        self.registers.setEnabled(self.worker is not None)

    def visibleLine(self, text):
        return self.filter.text().casefold() in text.casefold() and (
            not self.errors.isChecked()
            or re.search("error|panic|fault|exception|crash|fail|abort", text, re.I)
        )

    def refresh(self):
        if not self.freeze.isChecked():
            self.output.setPlainText(
                "\n".join(text for text in self.lines if self.visibleLine(text))
            )
            self.output.verticalScrollBar().setValue(self.output.verticalScrollBar().maximum())

    def clear(self):
        self.lines.clear()
        self.output.clear()

    def message(self, text):
        self.record("Emulator", text)

    def failure(self, text):
        self.record("Error", text)

    def record(self, source, text):
        self.serial(text.splitlines(), source)

    def serial(self, messages, source="Serial"):
        timestamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        output = []
        for message in messages:
            text = f"{timestamp}  {source:<10}  {message}"
            self.lines.append(text)
            if not self.freeze.isChecked() and self.visibleLine(text):
                output.append(text)
        if output:
            self.output.appendPlainText("\n".join(output))

    def write(self):
        self.export(
            "debug.csv", ["Log"], [[line] for line in self.output.toPlainText().splitlines()]
        )


class Inspector(Tool):
    def __init__(self, host):
        super().__init__(host, "Network Inspector")
        self.resize(910, 465)
        self.trace = None
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by address, port or protocol")
        self.filter.setClearButtonEnabled(True)
        self.actions.addWidget(self.filter)
        self.headers = [
            "Remote",
            "Phone",
            "Protocol",
            "Received",
            "Sent",
            "Packets",
            "State",
            "Last activity",
        ]
        self.grid = self.table(self.headers)
        self.grid.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.footer(button("Clear", self.clear), button("Export CSV", self.write))
        self.filter.textChanged.connect(self.tick)
        self.rows = []

    def attach(self):
        self.timer.start(800)
        self.tick()

    def detach(self):
        self.timer.stop()
        if self.trace:
            self.trace.inspect(False)
            self.trace = None

    def clear(self):
        if self.trace:
            self.trace.inspect(True)
        self.rows.clear()
        self.grid.clear()

    def tick(self):
        state, data = linkInfo(self.worker)
        if data:
            networkStatus = (
                f"{state}    ↓ {rate(data.get('rx_bps'))}    ↑ {rate(data.get('tx_bps'))}"
            )
        elif self.worker:
            networkStatus = state
        else:
            networkStatus = "Stopped"
        self.status.setText(networkStatus)
        if self.worker:
            gateway = self.worker.gateway
        else:
            gateway = None
        if gateway:
            trace = gateway.traffic
        else:
            trace = None
        if self.trace is not trace:
            if self.trace:
                self.trace.inspect(False)
            self.trace = trace
            self.clear()
        if not self.trace:
            return
        self.rows = []
        now = monotonic()
        scroll = self.grid.verticalScrollBar().value()
        self.grid.clear()
        for proto, local, remote, receivedBytes, transmittedBytes, count, last, status in reversed(
            self.trace.endpoints()
        ):
            if self.filter.text().casefold() not in f"{proto} {local} {remote} {status}".casefold():
                continue
            elapsed = max(0, int(now - last))
            self.rows.append(
                [remote, local, proto, receivedBytes, transmittedBytes, count, status, elapsed]
            )
            QTreeWidgetItem(
                self.grid,
                [
                    remote,
                    local,
                    proto,
                    size(receivedBytes, "B"),
                    size(transmittedBytes, "B"),
                    str(count),
                    status,
                    f"{elapsed} s",
                ],
            )
        self.grid.verticalScrollBar().setValue(scroll)

    def write(self):
        self.export(
            "connections.csv",
            [*self.headers[:3], "Received bytes", "Sent bytes", "Packets", "State", "Seconds ago"],
            list(self.rows),
        )


class Overview(Tool):
    def __init__(self, host, network):
        if network:
            panelTitle = "Network monitor"
        else:
            panelTitle = "Live stats"
        super().__init__(host, panelTitle, globalView=True)
        self.network = network
        self.resize(820, 345)
        self.samples = {}
        if network:
            columnLabels = ["Phone", "Link", "TCP", "Download", "Upload", "Received", "Sent"]
        else:
            columnLabels = [
                "Phone",
                "State",
                "FPS",
                "Emulator CPU",
                "Emulator RAM",
                "Symbian RAM free",
            ]
        self.grid = self.table(columnLabels)
        self.footer()
        self.timer.start(1000)
        self.tick()

    def receive(self, sample):
        if self.sender() in self.samples:
            self.samples[self.sender()] = (monotonic(), sample)

    def unsubscribe(self, worker):
        self.samples.pop(worker, None)
        worker.resourceSample.disconnect(self.receive)
        worker.finished.disconnect(self.ended)
        worker.send("resources-watch", False)

    def ended(self):
        if self.sender() in self.samples:
            self.unsubscribe(self.sender())

    def release(self):
        self.timer.stop()
        for worker in list(self.samples):
            self.unsubscribe(worker)

    def tick(self):
        live = set()
        self.grid.clear()

        def windowSortKey(candidateWindow):
            return candidateWindow.phone.displayName

        for window in sorted(self.host.windows, key=windowSortKey):
            candidateWindow = window.worker
            if not candidateWindow or candidateWindow.action != "run" or candidateWindow.stopping:
                candidateWindow = None
            if self.network:
                state, data = linkInfo(candidateWindow)
                fields = [
                    state,
                    str(data.get("connections", MISSING)),
                    rate(data.get("rx_bps")),
                    rate(data.get("tx_bps")),
                    size(data.get("rx_bytes"), "B"),
                    size(data.get("tx_bytes"), "B"),
                ]
            else:
                if candidateWindow and candidateWindow not in self.samples:
                    self.samples[candidateWindow] = (0, {})
                    candidateWindow.resourceSample.connect(self.receive)
                    candidateWindow.finished.connect(self.ended)
                    candidateWindow.send("resources-watch", True)
                stamp, values = self.samples.get(candidateWindow, (0, {}))
                if monotonic() - stamp > 5:
                    values = {}
                if candidateWindow:
                    runningState = "Running"
                    frameRateLabel = f"{window.face.fpsValue:.1f}"
                else:
                    runningState = "Stopped"
                    frameRateLabel = MISSING
                fields = [
                    runningState,
                    frameRateLabel,
                    percent(values.get("cpu_pct")),
                    size(values.get("rss_mb")),
                    size(values.get("phone_free_mb")),
                ]
            if candidateWindow:
                live.add(candidateWindow)
            QTreeWidgetItem(self.grid, [window.phone.displayName, *fields])
        for old in self.samples.keys() - live:
            self.unsubscribe(old)


def createTool(key, host):
    if key in ("network", "stats"):
        return Overview(host, key == "network")
    if key == "rompatcher":
        from .rom_patches import RomPatcherDialog

        return RomPatcherDialog(host)
    return {"profiler": Profiler, "debugger": Debugger, "inspector": Inspector}[key](host)
