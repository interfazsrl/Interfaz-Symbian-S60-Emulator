"""User phone definitions. Persist only the label, product code and built-in template."""
from dataclasses import replace
import json
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from . import devices
from .design import button, label
from .skins import save_json
from studio_product import nokia_code, product_code


def new_phone(title, code, base, phones):
    if not all(isinstance(s, str) for s in (title, code, base)):
        raise ValueError('Invalid profile fields.')
    code = product_code(code)
    title = ' '.join(title.split())
    if nokia_code(code):
        title = re.sub(r'^Nokia(?: (?=\S+$)|$)', '', title, flags=re.I)
    if not re.fullmatch(r'[\w][\w .()+-]{0,39}', title):
        raise ValueError('Enter a phone name of up to 40 characters.')
    # Profile filenames and instance names omit the separator.
    if any(p.code.replace('-', '') == code.replace('-', '') for p in phones):
        raise ValueError(f'{code} already has a profile. Choose a different product code.')
    template = next((p for p in devices.BUILTINS if p.code == base and p.engine), None)
    if template is None:
        raise ValueError('Choose a built-in profile as the template.')
    return replace(template, title=title, code=code, template=template, experimental=True)


def _file():
    return devices.DATA / 'custom-profiles.json'


def load_profiles():
    """Keep PHONES in place because list delegates and thumbnails use its indices."""
    phones = list(devices.BUILTINS)
    try:
        rows = json.loads(_file().read_text(encoding='utf-8'))
    except FileNotFoundError:
        rows = []
    if not isinstance(rows, list):
        raise ValueError('Invalid profile list.')
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'title', 'code', 'template'}:
            raise ValueError('Invalid profile definition.')
        phones.append(new_phone(row['title'], row['code'], row['template'], phones))
    devices.PHONES[:] = sorted(phones, key=devices.sort_key)


def add_profile(title, code, base):
    phones = devices.PHONES
    phone = new_phone(title, code, base, phones)
    updated = sorted([*phones, phone], key=devices.sort_key)
    save_json(_file(), [dict(title=p.title, code=p.code, template=p.template.code)
                        for p in updated if p.template])
    phones[:] = updated
    return phone


class ProfileDialog(QDialog):
    def __init__(self, parent, current):
        super().__init__(parent)
        self.phone = None
        self.setWindowTitle('Add profile')
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(9)
        layout.addWidget(label('New phone profile', 'title'))
        self.name = QLineEdit()
        self.name.setMaxLength(46)
        self.name.setPlaceholderText('Brand and model')
        self.code = QLineEdit()
        self.code.setMaxLength(14)
        self.code.setPlaceholderText('RM-505 or GT-I8910')
        self.base = QComboBox()
        for phone in devices.BUILTINS:
            if phone.engine:
                self.base.addItem(f'{phone.display_name}   /   {phone.code}   /   {phone.edition}', phone.code)
        self.base.setCurrentIndex(self.base.findData(current.board_code))
        for title, field in (('Phone name', self.name), ('Product code', self.code),
                             ('Use settings from', self.base)):
            layout.addWidget(label(title))
            field.setAccessibleName(title)
            layout.addWidget(field)
        help_text = label('Choose a phone with similar hardware and firmware files. '
                          'The new profile uses its screen, controls and file mapping. '
                          'Import your own ROM. Boot support depends on compatibility.')
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.error = label('', 'saved')
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = button('Cancel', self.reject, 'subtle')
        self.create = button('Add profile', self.accept, 'primary')
        self.create.setDefault(True)
        for action in (cancel, self.create):
            action.setFocusPolicy(Qt.StrongFocus)
            actions.addWidget(action)
        layout.addLayout(actions)
        self.name.setFocus()

    def accept(self):
        try:
            self.phone = add_profile(self.name.text(), self.code.text(), self.base.currentData())
        except (ValueError, OSError) as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        super().accept()
