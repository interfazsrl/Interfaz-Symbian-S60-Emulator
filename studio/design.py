from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QStyle, QStyledItemDelegate

from .devices import PHONES, ROOT

STYLE = """
QWidget { color: #252321; font: 10pt "Segoe UI"; }
QMainWindow, #main {background: #f3f2ef;}
#side,#inspector {background:#fffefa;}
QSplitter#phonePanels::handle:horizontal {background:#dedbd6;}
QSplitter#phonePanels::handle:horizontal:hover {background:#FF4800;}
#inspector {border-left:1px solid #dedbd6;}
#top {border-bottom:1px solid #dedbd6;background:#fffefa;}
#bottom {border-top:1px solid #dad8d4;background:#fffefa;}
#title {font: 600 15pt "Segoe UI"; color:#1c1917;}
#brand {font: 700 14pt "Segoe UI";}
#version {font: 600 9pt "Segoe UI";color:#a2370e;}
#helpSide {background:#f6f4f1;}
QSplitter#helpSplit::handle:horizontal {background:#e8e5e0;}
QSplitter#helpSplit::handle:horizontal:hover {background:#FF4800;}
QDialog QListWidget#helpTopics {border:none;background:transparent;outline:none;}
QListWidget#helpTopics::item {border-radius:7px;padding:10px 9px;margin:1px 0;}
QListWidget#helpTopics::item:hover {background:#efece8;}
QDialog QListWidget#helpTopics::item:selected {color:#a2370e;background:#ffe8de;}
#stepNumber {color:#a2370e;background:#ffe8de;border-radius:12px;font:600 10pt "Segoe UI";}
#stepHeading {font:600 11pt "Segoe UI";}
#stepText {color:#504943;}
#small {font: 9pt "Segoe UI";color:#625f5b;}
#files {background:#f4f2ee;color:#2d2b28;font:10pt "Consolas";padding:12px;border:1px solid #e6e1d9;border-radius:6px;}
#kicker {font: 600 8pt "Segoe UI";color:#726d66;letter-spacing:1px;}
#saved {color:#a2370e; font: 600 9pt "Segoe UI";}
#dimension {border:1px solid #d9d4cd;border-radius:7px;background:#ffffff;}
#dimension QSpinBox {border:none;background:#ffffff;padding:2px;font-weight:600;}
#dimension QSpinBox:focus {background:#fff2ea;}
#dimension QPushButton {border:none;border-radius:5px;background:transparent;padding:0;min-width:24px;min-height:28px;color:#625f5b;font:600 12pt "Segoe UI";}
#dimension QPushButton:hover {background:#fff2ea;color:#a2370e;}
#inspector QPushButton#sizeReset {padding:3px 4px;background:transparent;border:none;color:#a2370e;font:600 9pt "Segoe UI";}
#inspector QPushButton#sizeReset:disabled {color:#928d86;}
#inspector QPushButton#sizeReset:hover:enabled {background:#fff2ea;}
QPushButton, QComboBox, QLineEdit {border:1px solid #d9d4cd;border-radius:7px;background:#ffffff;padding:7px 10px;}
QPushButton {font-weight:600;}
QPushButton:hover, QComboBox:hover {background:#fff2ea;border:1px solid #e5a487}
QPushButton:checked {background:#FF4800;color:#ffffff;border-color:#FF4800;}
QPushButton:disabled {background:#f4f3f0;color:#9a9691;border-color:#e1dfdb;}
QPushButton#primary:enabled {background:#FF4800;border-color:#FF4800;color:#ffffff;}
QPushButton#primary:hover {background:#FF4800;border-color:#bf3600;color:#ffffff;}
QPushButton#stop {background:#33302d;color:#ffffff;border-color:#33302d;}
QPushButton#subtle {background:transparent;border-color:transparent;color:#5c5752;}
QPushButton#subtle:hover {background:#f1eee9;}
QListWidget{outline:none;border:none;background:transparent;}
QLineEdit{background:#f6f5f2;color:#1d1b19;}
QComboBox::drop-down{border:none;width:24px;}
QComboBox::down-arrow{image:url("DOWN_ICON");width:10px;height:7px;}
QComboBox QAbstractItemView {background:#ffffff;selection-background-color:#FF4800;selection-color:#ffffff;outline:0;}
QToolTip{color:#fff;background:#342d29;padding:4px;}
QScrollArea{border:none;background:transparent;}
QScrollBar:vertical{background:transparent;width:6px;margin:0;}
QScrollBar::handle:vertical{background:#cbc6c0;border-radius:3px;min-height:20px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QMessageBox, QDialog{background:#fffefa;}
QFileDialog QAbstractItemView, QDialog QListView, QDialog QTreeView, QMenu {
  color:#252321; background-color:#ffffff;alternate-background-color:#fbf9f6;
  selection-background-color:#FF4800;selection-color:white;border:1px solid #dedbd6;
}
QFileDialog QTreeView::item, QFileDialog QListView::item {min-height:23px;}
QFileDialog QAbstractItemView QLineEdit {
    padding: 0 2px;
    border-radius: 2px;
}
QFileDialog QAbstractItemView::item:selected, QMenu::item:selected {color:white;background:#FF4800;}
QFileDialog QHeaderView, QHeaderView::section {color:#302d29;background:#f3f1ed;}
QHeaderView::section {padding:5px;border:none;border-right:1px solid #dedbd6;border-bottom:1px solid #dedbd6;}
QFileDialog QToolButton {background:#fffefa;color:#252321;border:1px solid transparent;padding:4px;}
QFileDialog QToolButton:hover, QFileDialog QToolButton:checked {background:#ffeade;border:1px solid #e8cdbf;border-radius:4px;}
QDialog QLineEdit, QDialog QDoubleSpinBox, QDialog QSpinBox {background:white;color:#252321;}
QMenu::item {padding:6px 21px;}
QListWidget#photos {background:#f4f2ee;border-radius:9px;padding:5px;border:1px solid #e6e3dd;}
QFrame#rule{background:#e3e1dd;max-height:1px;}
"""
STYLE = (
    STYLE
    + """
QMenuBar {background:#fffefa; border-bottom:1px solid #dedbd6; padding:3px 6px;}
QMenuBar::item {background:transparent; padding:5px 12px; border-radius:5px;}
QMenuBar::item:selected, QMenuBar::item:pressed {background:#ffe8de;color:#a2370e;}
QMenu {padding:5px;}
QMenu::item {padding:7px 30px 7px 24px; border-radius:4px;}
QMenu::item:disabled {color:#928d86;}
QMenu::separator {background:#dedbd6; margin:4px 8px; height:1px;}
#phoneDrawer {background:#fffefa;border-right:1px solid #dedbd6;}
#drawerItems {background:#fffefa;}
#phoneDrawer QToolButton {text-align:left;background:transparent;border:0;border-radius:7px;padding:5px 12px;}
#phoneDrawer #section {font:600 10pt "Segoe UI";}
#phoneDrawer #command {color:#504943;}
#phoneDrawer QToolButton:disabled {color:#928d86;}
#phoneDrawer QToolButton:focus, #phoneDrawer QToolButton:hover:enabled {background:#f1eee9;}
#phoneDrawer QToolButton#section:checked {background:#ffe8de;color:#a2370e;}
QPlainTextEdit, QTextBrowser {background:#ffffff; border:1px solid #dedbd6; border-radius:6px; padding:6px;}
QTabWidget::pane {border:1px solid #dedbd6;border-radius:6px;}
QTabBar::tab {padding:8px 14px; background:transparent;}
QTabBar::tab:selected {border-bottom:2px solid #FF4800;}
"""
)


def night():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    return bool(app and app.property("nightMode"))


def themeCss(css, dark=None):
    import re

    if dark is None:
        useDarkTheme = night()
    else:
        useDarkTheme = dark
    if not useDarkTheme:
        return css

    def replace(match):
        prefix, value = match.groups()
        color = QColor(value)
        if value.lower() in ("#ff4800", "#bf3600", "transparent"):
            return match.group()
        if prefix.strip().lower().startswith("color"):
            if color.red() - color.blue() > 54:
                value = "#ff9c73"
            elif color.green() - color.red() > 45:
                value = "#62d998"
            elif color.lightness() >= 137 and color.lightness() < 210:
                value = "#9b9ba0"
            elif 80 < color.lightness() < 137:
                value = "#c9c8c6"
            else:
                value = "#f4f3f2"
        elif "border" in prefix.lower():
            value = "#47484c"
        elif color.lightness() > 200:
            if color.red() - color.blue() > 23:
                value = "#513023"
            elif value.lower() == "#fffefa":
                value = "#232428"
            elif color.lightness() > 248:
                value = "#303137"
            elif color.lightness() > 239:
                value = "#1d1e22"
            else:
                value = "#393a41"
        else:
            value = "#494a52"
        return prefix + value

    return re.sub(
        r"((?:color|background(?:-color)?|border(?:-\w+)?)\s*:\s*(?:\d+px solid )?)(#[a-fA-F0-9]{6}\b|white\b)",
        replace,
        css,
    )


def applyStyle(app, dark=False):
    app.setProperty("nightMode", dark)
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    if hasattr(app.styleHints(), "setColorScheme"):
        if dark:
            colorScheme = Qt.ColorScheme.Dark
        else:
            colorScheme = Qt.ColorScheme.Light
        app.styleHints().setColorScheme(colorScheme)
    palette = QPalette()
    for role, hexcode in {
        QPalette.Window: "#fffefa",
        QPalette.WindowText: "#252321",
        QPalette.Base: "#ffffff",
        QPalette.AlternateBase: "#f7f5f2",
        QPalette.Text: "#252321",
        QPalette.Button: "#faf9f7",
        QPalette.ButtonText: "#252321",
        QPalette.BrightText: "#ffffff",
        QPalette.Highlight: "#FF4800",
        QPalette.HighlightedText: "#ffffff",
        QPalette.PlaceholderText: "#76716b",
        QPalette.Link: "#a2370e",
        QPalette.Light: "#ffffff",
        QPalette.Mid: "#d8d5d0",
        QPalette.Midlight: "#f1efeb",
        QPalette.Dark: "#8a837c",
        QPalette.ToolTipBase: "#342d29",
        QPalette.ToolTipText: "#ffffff",
    }.items():
        palette.setColor(role, QColor(hexcode))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor("#928d86"))
    if dark:
        for role in (QPalette.Base, QPalette.Window, QPalette.Button, QPalette.AlternateBase):
            if role == QPalette.Window:
                backgroundColor = "#232428"
            else:
                backgroundColor = "#303137"
            palette.setColor(role, QColor(backgroundColor))
        for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
            palette.setColor(role, QColor("#f4f3f2"))
        palette.setColor(QPalette.PlaceholderText, QColor("#acaab1"))
        palette.setColor(QPalette.Link, QColor("#ff9c73"))
    app.setPalette(palette)
    app.setStyleSheet(
        themeCss(STYLE).replace("DOWN_ICON", (ROOT / "assets" / "down.xpm").as_posix())
    )


def label(text, role="small"):
    widget = QLabel(text)
    widget.setObjectName(role)
    widget.setTextFormat(Qt.PlainText)
    return widget


def button(text, callback, role=""):
    widget = QPushButton(text)
    widget.setObjectName(role)
    widget.setCursor(Qt.PointingHandCursor)
    widget.setFocusPolicy(Qt.NoFocus)
    widget.clicked.connect(callback)
    return widget


def panel(panelName):
    panelFrame = QFrame()
    panelFrame.setObjectName(panelName)
    return panelFrame


def icon():
    # Keep the original symbol sharp at fractional Windows display scales.
    imageData = QPixmap(256, 256)
    imageData.fill(Qt.transparent)
    symbol = QPixmap(str(ROOT / "assets" / "interfaz-a.png"))
    painter = QPainter(imageData)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#000000"))
    painter.drawEllipse(QRectF(1, 1, 254, 254))
    painter.drawPixmap(QRectF(12, 5, 232, 232), symbol, QRectF(symbol.rect()))
    painter.end()
    return imageData


class PhoneItem(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return QSize(156, 55)

    def paint(self, painter, opt, index):
        phone = PHONES[index.row()]
        isSelected = bool(opt.state & QStyle.State_Selected)
        hot = bool(opt.state & QStyle.State_MouseOver)
        dark = night()
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        itemBounds = opt.rect.adjusted(0, 1, -1, -1)
        painter.setPen(Qt.NoPen)
        if isSelected or hot:
            if dark:
                if isSelected:
                    fillColor = "#513023"
                else:
                    fillColor = "#35363c"
            elif isSelected:
                fillColor = "#ffe8de"
            else:
                fillColor = "#f1f0eb"
            painter.setBrush(QColor(fillColor))
            painter.drawRoundedRect(itemBounds, 8, 8)
        positionX, positionY = itemBounds.left() + 12, itemBounds.center().y()
        if dark:
            if isSelected:
                labelColor = "#ff9c73"
            else:
                labelColor = "#c6c5cc"
        elif isSelected:
            labelColor = "#ae3507"
        else:
            labelColor = "#6c6661"
        accentColor = QColor(labelColor)
        picture = index.data(Qt.DecorationRole)
        if picture and not picture.isNull():
            picture.paint(
                painter, QRect(itemBounds.left() + 2, positionY - 23, 38, 46), Qt.AlignCenter
            )
        else:
            painter.setPen(QPen(accentColor, 1.3))
            painter.setBrush(Qt.NoBrush)
            wide = phone.size[0] > phone.size[1]
            if wide:
                panelFrame = 18
            else:
                panelFrame = 14
            painter.drawRoundedRect(QRectF(positionX, positionY - 12, panelFrame, 25), 3, 3)
            painter.setBrush(accentColor)
            painter.setPen(Qt.NoPen)
            if phone.touch:
                indicatorHeight = 16
            else:
                indicatorHeight = 10
            painter.drawRoundedRect(
                QRectF(positionX + 3, positionY - 9, panelFrame - 6, indicatorHeight),
                1,
                1,
            )
            if phone.touch:
                painter.drawEllipse(QPointF(positionX + 7, positionY + 10), 1, 1)
            else:
                for lineOffset in (5, 8):
                    for barIndex in (0, 1, 2):
                        painter.drawEllipse(
                            QPointF(
                                positionX + panelFrame / 2 + (barIndex - 1) * 3,
                                positionY + lineOffset,
                            ),
                            0.85,
                            0.85,
                        )
        painter.setPen(opt.palette.windowText().color())
        painter.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        if phone.state.is_file():
            reservedWidth = 26
        else:
            reservedWidth = 6
        room = max(0, itemBounds.width() - 42 - reservedWidth)
        painter.drawText(
            positionX + 30,
            positionY - 1,
            painter.fontMetrics().elidedText(phone.title, Qt.ElideRight, room),
        )
        painter.setPen(accentColor)
        painter.setFont(QFont("Segoe UI", 8))
        painter.drawText(
            positionX + 30,
            positionY + 15,
            painter.fontMetrics().elidedText(
                phone.code + "   /   " + phone.edition, Qt.ElideRight, room
            ),
        )
        if phone.state.is_file():
            center = itemBounds.right() - 13
            painter.setPen(Qt.NoPen)
            if self.parent() and self.parent().property("runningPhone") == phone.code:
                painter.setBrush(QColor("#FF4800"))
                painter.drawEllipse(QPointF(center, positionY), 3.4, 3.4)
            else:
                painter.setBrush(QColor("#18864B"))
                painter.drawPolygon(
                    QPolygonF(
                        [
                            QPointF(center - 3.5, positionY - 5.5),
                            QPointF(center + 5.5, positionY),
                            QPointF(center - 3.5, positionY + 5.5),
                        ]
                    )
                )
        painter.restore()
