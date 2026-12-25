"""One source of truth for keyboard routing, help and customization."""

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .design import button, label
from .keymap import FLIP_KEYS, GROUPS, KEYS, supported


def _available(phone, action):
    if action in FLIP_KEYS.values():
        return phone.boardCode == "RM-55"
    return action in KEYS and action != "display" and supported(phone, action)


def _assignable(key):
    return (
        type(key) is int
        and 0 < key < int(Qt.Key_unknown)
        and key not in (Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_Tab, Qt.Key_Backtab)
    )


def defaults(phone, common, e72, n93):
    table = {int(key): action for key, action in common.items()}
    if phone.boardCode == "RM-55":
        table.update(
            {int(shortcutKey): FLIP_KEYS[boundAction] for shortcutKey, boundAction in n93.items()}
        )
    if phone.boardCode == "RM-807":
        table[int(Qt.Key_F13)] = "lock"
    if phone.boardCode == "RM-530":
        table.update({int(shortcutKey): boundAction for shortcutKey, boundAction in e72.items()})
    if not supported(phone, "f6") and supported(phone, "ret"):
        table[int(Qt.Key_Return)] = table[int(Qt.Key_Enter)] = "ret"
    return {key: action for key, action in table.items() if _available(phone, action)}


def _keys(mapping, action):
    return [shortcutKey for shortcutKey, value in mapping.items() if value == action]


def saveMap(settings, phone, base, bindings):
    # Persist changed actions, including an explicit empty list for an action
    # that lost its last key. Otherwise a later reassignment revives it.
    changed = {}
    for action in sorted(set(bindings.values()) | set(base.values())):
        keys = _keys(bindings, action)
        if set(keys) != set(_keys(base, action)):
            changed[action] = keys
    name = "keys/" + phone.profileId
    if changed:
        settings.setValue(name, json.dumps(changed))
    else:
        settings.remove(name)
    settings.sync()


def loadMap(settings, phone, base):
    try:
        custom = json.loads(settings.value("keys/" + phone.profileId, "{}"))
        if not isinstance(custom, dict):
            return base.copy()
    except (ValueError, TypeError):
        return base.copy()
    valid, overridden = {}, set()
    for action, keys in custom.items():
        if not _available(phone, action):
            continue
        if type(keys) is int:  # Previous single-key settings
            keys = [keys]
        if not isinstance(keys, list) or not all(
            _assignable(shortcutKey) and shortcutKey not in valid for shortcutKey in keys
        ):
            continue
        overridden.add(action)
        valid.update(dict.fromkeys(keys, action))
    return {
        **{
            shortcutKey: boundAction
            for shortcutKey, boundAction in base.items()
            if boundAction not in overridden
        },
        **valid,
    }


def keyNames(mapping, action):
    return "  /  ".join(
        QKeySequence(key).toString(QKeySequence.NativeText)
        for key, value in mapping.items()
        if value == action
    )


class KeyboardDialog(QDialog):
    def __init__(self, host, edit=False):
        super().__init__(host)
        if edit:
            self.setWindowTitle("Keyboard mapping")
        else:
            self.setWindowTitle("Keyboard shortcuts")
        self.resize(550, 595)
        self.setMinimumSize(420, 355)
        self.host = host
        self.base = host.workspace.defaultKeys
        self.bindings = host.workspace.keys.copy()
        self.capturing = None
        self.shiftHeld = False
        self.rows = {}
        self.edit = edit
        body = QVBoxLayout(self)
        body.setContentsMargins(20, 18, 20, 16)
        body.setSpacing(12)
        body.addWidget(label(host.phone.displayName, "title"))
        self.search = search = QLineEdit()
        search.setPlaceholderText("Find a command or key")
        search.setClearButtonEnabled(True)
        body.addWidget(search)
        self.tree = tree = QTreeWidget()
        tree.setHeaderLabels(["Action", "Keyboard"])
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        tree.setWordWrap(True)
        tree.setRootIsDecorated(False)
        tree.setSelectionMode(QAbstractItemView.SingleSelection)
        tree.setStyleSheet("QTreeWidget::item{padding:5px 8px;}")
        body.addWidget(tree, 1)
        names = dict(KEYS)
        names.update(f6="OK / Select", f7="Right softkey / Back")
        names.update({shortcutKey: boundAction for boundAction, shortcutKey in FLIP_KEYS.items()})
        groups = dict(GROUPS)
        if host.phone.boardCode == "RM-55":
            groups["Flip"] = tuple(FLIP_KEYS.values())
        for title, commands in groups.items():
            items = [
                shortcutKey
                for shortcutKey in commands
                if _available(host.phone, shortcutKey)
                and (edit or shortcutKey in self.bindings.values())
            ]
            if not items:
                continue
            group = QTreeWidgetItem(tree, [title.upper()])
            group.setFlags(Qt.ItemIsEnabled)
            group.setFirstColumnSpanned(True)
            font = group.font(0)
            font.setBold(True)
            group.setFont(0, font)
            for shortcutKey in items:
                item = QTreeWidgetItem(group, [names[shortcutKey]])
                item.setData(0, Qt.UserRole, shortcutKey)
                self.rows[shortcutKey] = item
        if not edit:
            group = QTreeWidgetItem(tree, ["EMULATOR"])
            group.setFlags(Qt.ItemIsEnabled)
            for act in (host.rotateRight, host.rotateLeft, host.resetRotation, host.screenLock):
                if act is host.screenLock and host.phone.boardCode != "RM-807":
                    continue
                QTreeWidgetItem(group, [act.text(), act.shortcut().toString()])
        tree.expandAll()
        self.refresh()
        search.textChanged.connect(self.filter)
        buttons = QHBoxLayout()
        if edit:
            self.feedback = label("", "saved")
            self.feedback.setWordWrap(True)
            self.feedback.hide()
            body.addWidget(self.feedback)
            buttons.addWidget(button("Reset defaults", self.reset))
            buttons.addStretch()
            self.assign = button("Assign key", self.capture)
            buttons.addWidget(self.assign)
            buttons.addWidget(button("Cancel", self.reject, "subtle"))
            buttons.addWidget(button("Save", self.save, "primary"))
            self.assign.setEnabled(False)
            tree.currentItemChanged.connect(self.changed)

            def captureSelectedShortcut(*_):
                return self.capture()

            tree.itemDoubleClicked.connect(captureSelectedShortcut)
        else:
            buttons.addStretch()
            buttons.addWidget(button("Close", self.accept, "primary"))
        body.addLayout(buttons)

    def changed(self, item, old):
        self.finishCapture()
        self.assign.setEnabled(bool(item and item.data(0, Qt.UserRole)))

    def finishCapture(self, message=""):
        self.capturing = None
        self.shiftHeld = False
        self.assign.setText("Assign key")
        self.feedback.setText(message)
        self.feedback.setVisible(bool(message))

    def refresh(self):
        for shortcutKey, item in self.rows.items():
            names = keyNames(self.bindings, shortcutKey)
            item.setText(1, names or "—")
            item.setToolTip(1, names)
        self.filter(self.search.text())

    def filter(self, text):
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            shown = False
            for childIndex in range(group.childCount()):
                item = group.child(childIndex)
                match = (
                    text.casefold()
                    in " ".join((group.text(0), item.text(0), item.text(1))).casefold()
                )
                item.setHidden(not match)
                shown = shown | match
            group.setHidden(not shown)
            group.setExpanded(True)
        selected = self.tree.currentItem()
        if self.edit and selected and selected.isHidden():
            self.tree.setCurrentItem(None)

    def capture(self):
        if self.capturing:
            self.finishCapture()
            return
        item = self.tree.currentItem()
        if item:
            self.capturing = item.data(0, Qt.UserRole)
        else:
            self.capturing = None
        if self.capturing:
            self.assign.setText("Cancel key")
            self.feedback.setText("Press a key")
            self.feedback.show()
            self.setFocus(Qt.OtherFocusReason)

    def keyReleaseEvent(self, event):
        if self.capturing and self.shiftHeld and event.key() == Qt.Key_Shift:
            self.bind(int(Qt.Key_Shift))
            return
        super().keyReleaseEvent(event)

    def keyPressEvent(self, event):
        if not self.capturing:
            return super().keyPressEvent(event)
        if event.isAutoRepeat():
            return
        key = event.key()
        self.shiftHeld = False
        if not _assignable(key) or event.modifiers() & (
            Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier
        ):
            self.feedback.setText("Use a single key")
            return
        if key == Qt.Key_Shift:
            self.shiftHeld = True
            return
        self.bind(key)

    def bind(self, key):
        action = self.capturing
        other = self.bindings.get(key)
        if not action or action == other:
            self.finishCapture()
            return
        previous = _keys(self.bindings, action)
        message = ""
        if other and len(_keys(self.bindings, other)) == 1:
            title = self.rows[other].text(0)
            if previous:
                # Swap rather than discarding existing letter or navigation keys.
                self.bindings[previous[0]] = other
                message = (
                    title
                    + " moved to "
                    + QKeySequence(previous[0]).toString(QKeySequence.NativeText)
                )
            elif (
                QMessageBox.question(
                    self,
                    "Reassign key",
                    "Remove the key from " + title + "?",
                    QMessageBox.Yes | QMessageBox.Cancel,
                    QMessageBox.Cancel,
                )
                != QMessageBox.Yes
            ):
                self.finishCapture()
                return
        self.bindings = {
            shortcutKey: boundAction
            for shortcutKey, boundAction in self.bindings.items()
            if boundAction != action
        }
        self.bindings[key] = action
        self.finishCapture(message)
        self.refresh()
        self.tree.setFocus()

    def reset(self):
        self.finishCapture()
        self.bindings = self.base.copy()
        self.refresh()

    def save(self):
        saveMap(self.host.layoutSettings, self.host.phone, self.base, self.bindings)
        self.host.workspace.keys = loadMap(self.host.layoutSettings, self.host.phone, self.base)
        self.accept()
