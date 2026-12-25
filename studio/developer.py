"""Modeless phone tools and cross-window monitors. All exports are explicit."""
from collections import deque
import csv
from datetime import datetime
import math
from pathlib import Path
import re
from time import monotonic

from PySide6.QtCore import QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog,
                               QGridLayout, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
                               QPlainTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout)
from .design import button, label
from .resource_panel import MISSING, Trend, number, rate, size


def percent(n):
    return f'{n:.1f}%' if number(n) else MISSING


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def link_info(worker):
    gateway = worker.gateway if worker else None
    data = gateway.stats() if gateway else {}
    state = ('Connected' if data.get('connected') else 'Disconnected'
             if worker and worker.online else 'Off')
    return state, data


class Tool(QDialog):
    def __init__(self, host, title, *, global_view=False):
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
        self.head.addWidget(label(title if global_view else host.phone.display_name, 'title'))
        self.status = label('', 'saved')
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
        self.status.setText('Running' if worker else 'Stopped')

    def release(self):
        self.timer.stop()
        self.bind(None)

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
        grid.setStyleSheet('QTreeWidget::item{padding:6px 5px;}')
        grid.header().setStretchLastSection(False)
        grid.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        grid.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.body.addWidget(grid, 1)
        return grid

    def footer(self, *buttons):
        row = QHBoxLayout()
        self.body.addLayout(row)
        for b in buttons:
            row.addWidget(b)
        row.addStretch()
        row.addWidget(button('Close', self.close))

    def export(self, filename, headers, rows):
        path, _ = QFileDialog.getSaveFileName(self, 'Export', str(
            (self.host.project_dir or Path.home()) / filename), 'CSV (*.csv)')
        if not path:
            return
        try:
            with Path(path).open('w', encoding='utf-8-sig', newline='') as out:
                writer = csv.writer(out)
                writer.writerow(headers)
                writer.writerows(map(csv_cell, row) for row in rows)
        except OSError as exc:
            QMessageBox.warning(self, 'Export', str(exc))


def frame_summary(durations):
    if not durations:
        return None, None, None, 0
    values = sorted(durations)
    p99 = values[math.ceil(.99 * len(values)) - 1]
    worst = values[-math.ceil(len(values) * .01):]
    return (sum(values) / len(values), p99,
            len(worst) * 1000 / sum(worst), sum(v > 50 for v in values))


class Profiler(Tool):
    """Measure changed frames delivered to the UI, including transport delays."""
    def __init__(self, host):
        super().__init__(host, 'Game Profiler')
        self.process = QComboBox()
        self.process.setMinimumWidth(210)
        self.process.addItem('Whole phone', None)
        self.process.setVisible(not host.phone.legacy)
        self.head.addWidget(self.process)
        self.charts = []
        grid = QGridLayout()
        self.body.addLayout(grid, 1)
        for i, (name, color) in enumerate([('Display FPS', '#ff5700'), ('Frame time', '#327ec8'),
                                           ('Emulator CPU', '#22865e'), ('Emulator RAM', '#8757c1')]):
            chart = Trend(name, color)
            self.charts.append(chart)
            grid.addWidget(chart, i // 2, i % 2)
        self.values = []
        metrics = QHBoxLayout()
        self.body.addLayout(metrics)
        for title in ('1% low', 'P99 frame', 'Frames > 50 ms', 'Peak RAM'):
            group = QVBoxLayout()
            group.addWidget(label(title, 'saved'))
            value = label(MISSING, 'title')
            self.values.append(value)
            group.addWidget(value)
            metrics.addLayout(group, 1)
        self.rows = deque(maxlen=36000)
        self.recent_frames = deque(maxlen=12000)
        self.export_button = button('Export CSV', self.write)
        self.footer(button('Reset', self.reset), self.export_button)
        self.process.currentIndexChanged.connect(self.reset)
        self.tasks = {}
        self.sample = {}
        self.reset()

    def attach(self):
        self.reset()
        self.worker.resource_sample.connect(self.receive)
        self.worker.send('resources-watch', True)
        if not self.host.phone.legacy:
            self.worker.send('resources-processes', True)
        self.timer.start(1000)

    def detach(self):
        self.timer.stop()
        if self.worker:
            self.worker.resource_sample.disconnect(self.receive)
            self.worker.send('resources-watch', False)
            if not self.host.phone.legacy:
                self.worker.send('resources-processes', False)
        self.tasks, self.sample = {}, {}

    def reset(self):
        self.start = self.last = monotonic()
        self.previous = None
        self.frames = 0
        self.intervals = []
        self.recent_frames.clear()
        self.slow_frames = 0
        self.peak = None
        self.rows.clear()
        self.export_button.setEnabled(False)
        for chart in self.charts:
            chart.samples.clear()
            chart.push(None, MISSING)
        for field in self.values:
            field.setText(MISSING)
        scope = 'App' if self.process.currentData() is not None else 'Emulator'
        for chart, suffix in zip(self.charts[2:], [' CPU', ' RAM']):
            chart.title = scope + suffix
            chart.setAccessibleName(chart.title)

    def receive(self, sample):
        if self.sender() is not self.worker:
            return
        self.sample = sample
        self.received = monotonic()
        if 'processes' in sample and not self.host.phone.legacy:
            self.tasks = {p['pid']: p for p in sample['processes']
                          if isinstance(p, dict) and 'pid' in p and isinstance(p.get('name'), str)}
            current = self.process.currentData()
            name = self.process.currentText()
            with QSignalBlocker(self.process):
                self.process.clear()
                self.process.addItem('Whole phone', None)
                for pid, proc in sorted(self.tasks.items(), key=lambda item: item[1]['name'].lower()):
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
            self.recent_frames.append((now, delta))
        self.previous = now
        self.frames += 1

    def tick(self):
        now = monotonic()
        fps = self.frames / max(.001, now - self.last)
        while self.recent_frames and now - self.recent_frames[0][0] > 60:
            self.recent_frames.popleft()
        avg, _, _, slow = frame_summary(self.intervals)
        _, p99, low, _ = frame_summary([delta for _, delta in self.recent_frames])
        self.slow_frames += slow
        self.frames, self.last, self.intervals = 0, now, []
        pid = self.process.currentData()
        valid = self.sample and now - self.received < 5
        sample = (self.sample if pid is None else self.tasks.get(pid, {})) if valid else {}
        cpu = sample.get('cpu_pct')
        ram = sample.get('rss_mb')
        if pid is not None and number(sample.get('ram_kb')):
            ram = sample['ram_kb'] / 1024
        if number(ram):
            self.peak = max(self.peak or 0, ram)
        for chart, value, text in zip(self.charts, [fps, avg, cpu, ram], [
                f'{fps:.1f}', f'{avg:.1f} ms' if avg else MISSING, percent(cpu), size(ram)]):
            chart.push(value, text)
        for field, text in zip(self.values, [f'{low:.1f} FPS' if low else MISSING,
                                             f'{p99:.1f} ms' if p99 else MISSING, str(self.slow_frames), size(self.peak)]):
            field.setText(text)
        self.rows.append((round(now-self.start, 3), self.process.currentText(), round(fps, 2),
                          avg, p99, low, slow, cpu, ram))
        self.export_button.setEnabled(True)

    def write(self):
        self.export('profile.csv', ['Seconds', 'CPU/RAM scope', 'Display FPS', 'Frame ms', 'P99 ms (60 s)',
                                    '1% low FPS (60 s)', 'Frames > 50 ms', 'CPU %', 'RAM MB'], list(self.rows))


class Debugger(Tool):
    def __init__(self, host):
        super().__init__(host, 'Live Debugger')
        self.pause = button('Pause phone', self.toggle)
        self.registers = button('Registers', lambda: self.worker.send('debug', 'registers'))
        self.head.addWidget(self.pause)
        self.head.addWidget(self.registers)
        self.lines = deque(maxlen=5000)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText('Filter messages')
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.refresh)
        self.actions.addWidget(self.filter)
        self.errors = QCheckBox('Errors only')
        self.errors.toggled.connect(self.refresh)
        self.actions.addWidget(self.errors)
        self.on_panic = QCheckBox('Pause on panic')
        self.actions.addWidget(self.on_panic)
        self.freeze = QCheckBox('Freeze log')
        self.freeze.toggled.connect(self.refresh)
        self.actions.addWidget(self.freeze)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(5000)
        self.output.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.output.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.body.addWidget(self.output, 1)
        self.footer(button('Clear', self.clear), button('Export CSV', self.write))
        self.paused(False)

    def attach(self):
        w = self.worker
        w.debug_lines.connect(self.serial)
        w.debug_paused.connect(self.paused)
        w.debug_panic.connect(self.panic)
        w.activity.connect(self.record)
        w.message.connect(self.message)
        w.failed.connect(self.failure)
        w.send('debug', 'open')
        self.paused(False)

    def detach(self):
        w = self.worker
        if w:
            w.send('debug', 'close')
            for signal, slot in ((w.debug_lines,self.serial), (w.debug_paused,self.paused), (w.debug_panic,self.panic),
                                 (w.activity,self.record), (w.message,self.message), (w.failed,self.failure)):
                signal.disconnect(slot)
        self.pause.setEnabled(False)
        self.registers.setEnabled(False)

    def toggle(self):
        if self.worker:
            self.host.release()
            self.pause.setEnabled(False)
            self.worker.send('debug', 'resume' if self.stopped else 'pause')

    def panic(self):
        if self.sender() is self.worker and self.on_panic.isChecked() and not self.stopped and self.pause.isEnabled():
            self.toggle()

    def paused(self, state):
        self.stopped = state
        self.pause.setText('Resume phone' if state else 'Pause phone')
        self.status.setText('Paused' if state else 'Running' if self.worker else 'Stopped')
        self.pause.setEnabled(self.worker is not None)
        self.registers.setEnabled(self.worker is not None)

    def visible_line(self, text):
        return (self.filter.text().casefold() in text.casefold() and
                (not self.errors.isChecked() or re.search('error|panic|fault|exception|crash|fail|abort', text, re.I)))

    def refresh(self):
        if not self.freeze.isChecked():
            self.output.setPlainText('\n'.join(text for text in self.lines if self.visible_line(text)))
            self.output.verticalScrollBar().setValue(self.output.verticalScrollBar().maximum())

    def clear(self):
        self.lines.clear()
        self.output.clear()

    def message(self, text):
        self.record('Emulator', text)

    def failure(self, text):
        self.record('Error', text)

    def record(self, source, text):
        self.serial(text.splitlines(), source)

    def serial(self, messages, source='Serial'):
        timestamp = datetime.now().strftime('%H:%M:%S.%f')[:-3]
        output = []
        for message in messages:
            text = f'{timestamp}  {source:<10}  {message}'
            self.lines.append(text)
            if not self.freeze.isChecked() and self.visible_line(text):
                output.append(text)
        if output:
            self.output.appendPlainText('\n'.join(output))

    def write(self):
        self.export('debug.csv', ['Log'], [[line] for line in self.output.toPlainText().splitlines()])


class Inspector(Tool):
    def __init__(self, host):
        super().__init__(host, 'Network Inspector')
        self.resize(910, 465)
        self.trace = None
        self.filter = QLineEdit()
        self.filter.setPlaceholderText('Filter by address, port or protocol')
        self.filter.setClearButtonEnabled(True)
        self.actions.addWidget(self.filter)
        self.headers = ['Remote', 'Phone', 'Protocol', 'Received', 'Sent', 'Packets', 'State', 'Last activity']
        self.grid = self.table(self.headers)
        self.grid.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.footer(button('Clear', self.clear), button('Export CSV', self.write))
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
        state, data = link_info(self.worker)
        self.status.setText(f"{state}    ↓ {rate(data.get('rx_bps'))}    ↑ {rate(data.get('tx_bps'))}"
                            if data else state if self.worker else 'Stopped')
        gateway = self.worker.gateway if self.worker else None
        trace = gateway.traffic if gateway else None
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
        for proto, local, remote, rx, tx, count, last, status in reversed(self.trace.endpoints()):
            if self.filter.text().casefold() not in f'{proto} {local} {remote} {status}'.casefold():
                continue
            elapsed = max(0, int(now - last))
            self.rows.append([remote, local, proto, rx, tx, count, status, elapsed])
            QTreeWidgetItem(self.grid, [remote, local, proto, size(rx,'B'), size(tx,'B'),
                                        str(count), status, f'{elapsed} s'])
        self.grid.verticalScrollBar().setValue(scroll)

    def write(self):
        self.export('connections.csv', [*self.headers[:3], 'Received bytes', 'Sent bytes',
                                        'Packets', 'State', 'Seconds ago'], list(self.rows))


class Overview(Tool):
    def __init__(self, host, network):
        super().__init__(host, 'Network monitor' if network else 'Live stats', global_view=True)
        self.network = network
        self.resize(820, 345)
        self.samples = {}
        self.grid = self.table(['Phone', 'Link', 'TCP', 'Download', 'Upload', 'Received', 'Sent']
                               if network else ['Phone', 'State', 'FPS', 'Emulator CPU', 'Emulator RAM',
                                                'Symbian RAM free'])
        self.footer()
        self.timer.start(1000)
        self.tick()

    def receive(self, sample):
        if self.sender() in self.samples:
            self.samples[self.sender()] = (monotonic(), sample)

    def unsubscribe(self, worker):
        self.samples.pop(worker, None)
        worker.resource_sample.disconnect(self.receive)
        worker.finished.disconnect(self.ended)
        worker.send('resources-watch', False)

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
        for window in sorted(self.host.windows, key=lambda w: w.phone.display_name):
            w = window.worker
            if not w or w.action != 'run' or w.stopping:
                w = None
            if self.network:
                state, data = link_info(w)
                fields = [state, str(data.get('connections', MISSING)), rate(data.get('rx_bps')),
                          rate(data.get('tx_bps')), size(data.get('rx_bytes'), 'B'), size(data.get('tx_bytes'), 'B')]
            else:
                if w and w not in self.samples:
                    self.samples[w] = (0, {})
                    w.resource_sample.connect(self.receive)
                    w.finished.connect(self.ended)
                    w.send('resources-watch', True)
                stamp, values = self.samples.get(w, (0, {}))
                if monotonic() - stamp > 5:
                    values = {}
                fields = ['Running' if w else 'Stopped', f'{window.face.fps_value:.1f}' if w else MISSING,
                          percent(values.get('cpu_pct')), size(values.get('rss_mb')), size(values.get('phone_free_mb'))]
            if w:
                live.add(w)
            QTreeWidgetItem(self.grid, [window.phone.display_name, *fields])
        for old in self.samples.keys() - live:
            self.unsubscribe(old)


def create_tool(key, host):
    if key in ('network', 'stats'):
        return Overview(host, key == 'network')
    if key == 'rompatcher':
        from .rom_patches import RomPatcherDialog
        return RomPatcherDialog(host)
    return {'profiler': Profiler, 'debugger': Debugger, 'inspector': Inspector}[key](host)
