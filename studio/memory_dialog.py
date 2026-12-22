"""Choose phone RAM, engine RAM and the phone's separate storage volumes."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QSpinBox,
                               QButtonGroup, QMessageBox, QStackedWidget, QWidget)
from .design import button, label, panel
from . import memory


class Allocation(QHBoxLayout):
    def __init__(self, parent, default, minimum, maximum, step, stored):
        super().__init__()
        self.group = QButtonGroup(parent)
        self.default = button(f'Default ({default} MB)', self.reset)
        self.custom = button('Custom', self.edit)
        for option in (self.default, self.custom):
            option.setCheckable(True)
            option.setFocusPolicy(Qt.StrongFocus)
            self.group.addButton(option)
            self.addWidget(option)
        self.amount = QSpinBox()
        self.minimum, self.maximum = minimum, maximum
        self.amount.setRange(minimum if stored else min(default, minimum),
                             maximum if stored else max(default, maximum))
        self.amount.setSuffix(' MB')
        self.amount.setSingleStep(step)
        self.amount.setButtonSymbols(QSpinBox.NoButtons)
        self.amount.setAlignment(Qt.AlignCenter)
        self.amount.setMinimumWidth(78)
        self.box = panel('dimension')
        controls = QHBoxLayout(self.box)
        controls.setContentsMargins(2, 2, 2, 2)
        controls.setSpacing(0)
        less = button('-', self.amount.stepDown)
        more = button('+', self.amount.stepUp)
        less.setAccessibleName('Decrease memory')
        more.setAccessibleName('Increase memory')
        for widget in (less, self.amount, more):
            controls.addWidget(widget)
        self.amount.setValue(stored or default)
        self.amount.setAccessibleName('Custom memory in megabytes')
        self.addStretch()
        self.addWidget(self.box)
        (self.custom if stored else self.default).setChecked(True)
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
        return self.amount.value() if self.custom.isChecked() else 0


class MemoryDialog(QDialog):
    def __init__(self, parent, phone):
        super().__init__(parent)
        self.setWindowTitle('Memory')
        self.setMinimumWidth(456)
        self.setStyleSheet('#dimension:disabled, #dimension QSpinBox:disabled {'
                           'color:#837e76;background:#f4f3f0;}')
        self.phone = phone
        data = memory.load()
        self.initial = (memory.phone_mb(phone, data), memory.engine_mb(data),
                        *memory.storage_mb(phone, data))
        self.board = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 16)
        outer.setSpacing(12)
        outer.addWidget(label(phone.display_name, 'title'))
        self.pages = QStackedWidget()
        group = QButtonGroup(self)
        tabs = QHBoxLayout()
        outer.addLayout(tabs)
        self.ram_tab = button('RAM', lambda: self.pages.setCurrentIndex(0))
        self.storage_tab = button('Storage', lambda: self.pages.setCurrentIndex(1))
        for tab in (self.ram_tab, self.storage_tab):
            tab.setCheckable(True)
            tab.setAutoDefault(False)
            tab.setFocusPolicy(Qt.StrongFocus)
            group.addButton(tab)
            tabs.addWidget(tab, 1)
        self.ram_tab.setChecked(True)
        outer.addWidget(self.pages)

        def page():
            widget = QWidget()
            self.pages.addWidget(widget)
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(0, 3, 0, 0)
            layout.setSpacing(9)
            return layout

        def note(layout, text):
            line = label(text)
            line.setWordWrap(True)
            layout.addWidget(line)

        layout = page()
        default = memory.DEFAULT_MB.get(phone.engine)
        if default is None:
            note(layout, 'This model has no emulated board yet. Phone RAM is unavailable.')
        elif phone.legacy:
            bank = ' Symbian uses a 64 MB bank.' if phone.engine == 'nokian70' else ''
            if phone.engine == 'nokia6630':
                bank = ' Symbian uses a 32 MB bank.'
            layout.addWidget(label(f'Phone RAM   /   {default} MB (fixed)', 'saved'))
            note(layout, 'The memory layout is fixed for this model.' + bank)
        else:
            layout.addWidget(label('PHONE RAM', 'kicker'))
            self.board = Allocation(self, default, default, memory.MAX_MB, 2, self.initial[0])
            self.board.amount.setAccessibleName('Phone RAM in megabytes')
            layout.addLayout(self.board)
            note(layout, f'{default} to {memory.MAX_MB} MB. Applies the next time you start this phone. '
                 'Symbian reserves some memory for the ROM and system.')
        layout.addSpacing(2)
        layout.addWidget(panel('rule'))
        layout.addWidget(label('ENGINE RAM   /   ALL PHONES', 'kicker'))
        limit = memory.engine_limit()
        self.engine = Allocation(self, memory.ENGINE_DEFAULT, memory.ENGINE_MIN,
                                 limit, 256, self.initial[1])
        self.engine.amount.setAccessibleName('Engine RAM in megabytes')
        layout.addLayout(self.engine)
        note(layout, f'{memory.ENGINE_MIN} to {limit} MB for the local virtual machine. '
             'Close and reopen the emulator to apply changes. '
             'Increasing this value does not add RAM to the phone.')
        layout.addStretch()

        storage = page()

        def volume(title, letter, drive, stored, step):
            storage.addWidget(label(title.upper()+'   /   '+letter+':', 'kicker'))
            if drive is None:
                note(storage, 'Unavailable on this model.')
                return None
            if not drive.maximum:
                capacity = f'About {drive.default} MB before formatting. ' if drive.default else ''
                note(storage, capacity+'The firmware sets the size of this drive.')
                return None
            row = Allocation(self, drive.default, drive.minimum, drive.maximum, step, stored)
            row.amount.setAccessibleName(title+' in megabytes')
            storage.addLayout(row)
            note(storage, f'Custom capacity from {drive.minimum} to {drive.maximum} MB.')
            return row

        c, e = memory.storage_layout(phone)
        self.internal = volume('Internal storage', 'C', c, self.initial[2], 16)
        storage.addWidget(panel('rule'))
        self.external = volume('External storage', 'E', e, self.initial[3], 16 if phone.legacy else 32)
        storage.addStretch()
        if self.internal or self.external:
            note(storage, 'Changing capacity uses a separate volume on the next start. '
                 'Your original files are kept. Select the previous size to get them back.')
        elif not phone.engine:
            note(storage, 'Virtual drives require an emulated board.')
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(button('Cancel', self.reject, 'subtle'))
        self.save_button = button('Save', self.commit, 'primary')
        self.save_button.setMinimumWidth(88)
        self.save_button.setDefault(True)
        actions.addWidget(self.save_button)
        outer.addLayout(actions)

    def storage_values(self):
        return tuple(row.value() if row is not None else 0 for row in (self.internal, self.external))

    def commit(self):
        values = (self.board.value() if self.board else 0, self.engine.value(), *self.storage_values())
        if self.initial != values:
            try:
                memory.save(self.phone, *values)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, 'Memory', 'Could not save memory settings.\n' + str(exc))
                return
        self.accept()
