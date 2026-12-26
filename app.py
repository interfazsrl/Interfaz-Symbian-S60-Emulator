"""Interfaz Symbian S60 Emulator for Windows. The emulated phone has its own persistent drives."""

import logging
import sys
import time
import weakref
from pathlib import Path

from PySide6.QtCore import QEvent, QLocale, QLockFile, QSettings, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import (
    QDesktopServices,
    QIcon,
    QImage,
    QTransform,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
)

import machine
from guest.legacy_network import LEGACY_NETWORK_MODELS
from studio import __version__, devices, early_import, rom_library
from studio.activity_log import ActivityLog
from studio.canvas import Face
from studio.design import PhoneItem, applyStyle, button, icon, label, panel
from studio.devices import DATA, PHONES
from studio.editor import Editor
from studio.keymap import FLIP_KEYS, qcode
from studio.library import VIEWS
from studio.operator_dialog import OperatorDialog, operatorName
from studio.phone_menu import PhoneMenu, menuIcon
from studio.profiles import ProfileDialog, loadProfiles
from studio.runner import Runner, poweroff
from studio.skins import KEYS
from studio.thumbnails import SkinThumbnails
from studio.variants import active as activeFirmware
from studio.workspace import Workspace

HOST = {
    Qt.Key_F1: "fn",
    Qt.Key_Up: "up",
    Qt.Key_Down: "down",
    Qt.Key_Left: "left",
    Qt.Key_Right: "right",
    Qt.Key_F13: "media-open",
    Qt.Key_F14: "media-close",
    Qt.Key_F15: "f15",
    Qt.Key_F16: "f16",
    Qt.Key_F20: "multimedia",
    Qt.Key_F21: "gallery",
    Qt.Key_MediaPlay: "play",
    Qt.Key_MediaPause: "play",
    Qt.Key_MediaTogglePlayPause: "play",
    Qt.Key_MediaStop: "stop",
    Qt.Key_MediaNext: "next",
    Qt.Key_MediaPrevious: "prev",
    Qt.Key_VolumeUp: "f11",
    Qt.Key_VolumeDown: "f12",
    Qt.Key_CameraFocus: "f15",
    Qt.Key_Camera: "f16",
    Qt.Key_Return: "f6",
    Qt.Key_Enter: "f6",
    Qt.Key_Backspace: "backspace",
    Qt.Key_Space: "spc",
    Qt.Key_Asterisk: "f9",
    Qt.Key_NumberSign: "f10",
    **{getattr(Qt, "Key_F" + str(character)): "f" + str(character) for character in range(2, 13)},
    **{ord(character): character.lower() for character in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"},
}

E72_HOST = {
    Qt.Key_Shift: "shift",
    Qt.Key_Comma: "comma",
    Qt.Key_Period: "dot",
    Qt.Key_Question: "question",
    Qt.Key_Apostrophe: "apostrophe",
    Qt.Key_At: "at",
    Qt.Key_Exclam: "exclamation",
    Qt.Key_F14: "sym",
}
ARROWS = ("up", "right", "down", "left")
N93_VIEWS = {Qt.Key_F13: "Landscape", Qt.Key_F14: "Open", Qt.Key_F17: "Camera 90"}
N93_ANGLES = {"Landscape": 90, "Camera 90": -90}


class Studio(QMainWindow):
    # A companion has no Qt parent. Keep it alive if the first window closes.
    openCompanions = set()
    windows = weakref.WeakSet()

    def __init__(self, profileError=None, *, auxiliary=False):
        super().__init__()
        self.auxiliary = auxiliary
        self.setWindowTitle(f"Interfaz Symbian S60 Emulator v{__version__}")
        self.setWindowIcon(QIcon(icon()))
        self.profileError = profileError
        self.worker = None
        self.closing = False
        self.used = False
        self.editing = False
        self.problem = None
        self.last = ""
        self.liveReady = False
        self.sendingPackage = False
        self.flipFrame = None
        self.cameraWindow = None
        self.btWindow = None
        self.resourceWindow = None
        self.recorderWindow = None
        self.activity = ActivityLog(self)
        self.companion = None
        self.cameraIdle = QTimer(self)
        self.cameraIdle.setSingleShot(True)
        self.cameraIdle.setInterval(2000)
        self.cameraIdle.timeout.connect(self.viewfinderClosed)
        self.cameraRequested = False

        self.createSplitView()
        self.createPhoneSidebar()
        workspaceLayout = self.createWorkspaceLayout()
        displayArea = self.createDeviceHeader(workspaceLayout)
        self.createPhoneDisplay(workspaceLayout, displayArea)
        self.createStatusBar(workspaceLayout)
        self.workspace = Workspace(self, HOST, E72_HOST, N93_VIEWS)
        self.list.currentRowChanged.connect(self.choose)
        self.list.setCurrentRow(self.workspace.initialRow())
        self.windows.add(self)
        size = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1170, size.width() - 28), min(926, size.height() - 67))
        self.setMinimumSize(877, 582)

    def createSplitView(self):
        base = panel("main")
        self.setCentralWidget(base)
        root = QVBoxLayout(base)
        root.setSpacing(0)
        root.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("phonePanels")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        root.addWidget(self.splitter, 1)

    def createPhoneSidebar(self):
        side = panel("side")
        side.setMinimumWidth(206)
        self.splitter.addWidget(side)
        self.side = side
        self.fpsTimer = QTimer(self)
        self.fpsTimer.setInterval(1000)

        def refreshFrameRate():
            return self.face.updateFps(time.monotonic())

        self.fpsTimer.timeout.connect(refreshFrameRate)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        mainLayout = QVBoxLayout()
        mainLayout.setContentsMargins(12, 21, 12, 12)
        mainLayout.setSpacing(12)
        column.addLayout(mainLayout, 1)
        self.addBrandHeader(mainLayout)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a model or code")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        mainLayout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(PhoneItem(self.list))
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for phone in PHONES:
            self.list.addItem(phone.title)
        mainLayout.addWidget(self.list, 1)
        self.add = button("Add profile", self.addProfile)
        self.add.setFocusPolicy(Qt.StrongFocus)
        self.sideFooter = panel("bottom")
        actions = QHBoxLayout(self.sideFooter)
        actions.setContentsMargins(12, 12, 12, 12)
        actions.addWidget(self.add)
        column.addWidget(self.sideFooter)

    def addBrandHeader(self, mainLayout):
        brand = QHBoxLayout()
        brand.setContentsMargins(6, 0, 0, 0)
        brand.setSpacing(10)
        mark = label("")
        pixelRatio = mark.devicePixelRatioF()
        size = round(44 * pixelRatio)
        badge = icon().scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        badge.setDevicePixelRatio(pixelRatio)
        mark.setPixmap(badge)
        brand.addWidget(mark)
        brandText = QVBoxLayout()
        brandText.setSpacing(0)
        wordmark = QHBoxLayout()
        wordmark.setSpacing(6)
        wordmark.addWidget(label("Interfaz", "brand"), 0, Qt.AlignBaseline)
        wordmark.addWidget(label(f"v{__version__}", "version"), 0, Qt.AlignBaseline)
        wordmark.addStretch()
        brandText.addLayout(wordmark)
        brandText.addWidget(label("Symbian S60 Emulator", "small"))
        brand.addLayout(brandText)
        brand.addStretch()
        mainLayout.addLayout(brand)
        mainLayout.addSpacing(9)

    def createWorkspaceLayout(self):
        mainPanel = panel("workspace")
        self.splitter.addWidget(mainPanel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.layoutSettings = QSettings(str(devices.DATA / "layout.ini"), QSettings.IniFormat)
        try:
            width = int(self.layoutSettings.value("sidebarWidth", 224))
        except (ValueError, TypeError):
            width = 224
        self.splitter.setSizes([max(206, min(4096, width)), 1000])
        self.splitter.splitterMoved.connect(self.sidebarResized)
        self.divider = self.splitter.handle(1)
        self.divider.setToolTip("Drag to resize the phone list. Double-click to reset.")
        body = QVBoxLayout(mainPanel)
        body.setSpacing(0)
        body.setContentsMargins(0, 0, 0, 0)
        return body

    def createDeviceHeader(self, body):
        top = self.header = panel("top")
        bar = QHBoxLayout(top)
        bar.setContentsMargins(16, 21, 21, 21)
        bar.setSpacing(12)
        headerLayout = QVBoxLayout()
        headerLayout.setSpacing(0)
        self.title = label("", "title")
        self.detail = label("")
        headerLayout.addWidget(self.title)
        headerLayout.addWidget(self.detail)
        bar.addLayout(headerLayout, 1)
        self.menuButton = QPushButton()
        self.menuButton.setAccessibleName("Device menu")
        self.menuButton.setToolTip("Device menu")
        self.menuButton.setObjectName("menuButton")
        self.menuButton.setCursor(Qt.PointingHandCursor)
        self.menuButton.setIcon(menuIcon())
        self.menuButton.setIconSize(QSize(20, 20))
        self.menuButton.setFixedSize(38, 34)
        self.menuButton.setStyleSheet(
            "QPushButton {padding:0px;} QPushButton::menu-indicator {image:none;width:0px;}"
        )
        bar.insertWidget(0, self.menuButton)
        area = panel("displayArea")
        self.createDeviceMenu(area)
        self.start = button("Start", self.activate, "primary")
        self.start.setMinimumWidth(94)
        self.cameraStop = button("Stop camera", self.stopCamera, "primary")
        self.cameraStop.setToolTip("Stop the host camera")
        self.cameraStop.hide()
        bar.addWidget(self.cameraStop)
        bar.addWidget(self.start)
        body.addWidget(top)
        return area

    def createDeviceMenu(self, area):
        self.menu = PhoneMenu(self.menuButton, area)
        self.ram = self.menu.addAction("Resources", self.memoryDialog)
        self.rom = self.menu.addAction("Import ROM", self.importRom)
        self.romFolder = self.menu.addAction("Open ROM folder", self.openRomFolder)
        self.deletePhone = self.menu.addAction("Delete virtual phone", self.deleteVirtualPhone)
        self.package = self.menu.addAction("Install package", self.installDialog)
        self.explorer = self.menu.addAction("File explorer", self.openFiles)
        self.ringtones = self.menu.addAction("Ringtones", self.openRingtones)
        self.skin = self.menu.addAction("Skin")
        self.skin.setCheckable(True)
        self.skin.toggled.connect(self.toggle)
        self.camera = self.menu.addAction("Host camera", self.cameraDialog)
        self.autoCamera = self.menu.addAction("Automatic camera access")
        self.autoCamera.setCheckable(True)
        self.autoCamera.setChecked(self.layoutSettings.value("autoCamera", True, type=bool))
        self.autoCamera.setToolTip(
            "Use the selected webcam while a Symbian app requests live video."
        )
        self.autoCamera.toggled.connect(self.cameraPolicy)
        self.internet = self.menu.addAction("Internet (virtual SIM)")
        self.internet.setCheckable(True)
        self.internet.toggled.connect(self.setInternet)
        self.operatorAction = self.menu.addAction("Operator...", self.editOperator)
        self.bluetooth = self.menu.addAction("Bluetooth")
        self.bluetooth.setCheckable(True)
        self.bluetooth.toggled.connect(self.setBluetooth)
        self.btFiles = self.menu.addAction("Bluetooth files...", self.bluetoothDialog)
        self.screenLock = self.menu.addAction("Lock / Unlock", self.toggleScreenLock)
        self.screenLock.setShortcut("Ctrl+L")
        self.screenLock.setAutoRepeat(False)
        self.addAction(self.screenLock)

        def rotationAction(title, shortcut, step):

            def applyRotation():
                return self.rotatePhone(step)

            action = self.menu.addAction(title, applyRotation)
            action.setShortcut(shortcut)
            action.setAutoRepeat(False)
            self.addAction(action)
            return action

        self.rotateRight = rotationAction("Rotate right", "Ctrl+R", 1)
        self.rotateLeft = rotationAction("Rotate left", "Ctrl+Shift+R", -1)
        self.resetRotation = rotationAction("Reset rotation", "Ctrl+0", 0)
        fit = self.menu.addAction("Fit to window", self.faceFit)

        def editKeyboardMapping():
            return self.workspace.shortcuts(edit=True)

        keymap = self.menu.addAction("Keyboard mapping", editKeyboardMapping)
        self.logAction = self.menu.addAction("Activity log", self.showActivity)

        def openGameProfiler():
            return self.workspace.tool("profiler")

        self.profiler = self.menu.addAction("Game Profiler", openGameProfiler)
        self.recorderAction = self.menu.addAction("Session Recorder", self.openRecorder)

        def openLiveDebugger():
            return self.workspace.tool("debugger")

        self.debugger = self.menu.addAction("Live Debugger", openLiveDebugger)

        def openNetworkInspector():
            return self.workspace.tool("inspector")

        self.inspector = self.menu.addAction("Network Inspector", openNetworkInspector)

        def openOfflineRomPatches():
            return self.workspace.tool("rompatcher")

        self.romPatches = self.menu.addAction("Offline ROM patches", openOfflineRomPatches)
        for section in (
            (self.rom,),
            (
                "Files",
                self.explorer,
                self.ringtones,
                self.package,
                self.romFolder,
                self.deletePhone,
            ),
            (self.ram,),
            (
                "Controls",
                self.rotateRight,
                self.rotateLeft,
                self.resetRotation,
                fit,
                self.screenLock,
                keymap,
            ),
            (self.skin,),
            (
                "Hardware",
                self.internet,
                self.operatorAction,
                self.bluetooth,
                self.btFiles,
                self.camera,
                self.autoCamera,
            ),
            (self.profiler,),
            (self.recorderAction,),
            ("Developer Options", self.debugger, self.inspector, self.logAction, self.romPatches),
        ):
            self.menu.section(*section)

    def createPhoneDisplay(self, body, area):
        content = QHBoxLayout(area)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        body.addWidget(area, 1)
        self.face = Face()
        content.addWidget(self.face, 1)
        self.divider.installEventFilter(self)
        self.editor = Editor(self.face, self.report)
        self.editor.hide()
        content.addWidget(self.editor)

        def finishSkinEditing():
            return self.skin.setChecked(False)

        self.editor.doneRequested.connect(finishSkinEditing)
        self.thumbnails = SkinThumbnails(self.list, self.editor)
        self.face.installEventFilter(self)
        self.face.key.connect(self.key)
        self.face.touch.connect(self.touch)
        self.face.hint.connect(self.report)

    def createStatusBar(self, body):
        bottom = panel("bottom")
        foot = QHBoxLayout(bottom)
        foot.setContentsMargins(12, 12, 12, 12)
        foot.setSpacing(12)
        self.info = label("")
        self.info.setWordWrap(True)
        self.info.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.view = QComboBox()
        self.view.setMinimumWidth(94)
        self.view.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        height = max(36, self.add.sizeHint().height(), self.view.sizeHint().height())
        self.add.setFixedHeight(height)
        self.view.setFixedHeight(height)
        bottom.setMinimumHeight(height + 25)
        self.view.setFocusPolicy(Qt.NoFocus)
        self.view.setToolTip(
            "Choose the keypad, media controls or closed slide. Each has its own skin."
        )
        self.view.currentTextChanged.connect(self.switchView)
        self.editor.viewRequested.connect(self.view.setCurrentText)
        # Separate footer panels retain the full-height divider.
        foot.addWidget(self.view)
        foot.addWidget(self.info, 1)
        body.addWidget(bottom)
        self.footer = bottom
        self.footer.installEventFilter(self)

    def installDialog(self):
        from studio.package_dialog import openInstaller

        self.release()
        openInstaller(self)

    def openFiles(self):
        from studio.phone_files import openExplorer

        if not self.explorer.isEnabled():
            return
        self.release()
        openExplorer(self)

    def openRingtones(self):
        from studio.ringtones import RingtoneDialog

        if not self.ringtones.isEnabled():
            return
        self.release()
        dialog = RingtoneDialog(self, self.phone, self.worker)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
            self.face.setFocus()

    def openRecorder(self):
        from studio.recorder import openRecorder

        self.release()
        openRecorder(self)

    def sidebarResized(self, position, index):
        self.layoutSettings.setValue("sidebarWidth", self.splitter.sizes()[0])

    def faceFit(self):
        self.face.fit()
        self.face.setFocus()

    def rotatePhone(self, step):
        if self.editing:
            return
        self.release()
        self.face.cancel()
        if step:
            self.face.rotation = (self.face.rotation + step) % 4
        else:
            self.face.rotation = 0
        self.updatePose()
        self.faceFit()
        self.resetRotation.setEnabled(bool(self.face.rotation))
        angle = self.face.rotation * 90
        if angle:
            rotationMessage = (
                "View rotated " + str(angle) + " degrees. Ctrl+0 restores the original view."
            )
        else:
            rotationMessage = "Original view. Ctrl+R rotates right. Ctrl+Shift+R rotates left."
        self.report(rotationMessage)

    def showActivity(self):
        self.release()
        if self.activity.isMinimized():
            self.activity.showNormal()
        else:
            self.activity.show()
        self.activity.raise_()
        self.activity.activateWindow()

    def record(self, source, message):
        self.activity.record(self.phone.displayName, source, message)

    def engineMessage(self, message):
        self.record("Engine", message)
        if self.worker and (self.worker.action != "run" or self.face.frame.isNull()):
            self.report(message)

    def report(self, message):
        self.info.setText(message)

    def filter(self, query):
        query = query.strip().casefold()
        for index, phone in enumerate(PHONES):
            self.list.setRowHidden(
                index,
                query not in (phone.title + " " + phone.code + " " + phone.edition).casefold(),
            )
        if not query:
            self.list.scrollToItem(self.list.currentItem())

    def addProfile(self):
        if self.worker or self.profileError is not None:
            return
        self.release()
        dialog = ProfileDialog(self, self.phone)
        if dialog.exec() == QDialog.Accepted:
            phone = dialog.phone
            row = PHONES.index(phone)
            for window in list(self.windows):
                with QSignalBlocker(window.list):
                    window.list.insertItem(row, phone.title)
                    window.thumbnails.inserted(row)
                window.filter(window.search.text())
            self.search.clear()
            if self.editing:
                self.skin.setChecked(False)
            self.list.setCurrentRow(row)
            self.list.scrollToItem(self.list.currentItem())
        dialog.deleteLater()
        self.face.setFocus()

    def choose(self, index):
        if index < 0:
            return
        self.menu.dismiss()
        if self.recorderWindow:
            self.recorderWindow.close()
        if self.resourceWindow:
            self.resourceWindow.close()
        if self.cameraWindow:
            self.cameraWindow.close()
        phone = PHONES[index]
        self.phone = phone
        self.workspace.selected(phone)
        self.flipFrame = None
        self.face.rotation = 0
        self.title.setText(phone.displayName)
        self.detail.setText("   /   ".join([phone.edition, phone.code, "%d x %d" % phone.size]))
        self.face.down.clear()
        self.face.frame = QImage()
        self.face.native = phone.size
        self.face.touchEnabled = phone.touch
        self.view.blockSignals(True)
        self.view.clear()
        self.view.addItems(VIEWS.get(phone.boardCode, ("Keypad",)))
        if phone.boardCode == "RM-55":
            viewToolTip = "Choose a flip position."
        else:
            viewToolTip = (
                "Choose the keypad, media controls or closed slide. Each has its own skin."
            )
        self.view.setToolTip(viewToolTip)
        self.view.setVisible(self.view.count() > 1)
        self.view.blockSignals(False)
        self.editor.modelChanged(phone)
        self.state()
        self.face.setFocus()

    def updatePose(self):
        if self.worker and self.worker.action == "run" and not self.worker.stopping:
            if self.view.currentText() == "Media":
                mediaRotation = 90
            else:
                mediaRotation = 0
            self.worker.setPose((self.face.rotation * 90 - mediaRotation) % 360)

    def panelOrientation(self, landscape):
        if self.face.quarters() == 1 and bool(self.face.n95Landscape) != landscape:
            # Release with the original mapping before reversing the pad.
            for keyCode in self.face.down.intersection(ARROWS):
                self.key(keyCode, False)
        self.face.n95Landscape = landscape
        self.face.update()

    def sendViewKey(self, action):
        code = qcode(self.phone, action)
        if (
            code
            and self.worker
            and self.worker.action == "run"
            and not self.worker.stopping
            and not self.face.frame.isNull()
        ):
            self.worker.send("key", code, True)
            self.worker.send("key", code, False)

    def toggleScreenLock(self):
        # The 808 lock slide springs back. Release only on the same session.
        worker = self.worker
        if (
            self.phone.boardCode != "RM-807"
            or self.editing
            or "lock" in self.face.down
            or not worker
            or worker.action != "run"
            or worker.stopping
            or self.face.frame.isNull()
        ):
            return
        self.key("lock", True)

        def releaseScreenLockKey():
            if self.worker is worker:
                return self.key("lock", False)
            else:
                return None

        QTimer.singleShot(130, self, releaseScreenLockKey)

    def showFlipFrame(self, view):
        # ShmFb returns the fixed portrait panel. On the N93 the LCD turns
        # independently of the keypad, already in position in each photo.
        imageData = self.flipFrame
        angle = N93_ANGLES.get(view)
        if angle and imageData.width() < imageData.height():
            imageData = imageData.transformed(QTransform().rotate(angle))
        self.face.setFrame(imageData)

    def switchView(self, view):
        self.release()
        self.face.rotation = 0
        wasMedia = self.editor.view == "Media"
        self.editor.modelChanged(self.phone, view)
        if self.phone.boardCode == "RM-55" and view in FLIP_KEYS:
            if self.flipFrame is not None:
                self.showFlipFrame(view)
            self.sendViewKey(FLIP_KEYS[view])
        elif wasMedia != (view == "Media"):
            if view == "Media":
                self.sendViewKey("media-open")
            else:
                self.sendViewKey("media-close")
        self.updatePose()
        self.face.setFocus()
        self.state()

    def packageState(self):
        phone = self.phone
        worker = self.worker
        enabled = False
        if not phone.engine or phone.engine in ("nokian70", "nokia7650", "nokia6630"):
            toolTipText = "Package transfer is unavailable on this model."
        elif not phone.state.exists():
            toolTipText = "Import firmware and start the phone once before adding packages."
        elif not worker:
            enabled = True
            toolTipText = "Copy SIS, SISX, JAR or JAD files to E:\\Install."
        elif phone.legacy:
            toolTipText = "Stop this phone to copy a package to the memory card."
        elif worker.action != "run" or worker.stopping:
            toolTipText = "Wait for the current operation to finish."
        elif self.sendingPackage:
            toolTipText = "Sending the package to the Symbian installer..."
        elif not self.liveReady or self.face.frame.isNull():
            toolTipText = "Waiting for the Symbian installer connection. You can also stop the phone and copy files to E:\\Install."
        else:
            enabled = True
            toolTipText = "Open one SIS or SISX file in the Symbian installer on this phone."
        self.package.setEnabled(enabled)
        self.package.setToolTip(toolTipText)

    def state(self):
        phone = self.phone
        ready = bool(phone.engine and phone.state.exists())
        busy = bool(self.worker)
        playing = busy and self.worker.action == "run"
        stored = rom_library.current(phone)
        running = playing and not self.worker.stopping
        self.list.setEnabled(not busy)
        self.search.setEnabled(not busy)
        self.add.setEnabled(not busy and self.profileError is None)
        from studio.rom_patches import supportsOfflinePatches

        offlinePatchSupport = supportsOfflinePatches(phone)
        self.romPatches.setEnabled(offlinePatchSupport)
        if offlinePatchSupport:
            self.romPatches.setToolTip(
                "InstallServer and Open4All offline setup for S60 3rd Edition and S60 5th Edition."
            )
        else:
            self.romPatches.setToolTip(
                "Available only for supported S60 3rd Edition and S60 5th Edition phones."
            )
        self.rom.setEnabled(not busy and (bool(phone.engine) or early_import.handles(phone)))
        self.romFolder.setVisible(bool(stored))
        self.romFolder.setEnabled(not busy)
        self.deletePhone.setEnabled(ready and not busy and self.profileError is None)
        self.packageState()
        from studio.runner import CAMERA_MODELS

        self.camera.setEnabled(not busy or running)
        self.autoCamera.setEnabled(phone.engine in CAMERA_MODELS)
        supported = bool(
            phone.engine and (not phone.legacy or phone.engine in LEGACY_NETWORK_MODELS)
        )
        self.internet.setEnabled(not busy and supported)
        self.operatorAction.setEnabled(not busy and supported)
        with QSignalBlocker(self.internet):
            self.internet.setChecked(
                supported and self.layoutSettings.value("virtualSIM", False, type=bool)
            )
        if not supported:
            internetToolTip = "This phone has no packet data driver yet."
        elif busy:
            internetToolTip = "Stop the phone to change its SIM."
        else:
            internetToolTip = "Use the host internet connection"
        self.internet.setToolTip(internetToolTip)
        self.hasBluetooth = bool(phone.engine)
        if self.hasBluetooth:
            self.bluetooth.setText("Bluetooth")
        else:
            self.bluetooth.setText("Bluetooth (unavailable)")
        with QSignalBlocker(self.bluetooth):
            self.bluetooth.setChecked(
                self.hasBluetooth
                and self.layoutSettings.value("bluetooth/" + phone.profileId, False, type=bool)
            )
        self.bluetooth.setEnabled(self.hasBluetooth and not busy)
        if not self.hasBluetooth:
            bluetoothToolTip = "This profile has no working Bluetooth driver."
        elif busy:
            bluetoothToolTip = "Stop the phone to change Bluetooth."
        else:
            bluetoothToolTip = "Use host Bluetooth for nearby device searches"
        self.bluetooth.setToolTip(bluetoothToolTip)
        self.btFiles.setEnabled(not busy or running)
        self.screenLock.setVisible(running and phone.boardCode == "RM-807" and not self.editing)
        if self.btWindow:
            self.btWindow.refresh()
        from studio.memory import storageLayout

        cardOnly = bool(phone.legacy and storageLayout(phone)[1])
        if phone.legacy:
            accessible = cardOnly and not busy
        else:
            accessible = not busy or running
        self.explorer.setEnabled(ready and accessible)
        supportsRingtones = phone.engine in ("nokia3650", "nokia7650", "ngage", "ngageqd")
        self.ringtones.setVisible(supportsRingtones)
        self.ringtones.setEnabled(supportsRingtones and (not busy or running))
        if cardOnly and running:
            self.explorer.setToolTip("Stop the phone to open the card.")
        else:
            self.explorer.setToolTip("")
        if playing:
            self.start.setText("Stop")
        else:
            self.start.setText("Start")
        if playing:
            self.start.setObjectName("stop")
        else:
            self.start.setObjectName("primary")
        self.start.style().unpolish(self.start)
        self.start.style().polish(self.start)
        self.start.setEnabled(running or (not busy and ready))
        self.ram.setEnabled(not busy or running)
        if self.resourceWindow:
            if running:
                self.resourceWindow.bind(self.worker)
            else:
                self.resourceWindow.bind(None)
        if self.recorderWindow:
            if running:
                self.recorderWindow.bind(self.worker)
            else:
                self.recorderWindow.bind(None)
        if self.companion:
            self.add.setEnabled(False)
            self.rom.setEnabled(False)
        if not busy and any(
            peer is not self and peer.worker and peer.phone.profileId == phone.profileId
            for peer in self.windows
        ):
            for action in (
                self.start,
                self.explorer,
                self.package,
                self.camera,
                self.bluetooth,
                self.rom,
                self.deletePhone,
            ):
                action.setEnabled(False)
        if running:
            self.workspace.session(self.worker)
        else:
            self.workspace.session(None)
        if self.editing:
            self.skin.setText("Done editing skin")
        else:
            self.skin.setText("Skin")
        self.rotateRight.setEnabled(not self.editing)
        self.rotateLeft.setEnabled(not self.editing)
        self.resetRotation.setEnabled(not self.editing and bool(self.face.rotation))
        if playing:
            self.list.setProperty("runningPhone", phone.code)
        else:
            self.list.setProperty("runningPhone", "")
        self.list.viewport().update()
        if not busy:
            if ready:
                self.face.caption = "POWER OFF"
            elif stored:
                self.face.caption = "ROM STORED"
            else:
                self.face.caption = "NO ROM"
        if self.editing:
            self.report("Scroll to zoom. Right-drag to pan. Changes are saved automatically.")
        elif playing:
            self.info.clear()
        elif ready:
            self.report("Firmware " + activeFirmware(phone)[0])
        elif stored and phone.engine:
            self.report("Choose Import ROM, then Use saved ROM to build the phone.")
        elif stored:
            self.report(
                f"Firmware {stored['version']} imported. No emulated board for {phone.code} yet."
            )
        elif not phone.engine:
            self.report(
                "ROM import and skin editing available. No emulated board for "
                + phone.code
                + " yet."
            )
        elif not busy and not machine.ready():
            self.report(
                "Close the emulator and run Setup Engine.cmd before importing your first ROM."
            )
        else:
            if phone.experimental:
                profileNotice = "Experimental profile. "
            else:
                profileNotice = ""
            self.report(profileNotice + "Import firmware for " + phone.code + ".")
        self.face.update()

    def toggle(self, enabled):
        self.release()
        self.editing = enabled
        self.editor.setEdit(enabled)
        self.state()

    def activate(self):
        if self.worker:
            if self.worker.action != "run" or self.worker.stopping:
                return
            self.release()
            self.worker.stop()
            self.state()
            self.report("Stopping the virtual phone...")
        else:
            if "display" not in self.face.zones:
                QMessageBox.information(
                    self, "Skin", "Map the screen in the skin editor before starting."
                )
                return
            if self.editing:
                self.skin.trigger()
            self.face.caption = "STARTING"
            self.launch("run")

    def openRomFolder(self):
        from PySide6.QtCore import QUrl

        if rom_library.current(self.phone):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(rom_library.folder(self.phone))))

    def importRom(self):
        from studio.firmware import FirmwareDialog

        dialog = FirmwareDialog(self, self.phone)
        if dialog.exec() and dialog.pairs:
            self.launch("build", dialog.pairs, dialog.version)
        dialog.deleteLater()

    def deleteVirtualPhone(self):
        from studio.phone_removal import RemovalDialog, available, readSelection

        if not available(self):
            self.report("Stop the phone and close its tools first.")
            return
        try:
            selected = readSelection(self.phone)
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "Delete virtual phone", str(error))
            return
        self.release()
        dialog = RemovalDialog(self, selected)
        if dialog.exec():
            self.record("Storage", "Deleted " + selected.instance)
            self.state()
            self.refreshPeers()
        dialog.deleteLater()

    def setInternet(self, enabled):
        self.layoutSettings.setValue("virtualSIM", enabled)
        self.layoutSettings.sync()
        if enabled:
            self.record("Network", "Virtual SIM enabled")
        else:
            self.record("Network", "Virtual SIM disabled")

    def editOperator(self):
        self.release()
        dialog = OperatorDialog(self, self.layoutSettings)
        dialog.exec()
        dialog.deleteLater()

    def setBluetooth(self, enabled):
        self.layoutSettings.setValue("bluetooth/" + self.phone.profileId, enabled)
        self.layoutSettings.sync()
        if enabled:
            self.record("Bluetooth", "Controller enabled")
        else:
            self.record("Bluetooth", "Controller disabled")

    def bluetoothDialog(self):
        from studio.bt_dialog import BluetoothDialog

        self.release()
        if self.btWindow is None:
            self.btWindow = BluetoothDialog(self)
        self.btWindow.refresh()
        self.btWindow.show()
        self.btWindow.raise_()
        return self.btWindow

    def btStatus(self, scan):
        if self.btWindow:
            self.btWindow.refresh()
        if scan != self.lastBtScan:
            self.lastBtScan = scan
            if scan & 2:
                if scan & 1:
                    visibilityLabel = "Visible"
                else:
                    visibilityLabel = "Hidden"
            else:
                visibilityLabel = "Off"
            self.record("Bluetooth", visibilityLabel)

    def btMessage(self, text):
        self.record("Bluetooth", text)
        if self.btWindow and self.btWindow.isVisible():
            self.btWindow.feedback(text)

    def btReceived(self, name, data):
        self.record("Bluetooth", f"Received a file ({len(data):,} bytes)")
        self.bluetoothDialog().incoming(name, data)

    def canOpenPeer(self):
        return bool(
            not self.companion
            and self.worker
            and self.worker.action == "run"
            and not self.worker.stopping
            and getattr(self.worker, "bluetooth", False)
            and not self.face.frame.isNull()
        )

    def secondPhone(self):
        if not self.canOpenPeer():
            return
        second = Studio(self.profileError, auxiliary=True)
        self.openCompanions.add(second)
        self.companion = second
        second.companion = self
        itemIndex = next(
            (
                index
                for index, candidatePhone in enumerate(PHONES)
                if candidatePhone.profileId != self.phone.profileId
                and candidatePhone.engine
                and candidatePhone.state.exists()
            ),
            0,
        )
        second.list.setCurrentRow(itemIndex)
        second.state()
        self.state()
        if self.btWindow:
            self.btWindow.hide()
        second.show()

    def cameraPolicy(self, enabled):
        self.layoutSettings.setValue("autoCamera", enabled)
        self.layoutSettings.sync()
        self.viewfinderClosed()

    def stopCamera(self):
        if self.cameraWindow:
            self.cameraWindow.reject()

    def viewfinderActive(self):
        if (
            self.sender() is not self.worker
            or not self.worker
            or self.worker.stopping
            or not self.autoCamera.isChecked()
            or self.closing
        ):
            return
        # Ignore a single boot-time sensor probe. Rearm only after the
        # viewfinder actually closes, so a manual stop stays stopped.
        continuing = self.cameraIdle.isActive()
        self.cameraIdle.start()
        if not continuing or self.cameraRequested:
            return
        self.cameraRequested = True
        dialog = self.cameraControls()
        if dialog:
            dialog.startAutomatic()

    def viewfinderClosed(self):
        self.cameraIdle.stop()
        self.cameraRequested = False
        if self.cameraWindow:
            self.cameraWindow.endAutomatic()

    def cameraControls(self):
        from studio.camera import CameraDialog
        from studio.runner import CAMERA_MODELS

        if self.worker and (self.worker.action != "run" or self.worker.stopping):
            return
        if not self.cameraWindow:
            if self.worker and self.phone.engine in CAMERA_MODELS:
                dialog = CameraDialog(self, canTransfer=False, liveRunner=self.worker)
            else:
                dialog = CameraDialog(
                    self, canTransfer=not self.worker and self.package.isEnabled()
                )
            self.cameraWindow = dialog
            dialog.finished.connect(self._cameraClosed)
            dialog.previewing.connect(self.cameraPreview)
            dialog.cameraError.connect(self.cameraError)
        return self.cameraWindow

    def cameraPreview(self, active):
        self.cameraStop.setVisible(active)
        if active:
            self.record("Camera", "Host camera started")
        else:
            self.record("Camera", "Host camera stopped")

    def cameraError(self, message):
        self.record("Camera", message)
        self.report(message)

    def cameraDialog(self):
        self.release()
        dialog = self.cameraControls()
        if not dialog:
            return
        dialog.show()
        if dialog.isMinimized():
            dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()

    def _cameraClosed(self, result):
        self.cameraStop.hide()
        window, self.cameraWindow = self.cameraWindow, None
        if result == QDialog.Accepted:
            path = window.transferPath
        else:
            path = None
        window.deleteLater()
        if path and not self.worker and self.package.isEnabled():
            self.launch("photo", [(path, path.name)])
        self.face.setFocus()

    def sendPackage(self):
        if not self.package.isEnabled():
            return
        if self.worker:
            self.release()
            try:
                self.installPackage(self.worker)
            finally:
                self.face.setFocus()
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Copy to E:\\Install", "", "Apps and themes (*.sis *.sisx *.jar *.jad)"
        )
        if not paths:
            return
        pairs = [(Path(packagePath), Path(packagePath).name) for packagePath in paths]
        if any(
            packagePath.suffix.lower() not in (".sis", ".sisx", ".jar", ".jad")
            for packagePath, _ in pairs
        ):
            return
        self.launch("package", pairs)

    def installPackage(self, session):
        # Either dialog can outlive the session that opened it.
        def connected():
            if self.worker is session and self.package.isEnabled():
                return True
            QMessageBox.warning(
                self, "Add package", "The installer connection changed. The package was not sent."
            )
            return False

        filename, _ = QFileDialog.getOpenFileName(
            self, "Open in Symbian installer", "", "Symbian packages (*.sis *.sisx)"
        )
        if not filename or not connected():
            return
        path = Path(filename)
        if path.suffix.lower() not in (".sis", ".sisx"):
            QMessageBox.warning(
                self,
                "Add package",
                "Choose a SIS or SISX file. To copy JAR or JAD files, stop the phone first.",
            )
            return
        question = (
            f'Send "{path.name}" to {self.phone.displayName} ({self.phone.code}) and open it in the Symbian installer?'
            "\n\nReview the installation prompts on the virtual phone."
        )
        answer = QMessageBox.question(
            self, "Add package", question, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel
        )
        if answer != QMessageBox.Yes or not connected():
            return
        self.sendingPackage = True
        self.packageState()
        self.record("Installer", "Sending package to Symbian")
        self.report("Sending " + path.name + " to the Symbian installer...")
        try:
            if session.install(path) is False:
                self.installError("The installer connection is unavailable.")
        except (OSError, ValueError, RuntimeError) as errorDetails:
            self.installError(str(errorDetails))

    def installReady(self, ready):
        if ready and not self.liveReady:
            self.record("Installer", "Ready")
        self.liveReady = ready
        if ready:
            self.sendingPackage = False
        self.packageState()

    def installError(self, message):
        self.record("Installer", message)
        self.sendingPackage = False
        self.packageState()
        if not self.closing:
            self.report("Could not open the package in the Symbian installer.")
            QMessageBox.warning(self, "Add package", message)

    def launch(self, action, pairs=(), version=None):
        if self.worker:
            return
        if any(
            other is not self and other.worker and other.phone.profileId == self.phone.profileId
            for other in self.windows
        ):
            self.report("This phone is already open in the other window.")
            return
        if self.cameraWindow:
            self.cameraWindow.close()
        self.problem = None
        self.last = ""
        if self.phone.engine:
            self.used = True
        worker = self.worker = Runner(self.phone, action, pairs)
        if version:
            worker.version = version
        worker.activity.connect(self.record)
        worker.message.connect(self.engineMessage)
        worker.engineChecked.connect(self.workspace.engine.receive)
        worker.failed.connect(self.failure)
        worker.success.connect(self.result)
        worker.frame.connect(self.showFrame)
        worker.finished.connect(self.finished)
        if action == "run":
            worker.n95Landscape.connect(self.panelOrientation)
            worker.online = self.internet.isChecked()
            worker.operator = operatorName(self.layoutSettings)
            worker.bluetooth = self.bluetooth.isChecked()
            self.lastBtScan = None
            self.record("Session", "Starting " + self.phone.code)
            if worker.online:
                self.record("Network", "Starting virtual SIM")
            if worker.bluetooth:
                self.record("Bluetooth", "Starting controller")
                worker.btState.connect(self.btStatus)
                worker.btMessage.connect(self.btMessage)
                worker.btFile.connect(self.btReceived)
            worker.viewfinder.connect(self.viewfinderActive)
            self.liveReady = False
            self.sendingPackage = False
            worker.installReady.connect(self.installReady)
            worker.installError.connect(self.installError)
            self.face.startFps(time.monotonic())
            self.face.fps.setVisible(self.workspace.showFps())
            self.fpsTimer.start()
        self.state()
        self.refreshPeers()
        self.face.setFocus()
        worker.start()

    def refreshPeers(self):
        for peer in list(self.windows):
            if peer is not self and (
                peer is self.companion or peer.phone.profileId == self.phone.profileId
            ):
                peer.state()

    def failure(self, message):
        self.problem = message
        self.record("Error", message)

    def result(self, message):
        self.last = message
        self.record("Engine", message)

    def showFrame(self, imageData):
        self.workspace.frame()
        self.face.pendingFrame = True
        first = self.face.frame.isNull()
        if self.phone.boardCode == "RM-55":
            self.flipFrame = imageData
            self.showFlipFrame(self.view.currentText())
        else:
            self.face.setFrame(imageData)
        if first:
            self.record("Display", f"First frame ({imageData.width()} x {imageData.height()})")
            if not self.editing:
                self.info.clear()
            self.packageState()
            if self.btWindow:
                self.btWindow.refresh()
            view = self.view.currentText()
            if view == "Media":
                self.sendViewKey("media-open")
            elif self.phone.boardCode == "RM-55" and view != "Open":
                self.sendViewKey(FLIP_KEYS[view])
            self.updatePose()

    def finished(self):
        self.viewfinderClosed()
        self.stopCamera()
        self.face.n95Landscape = None
        self.flipFrame = None
        self.fpsTimer.stop()
        self.face.fps.hide()
        self.face.pendingFrame = False
        if self.worker.action == "run":
            self.record("Session", "Stopped")
        worker = self.worker
        self.worker = None
        worker.deleteLater()
        self.face.down.clear()
        self.face.frame = QImage()
        self.state()
        self.refreshPeers()
        if self.last:
            self.report(self.last)
        if self.closing:
            self.close()
        elif self.problem:
            QMessageBox.warning(self, "Interfaz Symbian S60 Emulator", self.problem)

    def release(self):
        if self.face.touchEnabled and self.face.mousekey == "display":
            self.touch(*getattr(self.face, "lastTouch", (0, 0)), False)
        self.face.mousekey = ""
        for keyCode in list(self.face.down):
            self.key(keyCode, False)

    def key(self, keyCode, down):
        if self.editing:
            return
        if down == (keyCode in self.face.down):
            return
        if down:
            self.face.down.add(keyCode)
        else:
            self.face.down.discard(keyCode)
        self.face.update()
        if (
            self.worker
            and self.worker.action == "run"
            and not self.worker.stopping
            and not self.face.frame.isNull()
        ):
            # Both N95 landscape poses use the same Avkon layout. When the
            # camera keys are underneath, the physical pad is upside down.
            route = keyCode
            if keyCode in ARROWS and self.face.n95Landscape and self.face.quarters() == 1:
                route = ARROWS[(ARROWS.index(keyCode) + 2) % 4]
            code = qcode(self.phone, route)
            if code and keyCode in ("f15", "f16") and self.phone.boardCode in ("RM-159", "RM-320"):
                # The N95 shutter makes two contacts. Keep the focus contact
                # closed until both the half press and full press are released.
                if keyCode == "f15":
                    if "f16" not in self.face.down:
                        self.worker.send("key", code, down)
                else:
                    if "f15" not in self.face.down:
                        focus = qcode(self.phone, "f15")
                    else:
                        focus = None
                    if down and focus:
                        self.worker.send("key", focus, True)
                    self.worker.send("key", code, down)
                    if not down and focus:
                        self.worker.send("key", focus, False)
            elif code:
                self.worker.send("key", code, down)
            elif down:
                self.report(KEYS.get(keyCode, keyCode) + " has no input route for this phone.")
        elif down and keyCode == "f4" and self.start.isEnabled() and not self.worker:
            self.activate()
        elif self.worker:
            return
        elif down:
            self.report("Key   /   " + KEYS.get(keyCode, keyCode) + "       The phone is off.")

    def touch(self, positionX, positionY, down):
        if (
            self.worker
            and self.worker.action == "run"
            and not self.worker.stopping
            and not self.face.frame.isNull()
        ):
            self.worker.send("ptr", positionX, positionY, down)

    def eventFilter(self, watchedObject, event):
        if watchedObject == getattr(self, "footer", None) and event.type() == QEvent.Resize:
            self.sideFooter.setFixedHeight(event.size().height())
        if (
            watchedObject == self.divider
            and event.type() == QEvent.MouseButtonDblClick
            and event.button() == Qt.LeftButton
        ):
            self.splitter.setSizes([224, 1000])
            self.layoutSettings.remove("sidebarWidth")
            return True
        if watchedObject == self.face:
            if event.type() == QEvent.FocusOut:
                self.release()
            if not self.editing and event.type() in (QEvent.KeyPress, QEvent.KeyRelease):
                if event.type() == QEvent.KeyPress and event.modifiers() & (
                    Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
                ):
                    return False
                keyCode = self.workspace.keys.get(event.key())
                if keyCode in FLIP_KEYS.values():
                    if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                        self.view.setCurrentText(
                            next(view for view, code in FLIP_KEYS.items() if code == keyCode)
                        )
                    return True
                if keyCode:
                    if keyCode in ARROWS:
                        keyCode = ARROWS[(ARROWS.index(keyCode) - self.face.quarters()) % 4]
                    if (
                        keyCode in ("media-open", "media-close")
                        and self.view.findText("Media") >= 0
                    ):
                        if event.type() == QEvent.KeyPress and not event.isAutoRepeat():
                            if keyCode == "media-open":
                                self.view.setCurrentText("Media")
                            else:
                                self.view.setCurrentText("Keypad")
                        return True
                    if not event.isAutoRepeat():
                        self.key(keyCode, event.type() == QEvent.KeyPress)
                    return True
        return super().eventFilter(watchedObject, event)

    def memoryDialog(self):
        from studio.memory_dialog import ResourcesDialog

        self.release()
        if not self.resourceWindow:
            self.resourceWindow = ResourcesDialog(self, self.phone)
            self.resourceWindow.finished.connect(self.resourcesClosed)
        dialog = self.resourceWindow
        if dialog.isMinimized():
            dialog.showNormal()
        else:
            dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def resourcesClosed(self):
        dialog = self.resourceWindow
        self.resourceWindow = None
        dialog.deleteLater()

    def showAbout(self):
        from studio.help_dialog import AboutDialog

        self.release()
        if not hasattr(self, "aboutWindow"):
            self.aboutWindow = AboutDialog(self)
        self.aboutWindow.open()

    def guide(self):
        from studio.help_dialog import HelpDialog

        self.release()
        if not hasattr(self, "helpWindow"):
            self.helpWindow = HelpDialog(self)
        self.helpWindow.show()
        self.helpWindow.raise_()
        self.helpWindow.activateWindow()

    def closeEvent(self, event):
        if self.workspace.updater and self.workspace.updater.busy:
            self.workspace.updater.cancel()
            event.ignore()
            return
        if self.btWindow and self.btWindow.job:
            self.report("Wait for the Bluetooth operation to finish.")
            event.ignore()
            return
        if self.cameraWindow:
            self.cameraWindow.close()
        if self.worker:
            event.ignore()
            if self.worker.action == "run":
                self.closing = True
                self.activate()
                self.report("Closing session...")
            else:
                self.report("Wait for the transfer to finish before closing the emulator.")
            return
        if self.btWindow and self.btWindow.pending:
            if (
                QMessageBox.question(
                    self,
                    "Bluetooth files",
                    "Discard unsaved Bluetooth files and close?",
                    QMessageBox.Yes | QMessageBox.Cancel,
                    QMessageBox.Cancel,
                )
                != QMessageBox.Yes
            ):
                event.ignore()
                self.closing = False
                self.bluetoothDialog()
                return
        if self.companion:
            other = self.companion
            other.used = other.used or self.used
            other.companion = None
            self.companion = None
            other.state()
        elif self.used and not any(window is not self and window.worker for window in self.windows):
            poweroff()
        self.windows.discard(self)
        self.openCompanions.discard(self)
        self.menu.dismiss()
        if self.recorderWindow:
            self.recorderWindow.close()
        self.workspace.shutdown()
        if self.resourceWindow:
            self.resourceWindow.close()
        self.activity.close()
        event.accept()


def main():
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(
        filename=str(DATA / "studio.log"), level=logging.WARNING, format="%(asctime)s %(message)s"
    )

    def logUnhandledError(*errorDetails):
        return logging.error("Unhandled error", exc_info=errorDetails)

    sys.excepthook = logUnhandledError
    QLocale.setDefault(QLocale(QLocale.English, QLocale.UnitedKingdom))
    QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
    app = QApplication(sys.argv)
    app.setApplicationVersion(__version__)
    applyStyle(app)
    lock = QLockFile(str(DATA / "studio.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(
            None, "Interfaz Symbian S60 Emulator", "The emulator is already open."
        )
        return
    try:
        loadProfiles()
        profileError = None
    except (OSError, ValueError) as errorDetails:
        profileError = str(errorDetails)
    window = Studio(profileError)
    if profileError is not None:
        window.add.setToolTip("Check .local/custom-profiles.json and restart to add a profile.")
        QMessageBox.warning(
            window,
            "Phone profiles",
            "Could not load .local/custom-profiles.json. The file was left unchanged.\n"
            + profileError,
        )
    code = next((arg[8:] for arg in sys.argv[1:] if arg.startswith("--model=")), None)
    if code:
        window.list.setCurrentRow(
            next(
                (index for index, phone in enumerate(PHONES) if phone.code == code.upper()),
                window.list.currentRow(),
            )
        )
    window.show()
    window.workspace.engine.check()
    if "--start" in sys.argv and window.start.isEnabled():
        QTimer.singleShot(100, window.start.click)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
