"""Bundled phone artwork and optional local photos. Saved skins embed their image."""

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QListView,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
)

from .design import button, label
from .devices import ROOT
from .skins import bounds, readImg
from .templates import templateFor

PHOTOS = ROOT.parent / "phone-images"
BUNDLED_SKINS = ROOT / "assets" / "skins"


def _artworkDirs():
    # Keep local replacements ahead of the shipped artwork on existing installs.
    return PHOTOS / "Interfaz", BUNDLED_SKINS


ORIGINALS = {
    "N93-open": "22e4a467-7990-4137-9192-928c1a526a56_2xlarge.png",
    "N93-landscape": "c51a510c-5b22-4cbe-a97f-02b30f7b2799_large.png",
    "N93-camera-90": "f0f10b2e-d857-4675-bef8-bb1e133b793d_large.png",
    "E71": "nokia-e71-mobile-phone-with-32-mp-camera-internati-1796813950559_SKU-0214_0.jpg",
    "N70": "41FoxFQqFLL._AC_.jpg",
    "N95-8GB-closed": "02e3c19b-f853-43d3-8b20-7812b713d190_large.png",
    "3650-blue": "136f8e0e-f890-491a-bd00-2f51dddfdb79_large.png",
    "E72": "1b5fb1ef-d2f7-4e57-996b-ea41b6511b03_2xlarge.png",
    "N95-8GB-keypad": "22450867-acf4-4f60-9361-d048bae8f56a_2xlarge.png",
    "Touch-black": "2cb029f4-ad40-4d78-8170-8140ee252010_2xlarge.png",
    "6600": "327e0d08-fcf4-4a0f-ac82-bc69c18d081e_2xlarge.png",
    "N73": "43ab8678-a863-4bce-af74-e2cc84f1e5b8_2xlarge.png",
    "N95-keypad": "440022ee-1085-45f9-994d-d103e921da6a_2xlarge.png",
    "3250-keypad": "7809c80f-824d-44e9-aa9e-e013d0654dcc_2xlarge.png",
    "Nokia-white": "9e6a52cf-7e40-459b-985d-50cfbcbf9c31_2xlarge.png",
    "N95-media": "a194ce86-1a4b-4229-a1df-9ffb39bd80a7_2xlarge.png",
    "3650-yellow": "a5c6db5b-2d6b-4bb6-a0bc-bd16cb58ea66_2xlarge.png",
    "N95-closed": "a85e1959-f494-4563-9feb-a968b8dbfc1e_2xlarge.png",
    "5800-burgundy": "ae106fcb-0628-4728-a2f8-a8e0b0f4f72d_2xlarge.png",
    "5800-silver": "c99b193d-47c9-4b8b-9cff-60f8897fec05_2xlarge.png",
    "Nokia-grey-slider": "dc1aaab9-282a-4445-8187-f5a90347e0a5_2xlarge.png",
    "3250-media": "e702ce78-c53b-4cb0-9fc0-a7405ba3b948_2xlarge.png",
    "N-Gage": "e86fb65c-be7c-4e08-9272-480848f40684_2xlarge.png",
    "N-Gage-QD": "fc1216df-6be8-45c8-a0e1-5a238c1c8231_2xlarge.png",
}
VIEWS = {
    "RM-159": ("Keypad", "Media", "Closed"),
    "RM-320": ("Keypad", "Media", "Closed"),
    "RM-38": ("Keypad", "Media"),
    "RM-55": ("Open", "Landscape", "Camera 90"),
}
DEFAULTS = {
    "RM-84": "N70",
    "RM-159": "N95",
    "RM-320": "N95-8GB",
    "NHL-10": "6600",
    "RM-38": "3250",
    "RM-132": "N73",
    "RM-356": "5800-burgundy",
    "NEM-4": "N-Gage",
    "RH-29": "N-Gage-QD",
    "NHL-8": "3650-blue",
    "RM-1": "Nokia-white",
    "NHL-2NA": "Nokia-grey-slider",
    "RM-530": "E72",
    "RM-807": "Touch-black",
    "RM-346": "E71",
    "RM-55": "N93",
}


def mainView(phone):
    return VIEWS.get(phone.boardCode, ("Keypad",))[0]


def preferred(phone, view):
    phone = phone.template or phone
    name = DEFAULTS.get(phone.code)
    if name and phone.code in VIEWS:
        if view == "Keypad":
            view = mainView(phone)
        name = name + ("-" + view.lower().replace(" ", "-"))
    return name


def regions(path, phone):
    phone = phone.template or phone
    from .generated import generatedTemplateFor

    if phone.code == "RM-84":
        from .n70 import n70TemplateFor

        return n70TemplateFor(path, phone)
    if phone.code in ("NEM-4", "RH-29"):
        from .landscape import landscapeTemplateFor

        return landscapeTemplateFor(path, phone)
    if phone.title in ("3650", "6630"):
        from .classic import classicTemplateFor

        return classicTemplateFor(path, phone)
    if phone.title in ("7650", "808 PureView"):
        from .slider import sliderTemplateFor

        return sliderTemplateFor(path, phone)
    if phone.code == "RM-55":
        from .fold import foldTemplate

        return foldTemplate(path)
    if phone.title in ("E71", "E72"):
        from .keyboard import keyboardTemplateFor

        return keyboardTemplateFor(path, phone)
    if phone.title in ("3250", "N73", "5800 XpressMusic"):
        from .originals import originalsTemplateFor

        return generatedTemplateFor(path, phone) or originalsTemplateFor(path, phone)
    return templateFor(path, phone) or generatedTemplateFor(path, phone)


def defaultPhoto(phone, view, *, bundledOnly=False):
    name = preferred(phone, view)
    if not name:
        return None
    if bundledOnly:
        choices = [BUNDLED_SKINS / (name + ".png")]
    else:
        choices = [folder / (name + ".png") for folder in _artworkDirs()]
        if name in ORIGINALS:
            choices.append(PHOTOS / ORIGINALS[name])
    for path in choices:
        if path.is_file():
            zones = regions(path, phone)
            if zones:
                return path, zones
    if bundledOnly:
        raise ValueError("The default skin for this view is missing or damaged.")
    return None


# Pixel measurements of the mapped library pairs, excluding transparent
# padding and shadows (alpha > 160). The N70 original has a white background.
# Each row gives original body W,H, Interfaz body W,H and original LCD W,H.
_PROPORTIONS = {
    "3250-keypad": (442, 916, 680, 1345, 308, 364),
    "3250-media": (443, 917, 662, 1350, 308, 364),
    "3650-blue": (216, 486, 593, 1344, 132, 156),
    "3650-yellow": (430, 972, 611, 1353, 263, 309),
    "5800-burgundy": (433, 918, 698, 1461, 335, 589),
    "5800-silver": (450, 952, 677, 1419, 346, 611),
    "6600": (557, 1040, 717, 1352, 338, 394),
    "E72": (537, 1039, 700, 1349, 449, 334),
    "N-Gage": (1043, 545, 1417, 727, 274, 324),
    "N-Gage-QD": (938, 543, 1469, 849, 284, 336),
    "N70": (345, 708, 752, 1562, 227, 269),
    "N73": (472, 1038, 596, 1338, 360, 472),
    "N95-keypad": (428, 1017, 614, 1387, 326, 435),
    "N95-media": (425, 871, 697, 1380, 325, 430),
    "N95-closed": (468, 850, 760, 1329, 357, 474),
    "N95-8GB-keypad": (467, 1114, 610, 1441, 376, 498),
    "N95-8GB-closed": (293, 539, 744, 1373, 237, 315),
    "Nokia-grey-slider": (364, 1016, 477, 1301, 230, 270),
    "Nokia-white": (559, 1032, 729, 1339, 319, 387),
    "Touch-black": (493, 1006, 636, 1309, 397, 717),
}


def readPhoto(path, zones):
    """Match both the body and LCD of a mapped Interfaz photo to the original."""
    path = Path(path)
    image = readImg(path)
    measurements = _PROPORTIONS.get(path.stem)
    if not measurements or path.parent not in _artworkDirs() or "display" not in zones:
        return image, zones
    originalWidth, originalHeight, bodyWidth, bodyHeight, layoutWidth, layoutHeight = measurements
    sourceWidth, sourceHeight = image.width(), image.height()
    display = bounds(zones["display"])
    top, bottom = round(display.top() * sourceHeight), round(display.bottom() * sourceHeight)
    lcd = round(display.width() * sourceWidth * layoutHeight / layoutWidth)
    # Adjust the screen band separately. For the 3250 keypad the screen is
    # 482 px tall instead of 561, but the body needs just 64 extra pixels.
    scale = (bodyWidth * originalHeight / originalWidth - lcd) / (bodyHeight - (bottom - top))
    start = round(top * scale)
    end = start + lcd
    height = end + round((sourceHeight - bottom) * scale)
    bands = ((0, top, 0, start), (top, bottom, start, end), (bottom, sourceHeight, end, height))
    result = QImage(sourceWidth, height, QImage.Format_ARGB32_Premultiplied)
    result.fill(Qt.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    for sourceTop, sourceBottom, destinationTop, destinationBottom in bands:
        painter.drawImage(
            QRectF(0, destinationTop, sourceWidth, destinationBottom - destinationTop),
            image,
            QRectF(0, sourceTop, sourceWidth, sourceBottom - sourceTop),
        )
    painter.end()

    def mappedY(positionY):
        position = positionY * sourceHeight
        if position <= top:
            bandIndex = 0
        elif position <= bottom:
            bandIndex = 1
        else:
            bandIndex = 2
        sourceTop, sourceBottom, destinationTop, destinationBottom = bands[bandIndex]
        return (
            destinationTop
            + (position - sourceTop)
            * (destinationBottom - destinationTop)
            / (sourceBottom - sourceTop)
        ) / height

    return result, {
        key: [[positionX, mappedY(positionY)] for positionX, positionY in points]
        for key, points in zones.items()
    }


def catalog(phone, view):
    phone = phone.template or phone
    names = {path: name for name, path in ORIGINALS.items()}
    wanted = preferred(phone, view)
    items = []
    seen = set()
    sources = [(folder, "Interfaz") for folder in _artworkDirs()]
    for directory, kind in [*sources, (PHOTOS, "Original")]:
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            if not path.is_file():
                continue
            if path.suffix.lower() != ".png" and not (kind == "Original" and path.name in names):
                continue
            entry = (kind, path.name.casefold())
            if entry in seen:
                continue
            seen.add(entry)
            name = names.get(path.name, path.stem)
            siblings = phone.code in VIEWS and name.startswith(DEFAULTS[phone.code] + "-")
            if phone.code == "RM-159" and name.startswith("N95-8GB"):
                siblings = False
            variant = phone.code in ("RM-356", "NHL-8") and name.startswith(
                phone.title.split()[0] + "-"
            )
            if name == wanted:
                score = 0
            elif siblings or variant:
                score = 1
            else:
                score = 2
            items.append((score, kind, name, path))
    return sorted(items)


class PhotoCard(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(176, 216)

    def paint(self, painter, opt, index):
        selected = bool(opt.state & QStyle.State_Selected)
        hot = bool(opt.state & QStyle.State_MouseOver)
        painter.save()
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        area = opt.rect.adjusted(5, 5, -5, -5)
        if selected:
            outlineColor = "#FF4800"
            outlineWidth = 2
        else:
            outlineColor = "#dedbd6"
            outlineWidth = 1
        painter.setPen(QPen(QColor(outlineColor), outlineWidth))
        if hot:
            painter.setBrush(QColor("#fff9f5"))
        else:
            painter.setBrush(QColor("#ffffff"))
        painter.drawRoundedRect(area, 8, 8)
        thumbnail = index.data(Qt.UserRole + 1)
        size = thumbnail.size().scaled(area.width() - 14, 147, Qt.KeepAspectRatio)
        painter.drawPixmap(
            area.center().x() - size.width() // 2,
            area.y() + 8 + (147 - size.height()) // 2,
            size.width(),
            size.height(),
            thumbnail,
        )
        painter.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
        painter.setPen(QColor("#252321"))
        title = painter.fontMetrics().elidedText(index.data(), Qt.ElideRight, area.width() - 8)
        painter.drawText(area.adjusted(3, 158, -3, -26), Qt.AlignCenter, title)
        painter.setFont(QFont("Segoe UI", 8))
        if selected:
            painter.setPen(QColor("#a2370e"))
        else:
            painter.setPen(QColor("#67605b"))
        painter.drawText(area.adjusted(2, 177, -2, -6), Qt.AlignCenter, index.data(Qt.UserRole + 2))
        painter.restore()


class Library(QDialog):
    def __init__(self, parent, phone, view):
        super().__init__(parent)
        self.setWindowTitle("Photo library")
        self.resize(793, 613)
        self.entries = catalog(phone, view)
        self.phone = phone
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label(phone.displayName + "   /   " + view, "title"))
        top.addStretch()
        self.source = QComboBox()
        self.source.addItems(["All photos", "Interfaz"])
        if any(kind == "Original" for _, kind, _, _ in self.entries):
            self.source.addItem("Original")
        top.addWidget(self.source)
        layout.addLayout(top)
        self.list = QListWidget()
        self.list.setObjectName("photos")
        self.list.setViewMode(QListView.IconMode)
        self.list.setMovement(QListView.Static)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QListView.ScrollPerPixel)
        self.list.setGridSize(QSize(178, 215))
        self.list.setItemDelegate(PhotoCard(self.list))
        self.list.setWordWrap(True)
        layout.addWidget(self.list, 1)
        bottom = QHBoxLayout()
        self.status = label("")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        bottom.addWidget(button("Cancel", self.reject))
        self.use = button("Use photo", self.accept, "primary")
        bottom.addWidget(self.use)
        layout.addLayout(bottom)
        self.list.currentItemChanged.connect(self.changed)

        def acceptSelectedItem(item):
            return self.accept()

        self.list.itemDoubleClicked.connect(acceptSelectedItem)
        self.source.currentTextChanged.connect(self.fill)
        self.fill()

    def fill(self):
        self.list.clear()
        for _, kind, name, path in self.entries:
            if self.source.currentIndex() and kind != self.source.currentText():
                continue
            reader = QImageReader(str(path))
            size = reader.size()
            if not size.isValid() or size.width() * size.height() > 55_000_000:
                continue
            reader.setScaledSize(size.scaled(308, 316, Qt.KeepAspectRatio))
            photo = reader.read()
            if photo.isNull():
                continue
            title = {
                "Nokia-white": "6630 White",
                "Nokia-grey-slider": "7650 Grey",
                "Touch-black": "Black touchscreen",
                "N93-open": "N93 Open",
                "N93-landscape": "N93 Landscape",
                "N93-camera-90": "N93 Camera 90",
            }.get(name, name)
            item = QListWidgetItem(
                title.replace("-8GB", " 8GB")
                .replace("-keypad", " Keypad")
                .replace("-closed", " Closed")
                .replace("-media", " Media")
            )
            item.setData(Qt.UserRole + 1, QPixmap.fromImage(photo))
            item.setData(Qt.UserRole + 2, kind)
            item.setData(Qt.UserRole, str(path))
            item.setToolTip(path.name)
            self.list.addItem(item)
        self.use.setEnabled(self.list.count() > 0)
        if self.list.count():
            self.list.setCurrentRow(0)
        else:
            self.status.setText(
                "No photos found in phone-images. Use Choose front photo to browse."
            )

    def changed(self, item):
        if not item:
            return
        self.path = Path(item.data(Qt.UserRole))
        zones = regions(self.path, self.phone)
        if zones:
            self.status.setText(str(len(zones)) + " editable regions included.")
        else:
            self.status.setText("This photo needs a new key map for the selected phone.")
