"""Non-blocking resource controls and per-session metrics."""

from collections import deque
from math import atan2, degrees, isfinite
from time import monotonic

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QDial,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

import studio_gravity

from . import resources
from .design import button, label, panel

MISSING = "—"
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


def size(value, unit="MB"):
    if not number(value):
        return MISSING
    units = ("B", "KB", "MB", "GB", "TB")
    index = units.index(unit)
    while value >= 1024 and index + 1 < len(units):
        index = index + 1
        value = value / 1024
    if 0 < value < 100:
        formattedValue = f"{value:.1f}"
    else:
        formattedValue = f"{value:.0f}"
    return formattedValue + " " + units[index]


def rate(value):
    if number(value):
        return size(value, "B") + "/s"
    else:
        return MISSING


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
        if number(value):
            self.samples.append(value)
        else:
            self.samples.append(None)
        self.text = text
        self.setAccessibleDescription(text)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        chartBounds = self.rect().adjusted(1, 0, -1, -2)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(chartBounds, Qt.AlignLeft | Qt.AlignTop, self.title)
        chartFont = painter.font()
        chartFont.setBold(True)
        painter.setFont(chartFont)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(chartBounds, Qt.AlignTop | Qt.AlignRight, self.text)
        chartBounds.setTop(painter.fontMetrics().height() + 12)
        painter.setPen(QPen(QColor(145, 140, 130, 65), 1))
        for positionY in (chartBounds.top(), chartBounds.center().y(), chartBounds.bottom()):
            painter.drawLine(chartBounds.left(), positionY, chartBounds.right(), positionY)
        maximum = max([self.ceiling, 1] + [value for value in self.samples if value is not None])
        fill = QLinearGradient(0, chartBounds.top(), 0, chartBounds.bottom())
        tint = QColor(self.color)
        tint.setAlpha(55)
        fill.setColorAt(0, tint)
        tint.setAlpha(5)
        fill.setColorAt(1, tint)
        path = QPainterPath()
        start = None
        for index, value in enumerate([*self.samples, None]):
            if value is not None:
                positionX = (
                    chartBounds.right()
                    - (len(self.samples) - 1 - index) * (chartBounds.width() - 1) / 60
                )
                point = QPointF(
                    positionX, chartBounds.bottom() - value / maximum * (chartBounds.height() - 1)
                )
                if start is None:
                    start = point
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            elif start is not None:
                area = QPainterPath(path)
                area.lineTo(point.x(), chartBounds.bottom())
                area.lineTo(start.x(), chartBounds.bottom())
                painter.fillPath(area, fill)
                painter.setPen(QPen(self.color, 2))
                painter.drawPath(path)
                painter.drawEllipse(point, 1.3, 1.3)
                path = QPainterPath()
                start = None
        painter.end()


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
    return row(layout, name, label(MISSING, "metricValue"), visible)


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
    box = panel("dimension")
    box.setMinimumWidth(width)
    spin.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    line = QHBoxLayout(box)
    line.setContentsMargins(2, 2, 2, 2)
    line.setSpacing(0)
    for sign, step, name in (("−", spin.stepDown, "Decrease"), ("+", spin.stepUp, "Increase")):
        control = button(sign, step)
        control.setAutoRepeat(True)
        control.setAccessibleName(name + " " + title)
        line.addWidget(control)
    line.insertWidget(1, spin, 1)
    box.setFocusProxy(spin)
    return spin, box


def limit(layout, title, minimum, maximum, unit, automatic="Auto"):
    """A distinct uncapped setting followed by all valid limits."""
    spin, box = stepper(title, minimum - 1, maximum, unit, 180)
    spin.setSpecialValueText(automatic)
    line = QHBoxLayout()
    text = label(title)
    text.setBuddy(spin)
    line.addWidget(text)
    line.addStretch()

    def restoreAutomaticLimit():
        return spin.setValue(spin.minimum())

    reset = button(automatic, restoreAutomaticLimit, "subtle")
    reset.setAccessibleName(title + " · " + automatic)
    reset.hide()

    def updateResetVisibility(value):
        return reset.setVisible(value != spin.minimum())

    spin.valueChanged.connect(updateResetVisibility)
    spin.resetButton = reset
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
        self.setAccessibleName("Phone rotation")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(196, 196)

    def point(self, event):
        relativePoint = event.position() - QRectF(self.rect()).center()
        if relativePoint.manhattanLength() > 5:
            self.setValue(round(degrees(atan2(relativePoint.x(), -relativePoint.y()))) % 360)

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
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(QRectF(self.rect()).center())
        if self.hasFocus():
            outlineColor = "#ff4800"
        else:
            outlineColor = "#e6e3df"
        painter.setPen(QPen(QColor(outlineColor), 2))
        painter.drawEllipse(QPointF(), 87, 87)
        for index in range(24):
            if index % 6 == 0:
                tickColor = "#716a62"
            else:
                tickColor = "#d3cec7"
            painter.setPen(QPen(QColor(tickColor), 2))
            if index % 6 == 0:
                painter.drawLine(0, -85, 0, (-76))
            else:
                painter.drawLine(0, -85, 0, (-81))
            painter.rotate(15)
        painter.rotate(self.value())
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ff4800"))
        painter.drawEllipse(QPointF(0, -87), 7, 7)
        painter.setBrush(QColor("#34312e"))
        painter.drawRoundedRect(QRectF(-25, -49, 50, 98), 8, 8)
        painter.setBrush(QColor("#fff2ea"))
        painter.drawRoundedRect(QRectF(-21, -37, 42, 69), 3, 3)
        painter.setPen(QPen(QColor("#ff4800"), 3, Qt.SolidLine, Qt.RoundCap))
        painter.drawLine(-6, -43, 6, -43)
        painter.setPen(QPen(QColor("#fff2ea"), 2))
        painter.drawEllipse(QPointF(0, 40), 3, 3)
        painter.end()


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
        self.lastSample = 0
        self.details = False
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)
        from .design import themeCss

        self.setStyleSheet(themeCss(STYLE))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = panel("resourceHead")
        top = QHBoxLayout(head)
        top.setContentsMargins(20, 15, 20, 15)
        top.addWidget(label(phone.displayName, "title"))
        self.status = label("Stopped", "resourceStatus")
        top.addWidget(self.status)
        top.addStretch()
        self.profile = QComboBox()
        self.profile.setAccessibleName("Performance profile")
        self.profile.addItems(["Original", "Performance", "Custom"])
        self.profile.setMinimumWidth(156)
        top.addWidget(self.profile)
        layout.addWidget(head)
        body = QHBoxLayout()
        body.setSpacing(0)
        layout.addLayout(body, 1)
        nav = panel("resourceNav")
        side = QVBoxLayout(nav)
        side.setContentsMargins(10, 12, 10, 12)
        side.setSpacing(4)
        body.addWidget(nav)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.tabs = {}
        self.pages = {}
        self.group = QButtonGroup(self)
        for title in (
            "Overview",
            "CPU",
            "RAM",
            "Graphics",
            "Sensors",
            "Storage",
            "Processes",
            "Network",
            "Audio",
            "Diagnostics",
        ):
            if title == "Sensors" and not resources.hasAccelerometer(phone):
                continue

            def selectResourceTab(checked=False, tabTitle=title):
                return self.select(tabTitle)

            tab = button(title, selectResourceTab)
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
        self.message = label("", "saved")
        self.message.setWordWrap(True)
        self.buildCharts()
        self.buildSettings()
        if "Sensors" in self.pages:
            self.buildSensors()
        self.buildProcesses()
        if phone.legacy or not phone.engine:
            self.tabs["Processes"].hide()
        self.profile.currentTextChanged.connect(self.chooseProfile)
        self.setSettings(settings)
        self.cpuNotice.hide()
        if getattr(host, "worker", None):
            self.select("Overview")
        else:
            self.select("CPU")

    def buildCharts(self):
        overview = self.pages["Overview"]
        grid = QGridLayout()
        grid.setHorizontalSpacing(26)
        grid.setVerticalSpacing(20)
        overview.addLayout(grid, 1)
        self.charts = []
        for index, (name, color, high) in enumerate(
            (
                ("Phone CPU", "#e45017", 100),
                ("Display", "#267d71", 60),
                ("Engine CPU", "#6358a6", 100),
                ("Engine RAM", "#3479ac", 100),
            )
        ):
            chart = Trend(name, color, high)
            grid.addWidget(chart, index // 2, index % 2)
            self.charts.append(chart)
        overview.addWidget(label("LAST 60 SECONDS", "kicker"))
        overview.addWidget(panel("rule"))
        self.resident = metric(overview, "Phone process memory")
        self.engineRam = metric(overview, "Engine memory in use")
        agent = bool(self.phone.engine and not self.phone.legacy)
        self.phoneUsed = metric(self.pages["RAM"], "Symbian RAM used / total", agent)
        self.phoneFree = metric(self.pages["RAM"], "Symbian RAM free", agent)
        disk = self.pages["Storage"]
        throughput = QHBoxLayout()
        disk.addLayout(throughput)
        self.diskRead = metric(throughput, "Read")
        throughput.addSpacing(20)
        self.diskWrite = metric(throughput, "Write")
        self.space = {}
        for letter in ("C", "E"):
            self.space[letter] = metric(disk, letter + " free / total", agent)
        net = self.pages["Network"]
        self.link = metric(net, "Virtual SIM")
        self.connections = metric(net, "TCP connections")
        net.addWidget(panel("rule"))
        self.receiveChart = Trend("Download", "#267d71")
        self.sendChart = Trend("Upload", "#e45017")
        net.addWidget(self.receiveChart, 1)
        net.addWidget(self.sendChart, 1)
        self.downloaded = metric(net, "Received")
        self.uploaded = metric(net, "Sent")
        diagnostics = self.pages["Diagnostics"]
        self.log = QPlainTextEdit()
        self.log.setObjectName("files")
        self.log.setReadOnly(True)
        diagnostics.addWidget(self.log, 1)
        if hasattr(self.host, "activity"):
            self.log.setDocument(self.host.activity.log.document())
            diagnostics.addWidget(
                button("Open activity log", self.host.showActivity), 0, Qt.AlignRight
            )

    def buildSettings(self):
        cpu = self.pages["CPU"]
        self.cpuChart = Trend("Phone CPU", "#e45017", 100)
        self.cpuChart.setToolTip("CPU time used by this phone process. One full core is 100%.")
        self.charts[0].setToolTip(self.cpuChart.toolTip())
        cpu.addWidget(self.cpuChart, 1)
        self.effective = metric(cpu, "Active limit / priority")
        cpu.addWidget(panel("rule"))
        self.cpu = limit(cpu, "CPU limit · one core", 10, 100, "%", "Unlimited")
        self.priority = choice(
            cpu, "Priority", [("Low", "low"), ("Normal", "normal"), ("High", "high")]
        )
        self.cpuNotice = label("", "saved")
        self.cpuNotice.setWordWrap(True)
        cpu.addWidget(self.cpuNotice)
        graphics = self.pages["Graphics"]
        self.frameChart = Trend("Display", "#267d71", 60)
        graphics.addWidget(self.frameChart, 1)
        self.fps = limit(graphics, "Display limit", 10, 60, " FPS")
        self.renderer = choice(
            graphics, "Renderer", [("Auto", "auto"), ("Host", "host"), ("Software", "soft")]
        )
        self.renderer.setToolTip("Takes effect on the next phone start.")
        if self.phone.boardCode != "RM-320":
            self.renderer.clear()
            if self.phone.boardCode == "RM-807":
                self.renderer.addItem("Host", "auto")
            else:
                self.renderer.addItem("Software", "auto")
            self.renderer.setEnabled(False)
        self.controls = {
            "cpu": self.cpu,
            "priority": self.priority,
            "fps": self.fps,
            "graphics": self.renderer,
        }
        if self.phone.boardCode == "RM-807":
            self.controls["msaa"] = choice(
                graphics, "OpenVG anti-aliasing", [("Off", 0), ("2x", 2), ("4x", 4)]
            )
            self.controls["filter"] = choice(
                graphics,
                "OpenVG filter",
                [("Auto", "auto"), ("Nearest", "nearest"), ("Linear", "linear")],
            )
        audio = self.pages["Audio"]
        self.playback = metric(audio, "Audio output")
        self.queue = Trend("Queued audio", "#6358a6", 100)
        audio.addWidget(self.queue, 1)
        audio.addWidget(panel("rule"))
        line = QHBoxLayout()
        audio.addLayout(line)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setAccessibleName("Volume")
        self.volumeText = label("", "metricValue")
        self.volumeText.setMinimumWidth(45)
        self.volumeText.setAlignment(Qt.AlignRight)
        line.addWidget(label("Volume"))
        line.addWidget(self.volume, 1)
        line.addWidget(self.volumeText)

        def updateVolumeLabel(value):
            return self.volumeText.setText(f"{value}%")

        self.volume.valueChanged.connect(updateVolumeLabel)
        self.controls["buffer_ms"] = choice(
            audio, "Output buffer", [(f"{duration} ms", duration) for duration in resources.BUFFERS]
        )
        for control in self.controls.values():
            if isinstance(control, QSpinBox):
                signal = control.valueChanged
            else:
                signal = control.currentIndexChanged
            signal.connect(self.customize)

    def customize(self):
        self.profile.setCurrentText("Custom")

    def buildSensors(self):
        page = self.pages["Sensors"]
        self.lastPreview = None
        self.previewTimer = QTimer(self)
        self.previewTimer.setSingleShot(True)
        self.previewTimer.setInterval(100)
        self.previewTimer.timeout.connect(self.previewGravity)
        self.accelerometer = choice(
            page, "Accelerometer", [("Follow phone", "auto"), ("Manual", "manual"), ("Off", "off")]
        )
        self.manual = QWidget()
        page.addWidget(self.manual)
        page.addStretch()
        layout = QVBoxLayout(self.manual)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(18)
        layout.addWidget(panel("rule"))
        line = QHBoxLayout()
        layout.addLayout(line)
        self.dial = AngleDial()
        line.addWidget(self.dial)
        line.addSpacing(26)
        fields = QVBoxLayout()
        line.addLayout(fields, 1)
        self.angle, angleBox = stepper("Rotation", 0, 359, "°", 122)
        self.angle.setWrapping(True)
        row(fields, "Rotation", angleBox)
        self.tilt, tiltBox = stepper("Tilt", -90, 90, "°", 122)
        row(fields, "Tilt", tiltBox)
        self.tiltSlider = QSlider(Qt.Horizontal)
        self.tiltSlider.setRange(-90, 90)
        self.tiltSlider.setAccessibleName("Phone tilt")
        fields.addWidget(self.tiltSlider)
        labels = QHBoxLayout()
        labels.addWidget(label("Face down"))
        labels.addStretch()
        labels.addWidget(label("Face up"))
        fields.addLayout(labels)
        layout.addWidget(panel("rule"))
        self.gravity = metric(layout, "Gravity")
        for field, slider in ((self.angle, self.dial), (self.tilt, self.tiltSlider)):
            slider.valueChanged.connect(field.setValue)
            field.valueChanged.connect(slider.setValue)
            field.valueChanged.connect(self.updateGravity)
            field.valueChanged.connect(self.queuePreview)
        self.updateGravity()
        self.manual.hide()

        def updateManualControls():
            return self.manual.setVisible(self.accelerometer.currentData() == "manual")

        self.accelerometer.currentIndexChanged.connect(updateManualControls)
        self.accelerometer.currentIndexChanged.connect(self.queuePreview)

    def sensorValues(self):
        return dict(
            accelerometer=self.accelerometer.currentData(),
            angle=self.angle.value(),
            tilt=self.tilt.value(),
        )

    def queuePreview(self):
        if self.worker and not self.worker.stopping and not self.previewTimer.isActive():
            # Sample continuous drags without waiting for the user to let go.
            self.previewTimer.start()
            if self.message.text() == "Settings saved":
                self.message.clear()

    def previewGravity(self):
        if not self.worker or self.worker.stopping:
            return
        values = self.sensorValues()
        committed = {key: self.worker.controls[key] for key in resources.SENSOR_DEFAULTS}
        if values != (self.lastPreview or committed):
            self.worker.send("gravity-preview", values)
            if values != committed:
                self.lastPreview = values
            else:
                self.lastPreview = None

    def endPreview(self, applying=None):
        if "Sensors" not in self.pages:
            return
        self.previewTimer.stop()
        # Recheck the LCD on explicit Apply even if only Symbian's own
        # Rotate screen setting has changed since the previous apply.
        reapply = applying is not None and self.tabs["Sensors"].isChecked()
        if (self.lastPreview or reapply) and self.worker and not self.worker.stopping:
            saved = {key: self.worker.controls[key] for key in resources.SENSOR_DEFAULTS}
            # Apply sends a new configuration unless the controls are back at
            # their saved values. In that case explicitly undo the last preview.
            if applying is None or resources.runtime(applying) == resources.runtime(
                self.worker.controls
            ):
                self.worker.send("gravity-preview", saved)
        self.lastPreview = None

    def updateGravity(self):
        values = studio_gravity.vector(self.angle.value(), self.tilt.value())
        self.gravity.setText(
            "      ".join(f"{axis}  {value / 1000:.3f} g" for axis, value in zip("XYZ", values))
        )

    def chooseProfile(self, name):
        if name != "Custom":
            self.applyValues(resources.preset(self.phone, name))

    def applyValues(self, data):
        for key, control in self.controls.items():
            with QSignalBlocker(control):
                if isinstance(control, QSpinBox):
                    control.setValue(data[key] or control.minimum())
                    control.resetButton.setVisible(bool(data[key]))
                else:
                    control.setCurrentIndex(control.findData(data[key]))

    def setSettings(self, data):
        self.profile.setCurrentText(data["profile"])
        self.applyValues(data)
        self.volume.setValue(data["volume"])
        self.volumeText.setText(f"{data['volume']}%")
        if "Sensors" in self.pages:
            self.accelerometer.setCurrentIndex(self.accelerometer.findData(data["accelerometer"]))
            self.angle.setValue(data["angle"])
            self.tilt.setValue(data["tilt"])

    def settings(self):
        data = dict(volume=self.volume.value())
        if "Sensors" in self.pages:
            self.angle.interpretText()
            self.tilt.interpretText()
            data.update(self.sensorValues())
        for key, control in self.controls.items():
            if isinstance(control, QSpinBox):
                control.interpretText()
                if control.value() == control.minimum():
                    data[key] = 0
                else:
                    data[key] = control.value()
            else:
                data[key] = control.currentData()
        data["profile"] = self.profile.currentText()
        return resources.normalize(self.phone, data)

    def buildProcesses(self):
        layout = self.pages["Processes"]
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a process or PID")
        self.search.textChanged.connect(self.filterProcesses)
        layout.addWidget(self.search)
        self.table = QTreeWidget()
        self.table.setObjectName("processTable")
        self.table.setHeaderLabels(["Process", "PID", "CPU", "RAM", "Priority"])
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
        for index in range(1, 5):
            head.setSectionResizeMode(index, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.updateEnd)
        layout.addWidget(self.table, 1)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.count = label("Phone stopped")
        bottom.addWidget(self.count, 1)
        self.end = button("End app", self.endApp)
        self.end.setAutoDefault(False)
        self.end.setEnabled(False)
        bottom.addWidget(self.end)

    def selection(self):
        selected = self.table.selectedItems()
        if selected and not selected[0].isHidden():
            return selected[0].data(0, Qt.UserRole)

    def updateEnd(self):
        item = self.selection()
        self.end.setEnabled(bool(item and item[2] and self.worker))

    def filterProcesses(self):
        query = self.search.text().strip().casefold()
        count = 0
        for index in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(index)
            visible = query in item.text(0).casefold() or query in item.text(1)
            item.setHidden(not visible)
            count = count + int(visible)
        if not self.worker:
            text = "Phone stopped"
        elif self.phone.legacy:
            text = "No process agent"
        elif not self.table.topLevelItemCount():
            text = "Waiting for Symbian"
        else:
            if count != 1:
                text = f"{count} processes"
            else:
                text = "1 process"
        self.count.setText(text)
        self.updateEnd()

    def populate(self, processes):
        selected = self.selection()
        scroll = self.table.verticalScrollBar()
        position = scroll.value()
        with QSignalBlocker(self.table):
            self.table.setSortingEnabled(False)
            self.table.clear()
            hasRam = hasCpu = False
            for proc in processes[:1024]:
                if not isinstance(proc, dict):
                    continue
                pid, name = proc.get("pid"), proc.get("name")
                if type(pid) is not int or pid < 0 or not isinstance(name, str):
                    continue
                key = (pid, name, pid > 1 and proc.get("can_end") is True)
                percentage = proc.get("cpu_pct")
                hasRam = hasRam | number(proc.get("ram_kb"))
                hasCpu = hasCpu | number(percentage)
                if number(percentage):
                    cpuLabel = f"{percentage:.1f}%"
                else:
                    cpuLabel = MISSING
                if type(proc.get("priority")) is int:
                    priorityLabel = str(proc["priority"])
                else:
                    priorityLabel = MISSING
                item = ProcessItem(
                    self.table,
                    [
                        name,
                        str(pid),
                        cpuLabel,
                        size(proc.get("ram_kb"), "KB"),
                        priorityLabel,
                    ],
                )
                item.setData(0, Qt.UserRole, key)
                for column, value in enumerate(
                    (pid, percentage, proc.get("ram_kb"), proc.get("priority")), 1
                ):
                    if number(value):
                        item.setData(column, Qt.UserRole, value)
                    else:
                        item.setData(column, Qt.UserRole, (-1))
                item.setToolTip(0, name)
                if selected == key:
                    self.table.setCurrentItem(item)
            self.table.setColumnHidden(2, not hasCpu)
            self.table.setColumnHidden(3, not hasRam)
            self.table.setSortingEnabled(True)
        self.filterProcesses()
        scroll.setValue(position)

    def endApp(self):
        worker, selected = self.worker, self.selection()
        if not worker or not selected or not selected[2]:
            return
        box = QMessageBox(
            QMessageBox.Question,
            "End app",
            f"End {selected[1]}?",
            QMessageBox.Yes | QMessageBox.No,
            self,
        )
        box.setTextFormat(Qt.PlainText)
        box.setDefaultButton(QMessageBox.No)
        if (
            box.exec() == QMessageBox.Yes
            and worker is self.worker
            and self.selection() == selected
            and not worker.stopping
        ):
            self.end.setEnabled(False)
            worker.send("resources-kill", selected[0])

    def select(self, title):
        self.tabs[title].setChecked(True)
        self.stack.setCurrentIndex(list(self.pages).index(title))
        details = title in ("Storage", "Processes") and not self.phone.legacy
        if details != self.details:
            self.details = details
            if self.worker:
                self.worker.send("resources-processes", details)
            self.populate([])
            for value in self.space.values():
                value.setText(MISSING)

    def bind(self, worker):
        if self.worker is worker:
            return
        self.endPreview()
        old, self.worker = self.worker, worker
        self.timer.stop()
        if old is not None:
            old.resourceSample.disconnect(self.receive)
            old.resourceMessage.disconnect(self.feedback)
            if not old.stopping:
                old.send("resources-watch", False)
                if self.details:
                    old.send("resources-processes", False)
        self.latest.clear()
        self.lastSample = 0
        self.populate([])
        self.message.clear()
        if worker:
            self.status.setText("Running")
        else:
            self.status.setText("Stopped")
        self.status.setProperty("active", bool(worker))
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        for chart in (
            *self.charts,
            self.cpuChart,
            self.frameChart,
            self.receiveChart,
            self.sendChart,
            self.queue,
        ):
            chart.samples.clear()
        self.tick()
        if worker:
            worker.resourceSample.connect(self.receive)
            worker.resourceMessage.connect(self.feedback)
            worker.send("resources-watch", True)
            if self.details:
                worker.send("resources-processes", True)
            self.timer.start()

    def feedback(self, message):
        if self.worker and self.sender() is self.worker:
            self.message.setText(message)

    def receive(self, sample):
        if not self.worker or self.sender() not in (None, self.worker):
            return
        self.lastSample = monotonic()
        self.latest = sample
        if self.details and isinstance(sample.get("processes"), list):
            self.populate(sample["processes"])
            for letter, field in self.space.items():
                key = letter.lower()
                field.setText(
                    self.pair(sample.get(key + "_free_mb"), sample.get(key + "_total_mb"))
                )
        self.renderMetrics(sample)

    @staticmethod
    def pair(amount, total):
        if number(amount) and number(total) and amount <= total:
            return size(amount) + " / " + size(total)
        return MISSING

    def renderMetrics(self, sample):
        self.resident.setText(size(sample.get("rss_mb")))
        self.engineRam.setText(
            self.pair(sample.get("engine_used_mb"), sample.get("engine_total_mb"))
        )
        free, total = sample.get("phone_free_mb"), sample.get("phone_total_mb")
        if number(total) and number(free):
            self.phoneUsed.setText(self.pair(total - free, total))
        else:
            self.phoneUsed.setText(MISSING)
        self.phoneFree.setText(size(free))
        self.diskRead.setText(rate(sample.get("read_bps")))
        self.diskWrite.setText(rate(sample.get("write_bps")))
        self.cpuNotice.setText(str(sample.get("control_status", "")))
        self.cpuNotice.setVisible(bool(self.cpuNotice.text()))
        cap, priority = sample.get("cpu_limit"), sample.get("priority")
        if number(cap) and priority in ("low", "normal", "high"):
            if cap:
                limitLabel = f"{cap}%"
            else:
                limitLabel = "Unlimited"
            self.effective.setText(limitLabel + " / " + priority.title())
        else:
            self.effective.setText(MISSING)

    def tick(self):
        worker = self.worker
        if monotonic() - self.lastSample > 5:
            if self.latest:
                self.latest = {}
                self.populate([])
            for field in self.space.values():
                field.setText(MISSING)
            self.renderMetrics({})
        sample = self.latest
        if worker:
            fps = getattr(getattr(self.host, "face", None), "fpsValue", None)
        else:
            fps = None
        used, total = sample.get("engine_used_mb"), sample.get("engine_total_mb")
        if number(used) and number(total) and total:
            percent = used * 100 / total
        else:
            percent = None
        values = (sample.get("cpu_pct"), fps, sample.get("engine_cpu_pct"), percent)
        for index, chart in enumerate(self.charts):
            value = values[index]
            if number(value):
                if index == 1:
                    text = f"{value:.0f}" + " FPS"
                else:
                    text = f"{value:.0f}" + "%"
            else:
                text = MISSING
            chart.push(value, text)
            if index < 2:
                (self.cpuChart, self.frameChart)[index].push(value, text)
        if worker:
            gateway = worker.gateway
        else:
            gateway = None
        if gateway:
            network = gateway.stats()
        else:
            network = {}
        if network.get("connected"):
            link = "Connected"
        elif worker and worker.online:
            link = "Disconnected"
        else:
            link = "Off"
        if worker:
            self.link.setText(link)
        else:
            self.link.setText(MISSING)
        self.connections.setText(str(network.get("connections", MISSING)))
        for chart, key in ((self.receiveChart, "rx_bps"), (self.sendChart, "tx_bps")):
            chart.push(network.get(key), rate(network.get(key)))
        self.downloaded.setText(size(network.get("rx_bytes"), "B"))
        self.uploaded.setText(size(network.get("tx_bytes"), "B"))
        if worker and worker.audio:
            audio = worker.audio.stats()
        else:
            audio = {}
        if audio.get("volume") == 0:
            state = "Muted"
        elif audio.get("active"):
            state = "Active"
        else:
            state = "Idle"
        if worker:
            self.playback.setText(state)
        else:
            self.playback.setText(MISSING)
        queued = audio.get("queued_ms")
        if number(queued):
            self.queue.push(queued, f"{queued} ms")
        else:
            self.queue.push(queued, MISSING)
