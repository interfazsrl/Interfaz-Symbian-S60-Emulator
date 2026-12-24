"""Non-blocking resource controls and per-session metrics."""
from collections import deque
from math import atan2, degrees, isfinite
from time import monotonic

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, QSignalBlocker
from PySide6.QtGui import QPainter, QColor, QPen, QPainterPath, QLinearGradient
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget,
                               QButtonGroup, QComboBox, QSpinBox, QSlider, QLineEdit, QTreeWidget,
                               QTreeWidgetItem, QHeaderView, QAbstractItemView, QPlainTextEdit,
                               QMessageBox, QScrollArea, QSizePolicy, QDial)

import studio_gravity
from . import resources
from .design import button, label, panel

MISSING = '—'
STYLE = """
#resourceNav {background:#f6f4f1; border-right:1px solid #e8e5e0;}
#resourceNav QPushButton {border:none; text-align:left; background:transparent;
                          padding:10px 13px; font-weight:400;}
#resourceNav QPushButton:hover {background:#eeeae5;}
#resourceNav QPushButton:checked {background:#ffe5d8; color:#922e08; font-weight:600;}
#resourceNav QPushButton:focus {border:1px solid #e2a688; padding:9px 12px;}
#resourceHead {border-bottom:1px solid #e8e5e0;}
#resourceHead #resourceStatus {padding-left:6px;}
#resourceStatus {color:#716a62;}
#resourceStatus[active="true"] {color:#128044;}
#metricValue {font:600 10pt "Segoe UI";color:#252321;}
#processTable {border:1px solid #ded9d1;border-radius:6px;outline:none;}
#processTable::item {padding:5px 8px;}
QSlider::groove:horizontal {height:5px;border-radius:2px;background:#e6e3df;}
QSlider::sub-page:horizontal {background:#ff4800;border-radius:2px;}
QSlider::handle:horizontal {background:#ffffff;border:2px solid #ff4800;width:12px;
                            margin:-6px 0;border-radius:8px;}
"""


def number(value):
    return type(value) in (float, int) and 0 <= value < 1e17 and isfinite(value)


def size(value, unit='MB'):
    if not number(value):
        return MISSING
    units = ('B', 'KB', 'MB', 'GB', 'TB')
    i = units.index(unit)
    while value >= 1024 and i+1 < len(units):
        i += 1
        value /= 1024
    return (f'{value:.1f}' if 0 < value < 100 else f'{value:.0f}') + ' ' + units[i]


def rate(value):
    return size(value, 'B') + '/s' if number(value) else MISSING


class Trend(QWidget):
    """The last minute of samples. Missing samples break the line."""
    def __init__(self, title, color, ceiling=0):
        super().__init__()
        self.title = title
        self.setAccessibleName(title)
        self.color = QColor(color)
        self.ceiling = ceiling
        self.samples = deque(maxlen=61)
        self.text = MISSING
        self.setMinimumSize(140, 80)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def push(self, value, text):
        self.samples.append(value if number(value) else None)
        self.text = text
        self.setAccessibleDescription(text)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(1, 0, -1, -2)
        p.setPen(self.palette().windowText().color())
        p.drawText(r, Qt.AlignLeft | Qt.AlignTop, self.title)
        f = p.font()
        f.setBold(True)
        p.setFont(f)
        p.setPen(self.palette().windowText().color())
        p.drawText(r, Qt.AlignTop | Qt.AlignRight, self.text)
        r.setTop(p.fontMetrics().height()+12)
        p.setPen(QPen(QColor(145,140,130,65), 1))
        for y in (r.top(), r.center().y(), r.bottom()):
            p.drawLine(r.left(), y, r.right(), y)
        maximum = max([self.ceiling, 1] + [v for v in self.samples if v is not None])
        fill = QLinearGradient(0, r.top(), 0, r.bottom())
        tint = QColor(self.color)
        tint.setAlpha(55)
        fill.setColorAt(0, tint)
        tint.setAlpha(5)
        fill.setColorAt(1, tint)
        path = QPainterPath()
        start = None
        for i, v in enumerate([*self.samples, None]):
            if v is not None:
                x = r.right() - (len(self.samples)-1-i) * (r.width()-1) / 60
                point = QPointF(x, r.bottom() - v/maximum*(r.height()-1))
                if start is None:
                    start = point
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            elif start is not None:
                area = QPainterPath(path)
                area.lineTo(point.x(), r.bottom())
                area.lineTo(start.x(), r.bottom())
                p.fillPath(area, fill)
                p.setPen(QPen(self.color, 2))
                p.drawPath(path)
                p.drawEllipse(point, 1.3, 1.3)
                path = QPainterPath()
                start = None
        p.end()


def row(layout, caption, field, visible=True):
    line = QHBoxLayout()
    text = label(caption)
    text.setBuddy(field)
    if not visible:
        text.hide()
        field.hide()
    line.addWidget(text)
    line.addStretch()
    line.addWidget(field)
    layout.addLayout(line)
    return field


def metric(layout, name, visible=True):
    return row(layout, name, label(MISSING, 'metricValue'), visible)


def choice(layout, title, options):
    combo = QComboBox()
    combo.setMinimumWidth(180)
    for name, value in options:
        combo.addItem(name, value)
    return row(layout, title, combo)


def stepper(title, minimum, maximum, unit, width):
    spin = QSpinBox()
    spin.setRange(minimum, maximum)
    spin.setSuffix(unit)
    spin.setButtonSymbols(QSpinBox.NoButtons)
    spin.setAccessibleName(title)
    spin.setAlignment(Qt.AlignCenter)
    spin.setKeyboardTracking(False)
    box = panel('dimension')
    box.setMinimumWidth(width)
    spin.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    line = QHBoxLayout(box)
    line.setContentsMargins(2, 2, 2, 2)
    line.setSpacing(0)
    for sign, step, name in (('−', spin.stepDown, 'Decrease'), ('+', spin.stepUp, 'Increase')):
        control = button(sign, step)
        control.setAutoRepeat(True)
        control.setAccessibleName(name + ' ' + title)
        line.addWidget(control)
    line.insertWidget(1, spin, 1)
    box.setFocusProxy(spin)
    return spin, box


def limit(layout, title, minimum, maximum, unit, automatic='Auto'):
    """A distinct uncapped setting followed by all valid limits."""
    spin, box = stepper(title, minimum-1, maximum, unit, 180)
    spin.setSpecialValueText(automatic)
    line = QHBoxLayout()
    text = label(title)
    text.setBuddy(spin)
    line.addWidget(text)
    line.addStretch()
    reset = button(automatic, lambda: spin.setValue(spin.minimum()), 'subtle')
    reset.setAccessibleName(title + ' · ' + automatic)
    reset.hide()
    spin.valueChanged.connect(lambda value: reset.setVisible(value != spin.minimum()))
    spin.reset_button = reset
    line.addWidget(reset)
    line.addWidget(box)
    layout.addLayout(line)
    return spin


class AngleDial(QDial):
    """Clockwise rotation with portrait at the top."""
    def __init__(self):
        super().__init__()
        self.setRange(0, 359)
        self.setWrapping(True)
        self.setPageStep(15)
        self.setAccessibleName('Phone rotation')
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(196, 196)

    def point(self, event):
        p = event.position() - QRectF(self.rect()).center()
        if p.manhattanLength() > 5:
            self.setValue(round(degrees(atan2(p.x(), -p.y()))) % 360)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.point(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.point(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.point(event)
            self.setSliderDown(False)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(QRectF(self.rect()).center())
        p.setPen(QPen(QColor('#ff4800' if self.hasFocus() else '#e6e3df'), 2))
        p.drawEllipse(QPointF(), 87, 87)
        for i in range(24):
            p.setPen(QPen(QColor('#716a62' if i % 6 == 0 else '#d3cec7'), 2))
            p.drawLine(0, -85, 0, -76 if i % 6 == 0 else -81)
            p.rotate(15)
        p.rotate(self.value())
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#ff4800'))
        p.drawEllipse(QPointF(0, -87), 7, 7)
        p.setBrush(QColor('#34312e'))
        p.drawRoundedRect(QRectF(-25, -49, 50, 98), 8, 8)
        p.setBrush(QColor('#fff2ea'))
        p.drawRoundedRect(QRectF(-21, -37, 42, 69), 3, 3)
        p.setPen(QPen(QColor('#ff4800'), 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(-6, -43, 6, -43)
        p.setPen(QPen(QColor('#fff2ea'), 2))
        p.drawEllipse(QPointF(0, 40), 3, 3)
        p.end()


class ProcessItem(QTreeWidgetItem):
    def __lt__(self, other):
        column = self.treeWidget().sortColumn()
        if column < 0:
            return False
        if column == 0:
            return self.text(0).casefold() < other.text(0).casefold()
        return self.data(column, Qt.UserRole) < other.data(column, Qt.UserRole)


class ResourcePanel(QWidget):
    def __init__(self, host, phone, settings):
        super().__init__()
        self.host, self.phone = host, phone
        self.worker = None
        self.latest = {}
        self.last_sample = 0
        self.details = False
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        from .design import theme_css
        self.setStyleSheet(theme_css(STYLE))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = panel('resourceHead')
        top = QHBoxLayout(head)
        top.setContentsMargins(20, 15, 20, 15)
        top.addWidget(label(phone.display_name, 'title'))
        self.status = label('Stopped', 'resourceStatus')
        top.addWidget(self.status)
        top.addStretch()
        self.profile = QComboBox()
        self.profile.setAccessibleName('Performance profile')
        self.profile.addItems(['Original', 'Performance', 'Custom'])
        self.profile.setMinimumWidth(156)
        top.addWidget(self.profile)
        layout.addWidget(head)
        body = QHBoxLayout()
        body.setSpacing(0)
        layout.addLayout(body, 1)
        nav = panel('resourceNav')
        side = QVBoxLayout(nav)
        side.setContentsMargins(10, 12, 10, 12)
        side.setSpacing(4)
        body.addWidget(nav)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.tabs = {}
        self.pages = {}
        self.group = QButtonGroup(self)
        for title in ('Overview', 'CPU', 'RAM', 'Graphics', 'Sensors', 'Storage', 'Processes',
                      'Network', 'Audio', 'Diagnostics'):
            if title == 'Sensors' and not resources.has_accelerometer(phone):
                continue
            tab = button(title, lambda checked=False, t=title: self.select(t))
            tab.setMinimumWidth(126)
            tab.setCheckable(True)
            tab.setFocusPolicy(Qt.StrongFocus)
            tab.setAutoDefault(False)
            side.addWidget(tab)
            self.group.addButton(tab)
            self.tabs[title] = tab
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            page = QWidget()
            scroll.setWidget(page)
            self.stack.addWidget(scroll)
            column = QVBoxLayout(page)
            column.setContentsMargins(22, 18, 22, 18)
            column.setSpacing(12)
            self.pages[title] = column
        side.addStretch()
        self.message = label('', 'saved')
        self.message.setWordWrap(True)
        self.build_charts()
        self.build_settings()
        if 'Sensors' in self.pages:
            self.build_sensors()
        self.build_processes()
        if phone.legacy or not phone.engine:
            self.tabs['Processes'].hide()
        self.profile.currentTextChanged.connect(self.choose_profile)
        self.set_settings(settings)
        self.cpu_notice.hide()
        self.select('Overview' if getattr(host, 'worker', None) else 'CPU')

    def build_charts(self):
        overview = self.pages['Overview']
        grid = QGridLayout()
        grid.setHorizontalSpacing(26)
        grid.setVerticalSpacing(20)
        overview.addLayout(grid, 1)
        self.charts = []
        for i, (name, color, high) in enumerate((
                ('Phone CPU', '#e45017', 100), ('Display', '#267d71', 60),
                ('Engine CPU', '#6358a6', 100), ('Engine RAM', '#3479ac', 100))):
            chart = Trend(name, color, high)
            grid.addWidget(chart, i//2, i%2)
            self.charts.append(chart)
        overview.addWidget(label('LAST 60 SECONDS', 'kicker'))
        overview.addWidget(panel('rule'))
        self.resident = metric(overview, 'Phone process memory')
        self.engine_ram = metric(overview, 'Engine memory in use')
        agent = bool(self.phone.engine and not self.phone.legacy)
        self.phone_used = metric(self.pages['RAM'], 'Symbian RAM used / total', agent)
        self.phone_free = metric(self.pages['RAM'], 'Symbian RAM free', agent)
        disk = self.pages['Storage']
        throughput = QHBoxLayout()
        disk.addLayout(throughput)
        self.disk_read = metric(throughput, 'Read')
        throughput.addSpacing(20)
        self.disk_write = metric(throughput, 'Write')
        self.space = {}
        for letter in ('C', 'E'):
            self.space[letter] = metric(disk, letter + ' free / total', agent)
        net = self.pages['Network']
        self.link = metric(net, 'Virtual SIM')
        self.connections = metric(net, 'TCP connections')
        net.addWidget(panel('rule'))
        self.rx = Trend('Download', '#267d71')
        self.tx = Trend('Upload', '#e45017')
        net.addWidget(self.rx, 1)
        net.addWidget(self.tx, 1)
        self.downloaded = metric(net, 'Received')
        self.uploaded = metric(net, 'Sent')
        diagnostics = self.pages['Diagnostics']
        self.log = QPlainTextEdit()
        self.log.setObjectName('files')
        self.log.setReadOnly(True)
        diagnostics.addWidget(self.log, 1)
        if hasattr(self.host, 'activity'):
            self.log.setDocument(self.host.activity.log.document())
            diagnostics.addWidget(button('Open activity log', self.host.show_activity), 0, Qt.AlignRight)

    def build_settings(self):
        cpu = self.pages['CPU']
        self.cpu_chart = Trend('Phone CPU', '#e45017', 100)
        self.cpu_chart.setToolTip('CPU time used by this phone process. One full core is 100%.')
        self.charts[0].setToolTip(self.cpu_chart.toolTip())
        cpu.addWidget(self.cpu_chart, 1)
        self.effective = metric(cpu, 'Active limit / priority')
        cpu.addWidget(panel('rule'))
        self.cpu = limit(cpu, 'CPU limit · one core', 10, 100, '%', 'Unlimited')
        self.priority = choice(cpu, 'Priority', [('Low', 'low'), ('Normal', 'normal'), ('High', 'high')])
        self.cpu_notice = label('', 'saved')
        self.cpu_notice.setWordWrap(True)
        cpu.addWidget(self.cpu_notice)
        graphics = self.pages['Graphics']
        self.frame_chart = Trend('Display', '#267d71', 60)
        graphics.addWidget(self.frame_chart, 1)
        self.fps = limit(graphics, 'Display limit', 10, 60, ' FPS')
        self.renderer = choice(graphics, 'Renderer', [('Auto', 'auto'), ('Host', 'host'), ('Software', 'soft')])
        self.renderer.setToolTip('Takes effect on the next phone start.')
        if self.phone.board_code != 'RM-320':
            self.renderer.clear()
            self.renderer.addItem('Host' if self.phone.board_code == 'RM-807' else 'Software', 'auto')
            self.renderer.setEnabled(False)
        self.controls = {'cpu': self.cpu, 'priority': self.priority, 'fps': self.fps, 'graphics': self.renderer}
        if self.phone.board_code == 'RM-807':
            self.controls['msaa'] = choice(graphics, 'OpenVG anti-aliasing', [('Off', 0), ('2x', 2), ('4x', 4)])
            self.controls['filter'] = choice(graphics, 'OpenVG filter',
                                               [('Auto', 'auto'), ('Nearest', 'nearest'), ('Linear', 'linear')])
        audio = self.pages['Audio']
        self.playback = metric(audio, 'Audio output')
        self.queue = Trend('Queued audio', '#6358a6', 100)
        audio.addWidget(self.queue, 1)
        audio.addWidget(panel('rule'))
        line = QHBoxLayout()
        audio.addLayout(line)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setAccessibleName('Volume')
        self.volume_text = label('', 'metricValue')
        self.volume_text.setMinimumWidth(45)
        self.volume_text.setAlignment(Qt.AlignRight)
        line.addWidget(label('Volume'))
        line.addWidget(self.volume, 1)
        line.addWidget(self.volume_text)
        self.volume.valueChanged.connect(lambda value: self.volume_text.setText(f'{value}%'))
        self.controls['buffer_ms'] = choice(audio, 'Output buffer', [(f'{n} ms', n) for n in resources.BUFFERS])
        for control in self.controls.values():
            signal = control.valueChanged if isinstance(control, QSpinBox) else control.currentIndexChanged
            signal.connect(self.customize)

    def customize(self):
        self.profile.setCurrentText('Custom')

    def build_sensors(self):
        page = self.pages['Sensors']
        self.last_preview = None
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(100)
        self.preview_timer.timeout.connect(self.preview_gravity)
        self.accelerometer = choice(page, 'Accelerometer', [
            ('Follow phone', 'auto'), ('Manual', 'manual'), ('Off', 'off')])
        self.manual = QWidget()
        page.addWidget(self.manual)
        page.addStretch()
        layout = QVBoxLayout(self.manual)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        layout.addWidget(panel('rule'))
        line = QHBoxLayout()
        layout.addLayout(line)
        self.dial = AngleDial()
        line.addWidget(self.dial)
        line.addSpacing(26)
        fields = QVBoxLayout()
        line.addLayout(fields, 1)
        self.angle, angle_box = stepper('Rotation', 0, 359, '°', 122)
        self.angle.setWrapping(True)
        row(fields, 'Rotation', angle_box)
        self.tilt, tilt_box = stepper('Tilt', -90, 90, '°', 122)
        row(fields, 'Tilt', tilt_box)
        self.tilt_slider = QSlider(Qt.Horizontal)
        self.tilt_slider.setRange(-90, 90)
        self.tilt_slider.setAccessibleName('Phone tilt')
        fields.addWidget(self.tilt_slider)
        labels = QHBoxLayout()
        labels.addWidget(label('Face down'))
        labels.addStretch()
        labels.addWidget(label('Face up'))
        fields.addLayout(labels)
        layout.addWidget(panel('rule'))
        self.gravity = metric(layout, 'Gravity')
        for field, slider in ((self.angle, self.dial), (self.tilt, self.tilt_slider)):
            slider.valueChanged.connect(field.setValue)
            field.valueChanged.connect(slider.setValue)
            field.valueChanged.connect(self.update_gravity)
            field.valueChanged.connect(self.queue_preview)
        self.update_gravity()
        self.manual.hide()
        self.accelerometer.currentIndexChanged.connect(
            lambda: self.manual.setVisible(self.accelerometer.currentData() == 'manual'))
        self.accelerometer.currentIndexChanged.connect(self.queue_preview)

    def sensor_values(self):
        return dict(accelerometer=self.accelerometer.currentData(),
                    angle=self.angle.value(), tilt=self.tilt.value())

    def queue_preview(self):
        if self.worker and not self.worker.stopping and not self.preview_timer.isActive():
            # Sample continuous drags without waiting for the user to let go.
            self.preview_timer.start()
            if self.message.text() == 'Settings saved':
                self.message.clear()

    def preview_gravity(self):
        if not self.worker or self.worker.stopping:
            return
        values = self.sensor_values()
        committed = {key: self.worker.controls[key] for key in resources.SENSOR_DEFAULTS}
        if values != (self.last_preview or committed):
            self.worker.send('gravity-preview', values)
            self.last_preview = values if values != committed else None

    def end_preview(self, applying=None):
        if 'Sensors' not in self.pages:
            return
        self.preview_timer.stop()
        # Recheck the LCD on explicit Apply even if only Symbian's own
        # Rotate screen setting has changed since the previous apply.
        reapply = applying is not None and self.tabs['Sensors'].isChecked()
        if (self.last_preview or reapply) and self.worker and not self.worker.stopping:
            saved = {key: self.worker.controls[key] for key in resources.SENSOR_DEFAULTS}
            # Apply sends a new configuration unless the controls are back at
            # their saved values. In that case explicitly undo the last preview.
            if applying is None or resources.runtime(applying) == resources.runtime(self.worker.controls):
                self.worker.send('gravity-preview', saved)
        self.last_preview = None

    def update_gravity(self):
        values = studio_gravity.vector(self.angle.value(), self.tilt.value())
        self.gravity.setText('      '.join(f'{axis}  {value/1000:.3f} g' for axis, value in zip('XYZ', values)))

    def choose_profile(self, name):
        if name != 'Custom':
            self.apply_values(resources.preset(self.phone, name))

    def apply_values(self, data):
        for key, control in self.controls.items():
            with QSignalBlocker(control):
                if isinstance(control, QSpinBox):
                    control.setValue(data[key] or control.minimum())
                    control.reset_button.setVisible(bool(data[key]))
                else:
                    control.setCurrentIndex(control.findData(data[key]))

    def set_settings(self, data):
        self.profile.setCurrentText(data['profile'])
        self.apply_values(data)
        self.volume.setValue(data['volume'])
        self.volume_text.setText(f"{data['volume']}%")
        if 'Sensors' in self.pages:
            self.accelerometer.setCurrentIndex(self.accelerometer.findData(data['accelerometer']))
            self.angle.setValue(data['angle'])
            self.tilt.setValue(data['tilt'])

    def settings(self):
        data = dict(volume=self.volume.value())
        if 'Sensors' in self.pages:
            self.angle.interpretText()
            self.tilt.interpretText()
            data.update(self.sensor_values())
        for key, control in self.controls.items():
            if isinstance(control, QSpinBox):
                control.interpretText()
                data[key] = 0 if control.value() == control.minimum() else control.value()
            else:
                data[key] = control.currentData()
        data['profile'] = self.profile.currentText()
        return resources.normalize(self.phone, data)

    def build_processes(self):
        layout = self.pages['Processes']
        self.search = QLineEdit()
        self.search.setPlaceholderText('Find a process or PID')
        self.search.textChanged.connect(self.filter_processes)
        layout.addWidget(self.search)
        self.table = QTreeWidget()
        self.table.setObjectName('processTable')
        self.table.setHeaderLabels(['Process', 'PID', 'CPU', 'RAM', 'Priority'])
        self.table.setColumnHidden(2, True)
        self.table.setColumnHidden(3, True)
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(True)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(-1, Qt.AscendingOrder)
        head = self.table.header()
        head.setStretchLastSection(False)
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        for i in range(1, 5):
            head.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.update_end)
        layout.addWidget(self.table, 1)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.count = label('Phone stopped')
        bottom.addWidget(self.count, 1)
        self.end = button('End app', self.end_app)
        self.end.setAutoDefault(False)
        self.end.setEnabled(False)
        bottom.addWidget(self.end)

    def selection(self):
        selected = self.table.selectedItems()
        if selected and not selected[0].isHidden():
            return selected[0].data(0, Qt.UserRole)

    def update_end(self):
        item = self.selection()
        self.end.setEnabled(bool(item and item[2] and self.worker))

    def filter_processes(self):
        query = self.search.text().strip().casefold()
        count = 0
        for i in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(i)
            visible = query in item.text(0).casefold() or query in item.text(1)
            item.setHidden(not visible)
            count += int(visible)
        if not self.worker:
            text = 'Phone stopped'
        elif self.phone.legacy:
            text = 'No process agent'
        elif not self.table.topLevelItemCount():
            text = 'Waiting for Symbian'
        else:
            text = f'{count} processes' if count != 1 else '1 process'
        self.count.setText(text)
        self.update_end()

    def populate(self, processes):
        selected = self.selection()
        scroll = self.table.verticalScrollBar()
        position = scroll.value()
        with QSignalBlocker(self.table):
            self.table.setSortingEnabled(False)
            self.table.clear()
            has_ram = has_cpu = False
            for proc in processes[:1024]:
                if not isinstance(proc, dict):
                    continue
                pid, name = proc.get('pid'), proc.get('name')
                if type(pid) is not int or pid < 0 or not isinstance(name, str):
                    continue
                key = (pid, name, pid > 1 and proc.get('can_end') is True)
                pct = proc.get('cpu_pct')
                has_ram |= number(proc.get('ram_kb'))
                has_cpu |= number(pct)
                item = ProcessItem(self.table, [name, str(pid),
                    f'{pct:.1f}%' if number(pct) else MISSING, size(proc.get('ram_kb'), 'KB'),
                    str(proc['priority']) if type(proc.get('priority')) is int else MISSING])
                item.setData(0, Qt.UserRole, key)
                for column, value in enumerate((pid, pct, proc.get('ram_kb'), proc.get('priority')), 1):
                    item.setData(column, Qt.UserRole, value if number(value) else -1)
                item.setToolTip(0, name)
                if selected == key:
                    self.table.setCurrentItem(item)
            self.table.setColumnHidden(2, not has_cpu)
            self.table.setColumnHidden(3, not has_ram)
            self.table.setSortingEnabled(True)
        self.filter_processes()
        scroll.setValue(position)

    def end_app(self):
        worker, selected = self.worker, self.selection()
        if not worker or not selected or not selected[2]:
            return
        box = QMessageBox(QMessageBox.Question, 'End app', f'End {selected[1]}?',
                          QMessageBox.Yes | QMessageBox.No, self)
        box.setTextFormat(Qt.PlainText)
        box.setDefaultButton(QMessageBox.No)
        if (box.exec() == QMessageBox.Yes and worker is self.worker
                and self.selection() == selected and not worker.stopping):
            self.end.setEnabled(False)
            worker.send('resources-kill', selected[0])

    def select(self, title):
        self.tabs[title].setChecked(True)
        self.stack.setCurrentIndex(list(self.pages).index(title))
        details = title in ('Storage', 'Processes') and not self.phone.legacy
        if details != self.details:
            self.details = details
            if self.worker:
                self.worker.send('resources-processes', details)
            self.populate([])
            for value in self.space.values():
                value.setText(MISSING)

    def bind(self, worker):
        if self.worker is worker:
            return
        self.end_preview()
        old, self.worker = self.worker, worker
        self.timer.stop()
        if old is not None:
            old.resource_sample.disconnect(self.receive)
            old.resource_message.disconnect(self.feedback)
            if not old.stopping:
                old.send('resources-watch', False)
                if self.details:
                    old.send('resources-processes', False)
        self.latest.clear()
        self.last_sample = 0
        self.populate([])
        self.message.clear()
        self.status.setText('Running' if worker else 'Stopped')
        self.status.setProperty('active', bool(worker))
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        for chart in (*self.charts, self.cpu_chart, self.frame_chart, self.rx, self.tx, self.queue):
            chart.samples.clear()
        self.tick()
        if worker:
            worker.resource_sample.connect(self.receive)
            worker.resource_message.connect(self.feedback)
            worker.send('resources-watch', True)
            if self.details:
                worker.send('resources-processes', True)
            self.timer.start()

    def feedback(self, message):
        if self.worker and self.sender() is self.worker:
            self.message.setText(message)

    def receive(self, sample):
        if not self.worker or self.sender() not in (None, self.worker):
            return
        self.last_sample = monotonic()
        self.latest = sample
        if self.details and isinstance(sample.get('processes'), list):
            self.populate(sample['processes'])
            for letter, field in self.space.items():
                key = letter.lower()
                field.setText(self.pair(sample.get(key+'_free_mb'), sample.get(key+'_total_mb')))
        self.render_metrics(sample)

    @staticmethod
    def pair(amount, total):
        if number(amount) and number(total) and amount <= total:
            return size(amount)+' / '+size(total)
        return MISSING

    def render_metrics(self, sample):
        self.resident.setText(size(sample.get('rss_mb')))
        self.engine_ram.setText(self.pair(sample.get('engine_used_mb'), sample.get('engine_total_mb')))
        free, total = sample.get('phone_free_mb'), sample.get('phone_total_mb')
        self.phone_used.setText(self.pair(total-free, total) if number(total) and number(free) else MISSING)
        self.phone_free.setText(size(free))
        self.disk_read.setText(rate(sample.get('read_bps')))
        self.disk_write.setText(rate(sample.get('write_bps')))
        self.cpu_notice.setText(str(sample.get('control_status', '')))
        self.cpu_notice.setVisible(bool(self.cpu_notice.text()))
        cap, priority = sample.get('cpu_limit'), sample.get('priority')
        if number(cap) and priority in ('low', 'normal', 'high'):
            self.effective.setText((f'{cap}%' if cap else 'Unlimited') + ' / ' + priority.title())
        else:
            self.effective.setText(MISSING)

    def tick(self):
        worker = self.worker
        if monotonic() - self.last_sample > 5:
            if self.latest:
                self.latest = {}
                self.populate([])
            for field in self.space.values():
                field.setText(MISSING)
            self.render_metrics({})
        sample = self.latest
        fps = getattr(getattr(self.host, 'face', None), 'fps_value', None) if worker else None
        used, total = sample.get('engine_used_mb'), sample.get('engine_total_mb')
        percent = used*100/total if number(used) and number(total) and total else None
        values = (sample.get('cpu_pct'), fps, sample.get('engine_cpu_pct'), percent)
        for i, chart in enumerate(self.charts):
            value = values[i]
            text = f'{value:.0f}' + (' FPS' if i == 1 else '%') if number(value) else MISSING
            chart.push(value, text)
            if i < 2:
                (self.cpu_chart, self.frame_chart)[i].push(value, text)
        gateway = worker.gateway if worker else None
        network = gateway.stats() if gateway else {}
        link = 'Connected' if network.get('connected') else 'Disconnected' if worker and worker.online else 'Off'
        self.link.setText(link if worker else MISSING)
        self.connections.setText(str(network.get('connections', MISSING)))
        for chart, key in ((self.rx, 'rx_bps'), (self.tx, 'tx_bps')):
            chart.push(network.get(key), rate(network.get(key)))
        self.downloaded.setText(size(network.get('rx_bytes'), 'B'))
        self.uploaded.setText(size(network.get('tx_bytes'), 'B'))
        audio = worker.audio.stats() if worker and worker.audio else {}
        state = 'Muted' if audio.get('volume') == 0 else 'Active' if audio.get('active') else 'Idle'
        self.playback.setText(state if worker else MISSING)
        queued = audio.get('queued_ms')
        self.queue.push(queued, f'{queued} ms' if number(queued) else MISSING)
