"""User phone definitions. Persist only the label, product code and built-in template."""

import json
import re
from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QLineEdit, QVBoxLayout

from studio_product import nokiaCode, productCode

from . import devices
from .design import button, label
from .skins import saveJson


def newPhone(title, code, base, phones):
    if not all(isinstance(profileField, str) for profileField in (title, code, base)):
        raise ValueError("Invalid profile fields.")
    code = productCode(code)
    title = " ".join(title.split())
    if nokiaCode(code):
        title = re.sub(r"^Nokia(?: (?=\S+$)|$)", "", title, flags=re.I)
    if not re.fullmatch(r"[\w][\w .()+-]{0,39}", title):
        raise ValueError("Enter a phone name of up to 40 characters.")
    # Profile filenames and instance names omit the separator.
    if any(
        candidateProfile.code.replace("-", "") == code.replace("-", "")
        for candidateProfile in phones
    ):
        raise ValueError(f"{code} already has a profile. Choose a different product code.")
    template = next(
        (
            candidateProfile
            for candidateProfile in devices.BUILTINS
            if candidateProfile.code == base and candidateProfile.engine
        ),
        None,
    )
    if template is None:
        raise ValueError("Choose a built-in profile as the template.")
    return replace(template, title=title, code=code, template=template, experimental=True)


def _file():
    return devices.DATA / "custom-profiles.json"


def loadProfiles():
    """Keep PHONES in place because list delegates and thumbnails use its indices."""
    phones = list(devices.BUILTINS)
    try:
        rows = json.loads(_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        rows = []
    if not isinstance(rows, list):
        raise ValueError("Invalid profile list.")
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"title", "code", "template"}:
            raise ValueError("Invalid profile definition.")
        phones.append(newPhone(row["title"], row["code"], row["template"], phones))
    devices.PHONES[:] = sorted(phones, key=devices.sortKey)


def addProfile(title, code, base):
    phones = devices.PHONES
    phone = newPhone(title, code, base, phones)
    updated = sorted([*phones, phone], key=devices.sortKey)
    saveJson(
        _file(),
        [
            dict(
                title=candidateProfile.title,
                code=candidateProfile.code,
                template=candidateProfile.template.code,
            )
            for candidateProfile in updated
            if candidateProfile.template
        ],
    )
    phones[:] = updated
    return phone


class ProfileDialog(QDialog):
    def __init__(self, parent, current):
        super().__init__(parent)
        self.phone = None
        self.setWindowTitle("Add profile")
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(9)
        layout.addWidget(label("New phone profile", "title"))
        self.name = QLineEdit()
        self.name.setMaxLength(46)
        self.name.setPlaceholderText("Brand and model")
        self.code = QLineEdit()
        self.code.setMaxLength(14)
        self.code.setPlaceholderText("RM-505 or GT-I8910")
        self.base = QComboBox()
        for phone in devices.BUILTINS:
            if phone.engine:
                self.base.addItem(
                    f"{phone.displayName}   /   {phone.code}   /   {phone.edition}", phone.code
                )
        self.base.setCurrentIndex(self.base.findData(current.boardCode))
        for title, field in (
            ("Phone name", self.name),
            ("Product code", self.code),
            ("Use settings from", self.base),
        ):
            layout.addWidget(label(title))
            field.setAccessibleName(title)
            layout.addWidget(field)
        helpText = label(
            "Choose a phone with similar hardware and firmware files. "
            "The new profile uses its screen, controls and file mapping. "
            "Import your own ROM. Boot support depends on compatibility."
        )
        helpText.setWordWrap(True)
        layout.addWidget(helpText)
        self.error = label("", "saved")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = button("Cancel", self.reject, "subtle")
        self.create = button("Add profile", self.accept, "primary")
        self.create.setDefault(True)
        for action in (cancel, self.create):
            action.setFocusPolicy(Qt.StrongFocus)
            actions.addWidget(action)
        layout.addLayout(actions)
        self.name.setFocus()

    def accept(self):
        try:
            self.phone = addProfile(self.name.text(), self.code.text(), self.base.currentData())
        except (ValueError, OSError) as errorDetails:
            self.error.setText(str(errorDetails))
            self.error.show()
            return
        super().accept()
