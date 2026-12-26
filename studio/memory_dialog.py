"""Choose phone RAM, engine RAM and the phone's separate storage volumes."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
)

from . import memory, resources
from .design import button, label, panel
from .resource_panel import ResourcePanel


class Allocation(QHBoxLayout):
    def __init__(self, parent, default, minimum, maximum, step, stored):
        super().__init__()
        self.group = QButtonGroup(parent)
        self.default = button(f"Default ({default} MB)", self.reset)
        self.custom = button("Custom", self.edit)
        for option in (self.default, self.custom):
            option.setCheckable(True)
            option.setFocusPolicy(Qt.StrongFocus)
            self.group.addButton(option)
            self.addWidget(option)
        self.amount = QSpinBox()
        self.minimum, self.maximum = minimum, maximum
        if stored:
            lowerBound = minimum
            upperBound = maximum
        else:
            lowerBound = min(default, minimum)
            upperBound = max(default, maximum)
        self.amount.setRange(
            lowerBound,
            upperBound,
        )
        self.amount.setSuffix(" MB")
        self.amount.setSingleStep(step)
        self.amount.setButtonSymbols(QSpinBox.NoButtons)
        self.amount.setAlignment(Qt.AlignCenter)
        self.amount.setMinimumWidth(78)
        self.box = panel("dimension")
        controls = QHBoxLayout(self.box)
        controls.setContentsMargins(2, 2, 2, 2)
        controls.setSpacing(0)
        less = button("-", self.amount.stepDown)
        more = button("+", self.amount.stepUp)
        less.setAccessibleName("Decrease memory")
        more.setAccessibleName("Increase memory")
        for widget in (less, self.amount, more):
            controls.addWidget(widget)
        self.amount.setValue(stored or default)
        self.amount.setAccessibleName("Custom memory in megabytes")
        self.addStretch()
        self.addWidget(self.box)
        if stored:
            (self.custom).setChecked(True)
        else:
            (self.default).setChecked(True)
        self.box.setEnabled(bool(stored))
        self.base = default

    def reset(self):
        self.amount.setRange(min(self.base, self.minimum), max(self.base, self.maximum))
        self.amount.setValue(self.base)
        self.box.setEnabled(False)

    def edit(self):
        self.amount.setRange(self.minimum, self.maximum)
        self.box.setEnabled(True)
        self.amount.setFocus()
        self.amount.selectAll()

    def value(self):
        if self.custom.isChecked():
            return self.amount.value()
        else:
            return 0


class ResourcesDialog(QDialog):
    def __init__(self, parent, phone):
        super().__init__(parent)
        self.setWindowTitle("Resources")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(680, 540)
        self.resize(772, 588)
        self.setStyleSheet(
            "#dimension:disabled, #dimension QSpinBox:disabled {"
            "color:#837e76;background:#f4f3f0;}"
            "#resourceFoot {border-top:1px solid #e8e5e0;}"
        )
        self.phone = phone
        data = memory.load()
        self.initial = (
            memory.phoneMb(phone, data),
            memory.engineMb(data),
            *memory.storageMb(phone, data),
        )
        self.initialControls = resources.load(phone, data)
        self.board = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.panel = ResourcePanel(parent, phone, self.initialControls)
        outer.addWidget(self.panel, 1)
        self.ramTab = self.panel.tabs["RAM"]
        self.storageTab = self.panel.tabs["Storage"]

        def note(layout, text):
            line = label(text)
            line.setWordWrap(True)
            layout.addWidget(line)

        layout = self.panel.pages["RAM"]
        if not phone.legacy and phone.engine:
            layout.addWidget(panel("rule"))
        default = memory.DEFAULT_MB.get(phone.engine)
        if default is None:
            note(layout, "No emulated board")
        elif phone.legacy:
            layout.addWidget(label(f"Phone RAM   /   {default} MB (fixed)", "saved"))
        else:
            layout.addWidget(label("PHONE RAM", "kicker"))
            maximum = memory.maximumPhoneMb(phone.engine)
            self.board = Allocation(self, default, default, maximum, 2, self.initial[0])
            self.board.amount.setAccessibleName("Phone RAM in megabytes")
            layout.addLayout(self.board)
            note(layout, f"{default}–{maximum} MB · Next phone start")
        layout.addWidget(panel("rule"))
        layout.addWidget(label("ENGINE RAM   /   ALL PHONES", "kicker"))
        limit = memory.engineLimit()
        self.engine = Allocation(
            self, memory.ENGINE_DEFAULT, memory.ENGINE_MIN, limit, 256, self.initial[1]
        )
        self.engine.amount.setAccessibleName("Engine RAM in megabytes")
        layout.addLayout(self.engine)
        note(layout, f"{memory.ENGINE_MIN}–{limit} MB · Reopen the emulator to apply")
        layout.addStretch()

        storage = self.panel.pages["Storage"]
        storage.addWidget(panel("rule"))

        def volume(title, letter, drive, stored, step):
            if drive is None:
                return None
            storage.addWidget(label(title.upper() + "   /   " + letter + ":", "kicker"))
            if not drive.maximum:
                if drive.default:
                    note(storage, f"{drive.default} MB (fixed)")
                else:
                    note(storage, "Set by firmware")
                return None
            row = Allocation(self, drive.default, drive.minimum, drive.maximum, step, stored)
            row.amount.setAccessibleName(title + " in megabytes")
            storage.addLayout(row)
            note(storage, f"{drive.minimum}–{drive.maximum} MB")
            return row

        internalStorage, externalStorage = memory.storageLayout(phone)
        self.internal = volume("Internal storage", "C", internalStorage, self.initial[2], 16)
        if internalStorage and externalStorage:
            storage.addWidget(panel("rule"))
        if phone.legacy:
            minimumSize = 16
        else:
            minimumSize = 32
        self.external = volume(
            "External storage", "E", externalStorage, self.initial[3], minimumSize
        )
        storage.addStretch()
        if self.internal or self.external:
            note(
                storage,
                "Each size uses a separate volume at next boot. Select the previous size to return to its files.",
            )
        footer = panel("resourceFoot")
        actions = QHBoxLayout(footer)
        actions.setContentsMargins(18, 12, 18, 12)
        actions.addWidget(self.panel.message, 1)
        actions.addWidget(button("Close", self.reject, "subtle"))
        self.saveButton = button("Save", self.commit, "primary")
        self.saveButton.setMinimumWidth(88)
        actions.addWidget(self.saveButton)
        outer.addWidget(footer)
        for control in self.findChildren(QPushButton):
            control.setAutoDefault(False)

    def bind(self, worker):
        if worker and (worker.stopping or worker.action != "run" or worker.model != self.phone):
            worker = None
        self.panel.bind(worker)
        if worker:
            self.saveButton.setText("Apply")
        else:
            self.saveButton.setText("Save")

    def showEvent(self, event):
        super().showEvent(event)
        self.bind(getattr(self.parent(), "worker", None))

    def hideEvent(self, event):
        self.bind(None)
        super().hideEvent(event)

    def storageValues(self):
        storageSizes = []
        for row in (self.internal, self.external):
            if row is not None:
                storageSizes.append(row.value())
            else:
                storageSizes.append(0)
        return tuple(storageSizes)

    def commit(self):
        if self.board:
            boardSize = self.board.value()
        else:
            boardSize = 0
        values = (
            boardSize,
            self.engine.value(),
            *self.storageValues(),
        )
        controls = self.panel.settings()
        if self.initial != values or self.initialControls != controls:
            try:
                # A second phone can change the shared engine preference while this window is open.
                if values[1] != self.initial[1]:
                    engine = values[1]
                else:
                    engine = memory.engineMb()
                memory.save(self.phone, values[0], engine, *values[2:], controls=controls)
            except (OSError, ValueError) as errorDetails:
                QMessageBox.warning(
                    self, "Resources", "Could not save settings.\n" + str(errorDetails)
                )
                return
        worker = self.panel.worker
        if not worker:
            self.accept()
            return
        feedback = []
        if (
            values[0] != self.initial[0]
            or values[2:] != self.initial[2:]
            or controls["graphics"] != self.initialControls["graphics"]
        ):
            feedback.append("Restart the phone for hardware changes.")
        if values[1] != self.initial[1]:
            feedback.append("Reopen the emulator for engine RAM.")
        self.initial = values
        self.initialControls = controls
        self.panel.endPreview(applying=controls)
        worker.applyResources(controls)
        self.panel.message.setText(" ".join(feedback) or "Settings saved")


MemoryDialog = ResourcesDialog
