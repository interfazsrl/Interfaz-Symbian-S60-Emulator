"""Small phone-list images. No source file is opened by the list delegate."""

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PySide6.QtGui import QBitmap, QIcon, QPixmap, QRegion, QTransform

from .devices import PHONES
from .library import defaultPhoto, mainView, readPhoto
from .skins import DEFAULT_SIZE, savedSkin


def skinIcon(image, size=DEFAULT_SIZE, turned=False):
    """Remove transparent margins at thumbnail resolution and retain the skin's proportions."""
    if image.isNull():
        return QIcon()
    small = image.scaled(192, 192, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if small.hasAlphaChannel():
        mask = QBitmap.fromImage(small.createAlphaMask(Qt.ThresholdAlphaDither))
        bounds = QRegion(mask).boundingRect()
        if not bounds.isEmpty():
            small = small.copy(bounds.adjusted(-1, -1, 1, 1).intersected(small.rect()))
    if turned:
        small = small.transformed(QTransform().rotate(-90))
        size = size[::-1]
    target = QSize(small.width() * size[0], small.height() * size[1]).scaled(
        152, 184, Qt.KeepAspectRatio
    )
    preview = small.scaled(target, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return QIcon(QPixmap.fromImage(preview))


def keypadIcon(phone):
    if phone.skin.exists():
        try:
            saved = savedSkin(phone, phone.skin)
            if saved:
                return skinIcon(saved[0], saved[2])
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # Opening this model in the editor reports a damaged saved skin.
            pass
    photo = defaultPhoto(phone, mainView(phone))
    if photo:
        try:
            image, _ = readPhoto(*photo)
            return skinIcon(image)
        except (OSError, ValueError):
            pass
    return QIcon()


class SkinThumbnails(QObject):
    def __init__(self, view, editor):
        super().__init__(view)
        self.view = view
        self.editor = editor
        self.keypads = {}
        self.current = None
        self.signature = None
        editor.previewChanged.connect(self.refresh)
        # Decode at most one photo per turn so the first phone can be shown immediately.
        self.pending = iter(enumerate(PHONES))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.prepare)
        view.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and len(self.keypads) < len(PHONES):
            self.timer.start(0)
        elif event.type() == QEvent.Hide:
            self.timer.stop()
        return False

    def prepare(self):
        for row, phone in self.pending:
            if row not in self.keypads:
                icon = self.keypads[row] = keypadIcon(phone)
                if row != self.current:
                    self.view.item(row).setIcon(icon)
                return
        self.timer.stop()

    def inserted(self, row):
        """A new profile can sort before a cached or currently displayed phone."""
        self.keypads = {index + (index >= row): icon for index, icon in self.keypads.items()}
        if self.current is not None and self.current >= row:
            self.current = self.current + 1
        self.signature = None
        self.pending = iter(enumerate(PHONES))
        if self.view.isVisible():
            self.timer.start(0)

    def refresh(self):
        face = self.editor.face
        row = PHONES.index(self.editor.model)
        if self.current is not None and row != self.current:
            self.view.item(self.current).setIcon(self.keypads[self.current])
        self.current = row
        # A temporary viewing angle should not change the stored keypad preview.
        turned = face.turn and face.mode == "play"
        signature = (
            row,
            self.editor.view,
            self.editor.hasPhoto,
            face.image.cacheKey(),
            face.skinSize,
            turned,
        )
        if signature == self.signature:
            return
        self.signature = signature
        if self.editor.hasPhoto:
            icon = skinIcon(face.image, face.skinSize, turned)
        else:
            icon = QIcon()
        if self.editor.view == mainView(self.editor.model):
            self.keypads[row] = icon
        self.view.item(row).setIcon(icon)
