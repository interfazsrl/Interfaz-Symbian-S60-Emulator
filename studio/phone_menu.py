"""Phone actions anchored to the header button."""
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QMenu


class PhoneMenu(QMenu):
    def __init__(self, button):
        super().__init__(button)
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setWindowFlag(Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setToolTipsVisible(True)
        self.setMinimumWidth(326)
        self.setStyleSheet("""
            QMenu {padding:22px 12px 14px; border:none; background:transparent;}
            QMenu::item {padding:8px 18px; border-radius:5px;}
            QMenu::item:selected:enabled {background:#FF4800; color:white;}
            QMenu::item:disabled {color:#958e86;}
            QMenu::separator {height:1px; margin:5px; background:#e6e1d9;}
        """)

    def anchor(self):
        button = self.parentWidget()
        return button.mapToGlobal(QPoint(button.width() // 2, button.height()))

    def showEvent(self, event):
        super().showEvent(event)
        target = self.anchor()
        screen = QGuiApplication.screenAt(target) or self.parentWidget().screen()
        area = screen.availableGeometry()
        x = target.x() + 76 - self.width()
        x = max(area.left(), min(x, area.right() + 1 - self.width()))
        y = max(area.top(), min(target.y(), area.bottom() + 1 - self.height()))
        self.move(x, y)

    def paintEvent(self, event):
        # Use the final window position so the tip stays centered at screen edges.
        tip = self.mapFromGlobal(self.anchor())
        panel = QPainterPath()
        panel.addRoundedRect(QRectF(self.rect()).adjusted(6.5, 15.5, -6.5, -8.5), 9, 9)
        if tip.y() <= 0 and 26 <= tip.x() <= self.width() - 26:
            pointer = QPainterPath()
            pointer.moveTo(tip.x() - 12, 17)
            pointer.lineTo(tip.x(), 4)
            pointer.lineTo(tip.x() + 12, 17)
            pointer.closeSubpath()
            panel = panel.united(pointer)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            shadow = panel.translated(QPointF(0, 2))
            for width in (12, 8, 4):
                painter.setPen(QPen(QColor(48, 36, 24, 9), width))
                painter.drawPath(shadow)
            painter.setPen(QColor('#d9d4cd'))
            painter.setBrush(QColor('#fffefa'))
            painter.drawPath(panel)
        super().paintEvent(event)
