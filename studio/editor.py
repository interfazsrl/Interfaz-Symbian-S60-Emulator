from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
)

from .design import button, label, panel
from .keymap import GROUPS, KEYS, supported
from .library import PHOTOS, VIEWS, Library, defaultPhoto, mainView, readPhoto, regions
from .skins import DEFAULT_SIZE, MAX_SIZE, MIN_SIZE, encode, front, loadSkin, savedSkin, saveJson


class SkinField(QSpinBox):
    def __init__(self, name, minimum=MIN_SIZE, maximum=MAX_SIZE, suffix="%"):
        super().__init__()
        self.setAccessibleName("Skin " + name.lower())
        self.setRange(minimum, maximum)
        self.setSuffix(suffix)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QSpinBox.NoButtons)
        self.setAlignment(Qt.AlignCenter)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


def stepper(field):
    box = panel("dimension")
    adjust = QHBoxLayout(box)
    adjust.setContentsMargins(2, 2, 2, 2)
    adjust.setSpacing(0)
    less = button("−", field.stepDown)
    more = button("+", field.stepUp)
    less.setAccessibleName("Decrease " + field.accessibleName().lower())
    more.setAccessibleName("Increase " + field.accessibleName().lower())
    adjust.addWidget(less)
    adjust.addWidget(field, 1)
    adjust.addWidget(more)
    return box


class Editor(QFrame):
    viewRequested = Signal(str)
    previewChanged = Signal()
    doneRequested = Signal()

    def __init__(self, face, report):
        super().__init__()
        self.face = face
        self.report = report
        self.setObjectName("inspector")
        self.setFixedWidth(274)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QHBoxLayout()
        header.setContentsMargins(17, 9, 13, 6)
        header.addWidget(label("Skin", "title"))
        header.addStretch()
        self.doneButton = button("Done", self.doneRequested.emit, "subtle")
        header.addWidget(self.doneButton)
        outer.addLayout(header)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll, 1)
        wrap = panel("controls")
        self.scroll.setWidget(wrap)
        editorLayout = QVBoxLayout(wrap)
        editorLayout.setContentsMargins(17, 5, 17, 10)
        editorLayout.setSpacing(9)
        editorLayout.addWidget(button("Photo library", self.library))
        editorLayout.addWidget(button("Choose front photo", self.photo))
        sizes = QGridLayout()
        sizes.setVerticalSpacing(4)
        sizes.setHorizontalSpacing(10)
        sizes.addWidget(label("SKIN SIZE", "kicker"), 0, 0)
        self.resetSize = button("Reset size", self.resetDimensions, "sizeReset")
        sizes.addWidget(self.resetSize, 0, 1, Qt.AlignRight)
        self.widthField = SkinField("Width")
        self.heightField = SkinField("Height")
        for column, (text, field) in enumerate(
            (("Width", self.widthField), ("Height", self.heightField))
        ):
            title = label(text)
            title.setBuddy(field)
            field.setValue(100)
            field.setToolTip(
                text + " of the upright skin. Large skins scale down to fit the preview."
            )
            sizes.addWidget(title, 1, column)
            sizes.addWidget(stepper(field), 2, column)
            sizes.setColumnStretch(column, 1)
            field.valueChanged.connect(self.resizeSkin)
        editorLayout.addLayout(sizes)
        editorLayout.addSpacing(6)
        editorLayout.addWidget(label("ACTIVE REGION", "kicker"))
        self.group = QComboBox()
        self.group.addItems(["All controls", *GROUPS])
        self.group.currentIndexChanged.connect(self.rebuild)
        editorLayout.addWidget(self.group)
        self.target = QComboBox()
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setToolTip("An asterisk after a name means the region is already mapped.")
        self.target.setMaxVisibleItems(20)
        self.target.currentIndexChanged.connect(self.select)
        editorLayout.addWidget(self.target)
        self.route = label("")
        self.route.setWordWrap(True)
        editorLayout.addWidget(self.route)
        self.angleField = SkinField("Region rotation", -359, 359, "°")
        self.angleField.valueChanged.connect(face.setAngle)
        row = QHBoxLayout()
        editorLayout.addLayout(row)
        title = label("Rotation")
        title.setBuddy(self.angleField)

        def resetRegionAngle():
            return self.angleField.setValue(0)

        self.resetAngle = button("Reset rotation", resetRegionAngle, "sizeReset")
        row.addWidget(title)
        row.addStretch()
        row.addWidget(self.resetAngle)
        self.angleControls = panel("regionRotation")
        row = QHBoxLayout(self.angleControls)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        def turnRegionLeft():
            return self.turnRegion(-90)

        self.turnLeft = button("−90°", turnRegionLeft)

        def turnRegionRight():
            return self.turnRegion(90)

        self.turnRight = button("+90°", turnRegionRight)
        row.addWidget(self.turnLeft)
        row.addWidget(stepper(self.angleField), 1)
        row.addWidget(self.turnRight)
        editorLayout.addWidget(self.angleControls)
        row = QHBoxLayout()
        editorLayout.addLayout(row)
        row.addWidget(button("Next unmapped", self.nextZone, "subtle"))
        row.addStretch()
        self.total = label("")
        row.addWidget(self.total)
        editorLayout.addWidget(label("TOOL", "kicker"))
        self.shapes = {}
        grid = QGridLayout()
        editorLayout.addLayout(grid)
        grid.setSpacing(6)
        tools = [
            ("rect", "Rectangle", "Drag between opposite corners."),
            ("ellipse", "Ellipse", "Drag a box around the key."),
            ("poly", "Polygon", "Click each corner. Double-click to finish. Esc cancels."),
            ("move", "Adjust", "Drag a region or one of its points."),
        ]
        for index, (name, text, hint) in enumerate(tools):

            def selectEditorTool(_, toolName=name):
                return self.tool(toolName)

            toolButton = button(text, selectEditorTool)
            toolButton.setCheckable(True)
            toolButton.setToolTip(hint)
            grid.addWidget(toolButton, index // 2, index % 2)
            self.shapes[name] = toolButton
        row = QHBoxLayout()
        editorLayout.addLayout(row)
        row.addWidget(button("Undo", face.undo))
        row.addWidget(button("Delete region", face.removeZone))
        editorLayout.addStretch(1)
        outer.addWidget(panel("rule"))
        footer = QGridLayout()
        footer.setContentsMargins(17, 8, 17, 12)
        footer.setSpacing(7)
        self.saved = label("", "saved")
        footer.addWidget(self.saved, 0, 0, 1, 2)
        self.loadButton = button("Load", self.openFile)
        self.exportButton = button("Export", self.export)
        self.resetButton = button("Restore default", self.reset)
        self.resetButton.setToolTip("Restore the original photo, size and regions for this view")
        self.saveButton = button("Save", self.saveNow, "primary")
        self.saveButton.setToolTip("Save the current skin on this PC (Ctrl+S)")
        for index, toolButton in enumerate(
            (self.loadButton, self.exportButton, self.resetButton, self.saveButton)
        ):
            toolButton.setFocusPolicy(Qt.StrongFocus)
            footer.addWidget(toolButton, 1 + index // 2, index % 2)
        outer.addLayout(footer)
        self.shortcut = QShortcut(QKeySequence.Save, self)
        self.shortcut.activated.connect(self.saveNow)
        face.selected.connect(self.pick)
        face.changed.connect(self.save)
        face.changed.connect(self.previewChanged.emit)
        for keySequence, callback in [
            ("Ctrl+Z", face.undo),
            ("Esc", face.cancel),
            ("Return", face.finishPolygon),
            ("Delete", face.removeZone),
        ]:
            shortcut = QShortcut(QKeySequence(keySequence), face)
            shortcut.setContext(Qt.WidgetShortcut)

            def runVisibleShortcut(actionCallback=callback):
                if self.isVisible():
                    return actionCallback()
                else:
                    return None

            shortcut.activated.connect(runVisibleShortcut)
            shortcut.setEnabled(False)

    def verticalScrollBar(self):
        return self.scroll.verticalScrollBar()

    def setEdit(self, enabled):
        for keyShortcut in self.face.findChildren(QShortcut):
            keyShortcut.setEnabled(enabled)
        self.face.cancel()
        if enabled:
            self.face.mode = "edit"
        else:
            self.face.mode = "play"
        self.setVisible(enabled)
        self.face.fit()
        self.face.setFocus()
        self.previewChanged.emit()

    def tool(self, kind):
        if self.face.target == "display" and kind not in ("move", "rect"):
            kind = "rect"
        self.face.cancel()
        self.face.shape = kind
        for toolName, toolButton in self.shapes.items():
            toolButton.setChecked(toolName == kind)
            toolButton.setEnabled(self.face.target != "display" or toolName in ("move", "rect"))
        self.face.setFocus()

    def rebuild(self):
        group = self.group.currentText()
        keys = GROUPS.get(group, KEYS)
        self.target.blockSignals(True)
        self.target.clear()
        for key in keys:
            self.target.addItem(KEYS[key], key)
        self.target.setCurrentIndex(max(0, self.target.findData(self.face.target)))
        self.target.blockSignals(False)
        self.refresh()
        self.select()

    def pick(self, key):
        if self.target.findData(key) < 0:
            self.group.setCurrentText(next(name for name, ids in GROUPS.items() if key in ids))
        self.target.setCurrentIndex(self.target.findData(key))

    def select(self):
        key = self.target.currentData()
        if not key:
            return
        self.face.setTarget(key)
        self.refreshAngle()
        self.tool(self.face.shape)
        routed = supported(self.model, key)
        if routed:
            self.route.setText("")
        else:
            self.route.setText("Skin mapping only. This key has no input route.")
        self.route.setVisible(not routed)

    def turnRegion(self, step):
        self.angleField.interpretText()
        angle = self.angleField.value() + step
        if abs(angle) >= 360:
            if angle > 0:
                fullTurn = 360
            else:
                fullTurn = -360
            angle = angle - fullTurn
        self.angleField.setValue(angle)

    def refreshAngle(self):
        key = self.face.target
        angle = self.face.angles.get(key, 0)
        with QSignalBlocker(self.angleField):
            self.angleField.setValue(angle)
        self.angleControls.setEnabled(key in self.face.zones)
        self.resetAngle.setEnabled(bool(angle))

    def refresh(self):
        self.refreshAngle()
        with QSignalBlocker(self.widthField), QSignalBlocker(self.heightField):
            self.widthField.setValue(self.face.skinSize[0])
            self.heightField.setValue(self.face.skinSize[1])
        self.resetSize.setEnabled(self.face.skinSize != DEFAULT_SIZE)
        self.target.blockSignals(True)
        for index in range(self.target.count()):
            toolName = self.target.itemData(index)
            mapped = toolName in self.face.zones
            if mapped:
                mappingMarker = "   *"
            else:
                mappingMarker = ""
            self.target.setItemText(index, KEYS[toolName] + mappingMarker)
            if mapped:
                mappingStatus = " - mapped"
            else:
                mappingStatus = " - not mapped"
            self.target.setItemData(index, KEYS[toolName] + mappingStatus, Qt.ToolTipRole)
        self.target.blockSignals(False)
        self.total.setText(str(len(self.face.zones)) + " regions")
        # Accommodate large system fonts without hiding the rightmost controls.
        needed = (
            self.scroll.widget().minimumSizeHint().width()
            + self.verticalScrollBar().sizeHint().width()
            + 2 * self.frameWidth()
        )
        if self.width() < needed:
            self.setFixedWidth(needed)

    def nextZone(self):
        count = self.target.count()
        for delta in range(1, count + 1):
            itemIndex = (self.target.currentIndex() + delta) % count
            if self.target.itemData(itemIndex) not in self.face.zones:
                self.target.setCurrentIndex(itemIndex)
                if self.face.shape == "move":
                    self.tool("rect")
                return
        self.report("All controls in this group are mapped.")

    def resizeSkin(self):
        self.face.setSkinSize(self.widthField.value(), self.heightField.value())

    def resetDimensions(self):
        self.face.setSkinSize(*DEFAULT_SIZE)
        self.face.fit()
        self.face.setFocus()

    def load(self, imageData, zones, size=DEFAULT_SIZE, angles=None, *, photo=True):
        self.hasPhoto = photo
        if self.model.boardCode == "RM-55":
            from .fold import restoreFlipKeys

            zones = restoreFlipKeys(self.view, imageData, zones)
        self.face.load(imageData, zones, size, angles)
        self.encoded = None
        self.face.setTarget("display")
        self.group.blockSignals(True)
        self.group.setCurrentIndex(0)
        self.group.blockSignals(False)
        self.rebuild()
        if zones:
            self.tool("move")
        else:
            self.tool("rect")
        self.previewChanged.emit()

    def default(self, *, bundledOnly=False):
        pair = defaultPhoto(self.model, self.view, bundledOnly=bundledOnly)
        if pair:
            self.load(*readPhoto(*pair))
        else:
            self.load(*front(self.model.title, *self.model.size, self.model.touch), photo=False)

    def modelChanged(self, phone, view=None):
        view = view or mainView(phone)
        self.model = phone
        self.view = view
        self.face.turn = view == "Media" and phone.boardCode in ("RM-159", "RM-320")
        if view == mainView(phone):
            self.skinfile = phone.skin
        else:
            self.skinfile = phone.skin.with_name(
                phone.profileId + "-" + view.lower().replace(" ", "-") + ".json"
            )
        if self.skinfile.exists():
            try:
                saved = savedSkin(phone, self.skinfile)
                if saved:
                    self.load(*saved)
                    self.saved.setText("Saved on this PC")
                    return
            except Exception as error:
                self.warn(error)
        try:
            self.default()
        except (ValueError, OSError) as errorDetails:
            self.load(*front(phone.title, *phone.size, phone.touch), photo=False)
            self.report(str(errorDetails))
        self.saved.setText("Default skin")

    def warn(self, error):
        QMessageBox.warning(self, "Skin", str(error))

    def write(self, path):
        if not self.encoded:
            self.encoded = encode(self.face.image)
        data = dict(
            schema=1,
            model=self.model.code,
            image=self.encoded,
            zones=self.face.zones,
            size=self.face.skinSize,
        )
        if self.face.angles:
            data["angles"] = self.face.angles
        saveJson(path, data)

    def save(self):
        self.refresh()
        try:
            self.write(self.skinfile)
            self.saved.setText("Saved for " + self.model.code)
            return True
        except Exception as error:
            self.saved.setText("Could not save")
            self.warn(error)
            return False

    def saveNow(self):
        if self.face.shape == "poly" and self.face.drawing:
            if len(self.face.drawing) < 3:
                self.report("Add at least three points or press Esc to cancel the polygon.")
                return
            self.face.finishPolygon()
        for field in (self.widthField, self.heightField, self.angleField):
            field.interpretText()
        if self.save():
            self.report("Skin saved for " + self.model.displayName + " (" + self.view + ").")
            self.face.setFocus()

    def confirm(self):
        if self.encoded is None and not self.skinfile.exists():
            return True
        return (
            QMessageBox.question(
                self,
                "Replace skin",
                "Replace the "
                + self.view.lower()
                + " skin for "
                + self.model.displayName
                + "? Export it first to keep a separate copy.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        )

    def library(self):
        dialog = Library(self, self.model, self.view)
        if dialog.exec():
            self.installPhoto(dialog.path)
        dialog.deleteLater()

    def photo(self):
        if PHOTOS.is_dir():
            folder = str(PHOTOS)
        else:
            folder = ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a front photo", folder, "Images (*.png *.jpg *.jpeg *.webp *.bmp)"
        )
        if path:
            self.installPhoto(path)

    def installPhoto(self, path):
        try:
            imageData, zones = readPhoto(path, regions(path, self.model) or {})
            if zones and self.model.boardCode in VIEWS:
                if self.model.boardCode == "RM-55":
                    from .fold import foldView

                    position = foldView(path)
                else:
                    if "play" in zones:
                        position = "Media"
                    elif "1" in zones:
                        position = "Keypad"
                    else:
                        position = "Closed"
                if position != self.view:
                    self.viewRequested.emit(position)
            if not self.confirm():
                return
            self.load(imageData, zones)
            self.save()
            if zones:
                self.report("Drag a point to refine a key.")
            else:
                self.report("Draw the screen area, then select a key.")
        except Exception as error:
            self.warn(error)

    def export(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export photo and key map",
            self.model.code + "-" + self.view.lower() + ".skin.json",
            "Phone skin (*.json)",
        )
        if path:
            try:
                self.write(path)
                self.report("Skin exported.")
            except Exception as error:
                self.warn(error)

    def openFile(self):
        path, _ = QFileDialog.getOpenFileName(self, "Skin", "", "Phone skin (*.json)")
        if path:
            try:
                skin = loadSkin(path, withSize=True, withAngles=True)
                if self.confirm():
                    self.load(*skin)
                    self.save()
            except Exception as error:
                self.warn(error)

    def reset(self):
        if not self.confirm():
            return
        try:
            self.default(bundledOnly=True)
        except (ValueError, OSError) as errorDetails:
            self.warn(errorDetails)
            return
        if self.save():
            self.face.fit()
            self.saved.setText("Default skin")
            self.report(
                "Default skin restored for " + self.model.displayName + " (" + self.view + ")."
            )
