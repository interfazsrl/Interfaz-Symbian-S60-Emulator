"""Sliding, phone-specific commands. The header button stays outside the drawer."""

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLayout,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .design import night


def menuIcon(opened=False):
    pixmap = QPixmap(60, 60)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(
            QPen(QApplication.palette().windowText().color(), 5, Qt.SolidLine, Qt.RoundCap)
        )
        if opened:
            painter.drawLine(13, 13, 47, 47)
            painter.drawLine(13, 47, 47, 13)
        else:
            for positionY in (14, 30, 46):
                painter.drawLine(7, positionY, 53, positionY)
    return QIcon(pixmap)


class DrawerItem(QToolButton):
    def __init__(self, parent, child, expandable):
        super().__init__(parent)
        self.child = child
        self.expandable = expandable

    def paintEvent(self, event):
        dark = night()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            active = self.isChecked() and not self.child
            if dark:
                accent = "#ff9c73"
            else:
                accent = "#a2370e"
            if active:
                color = accent
            elif dark:
                color = "#f2efeb"
            else:
                color = "#252321"
            if not self.isEnabled():
                color = "#93908d"
            if active or self.hasFocus() or (self.underMouse() and self.isEnabled()):
                if active:
                    if dark:
                        backgroundColor = "#513023"
                    else:
                        backgroundColor = "#ffe8de"
                elif dark:
                    backgroundColor = "#393a41"
                else:
                    backgroundColor = "#f1eee9"
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(backgroundColor))
                painter.drawRoundedRect(self.rect(), 7, 7)
            if self.expandable:
                right = 32
            else:
                right = 10
            if self.child:
                leftMargin = 33
            else:
                leftMargin = 44
            bounds = self.rect().adjusted(leftMargin, 0, -right, 0)
            text = self.text()
            if self.child and self.defaultAction().isCheckable():
                text = self.defaultAction().text()
                enabled = self.isChecked()
                if dark:
                    green = "#62d998"
                else:
                    green = "#128044"
                if dark:
                    red = "#ff8585"
                else:
                    red = "#bf2929"
                if enabled:
                    painter.setPen(QColor(green))
                else:
                    painter.setPen(QColor(red))
                if enabled:
                    painter.drawText(bounds, Qt.AlignVCenter | Qt.AlignRight, "On")
                else:
                    painter.drawText(bounds, Qt.AlignVCenter | Qt.AlignRight, "Off")
                bounds.adjust(0, 0, -32, 0)
            painter.setPen(QColor(color))
            painter.drawText(
                bounds,
                Qt.AlignVCenter | Qt.AlignLeft,
                painter.fontMetrics().elidedText(text, Qt.ElideRight, bounds.width()),
            )
            if self.child:
                return
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(color), 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if self.expandable:
                painter.save()
                painter.translate(self.width() - 19, self.height() // 2)
                if active:
                    painter.rotate(90)
                painter.drawPolyline([QPoint(-2, -4), QPoint(2, 0), QPoint(-2, 4)])
                painter.restore()
            painter.translate(12, self.height() // 2 - 10)

            def line(*points):
                painter.drawPolyline(
                    [QPoint(positionX, positionY) for positionX, positionY in points]
                )

            if text == "Import ROM":
                line((10, 2), (10, 13))
                line((6, 9), (10, 13), (14, 9))
                line((2, 12), (2, 17), (18, 17), (18, 12))
            elif text == "Files":
                line((2, 5), (2, 17), (18, 17), (18, 6), (10, 6), (8, 3), (2, 3), (2, 5))
            elif text == "Resources":
                painter.drawRoundedRect(4, 4, 12, 12, 2, 2)
                painter.drawRect(8, 8, 4, 4)
                for lineOffset in (7, 13):
                    for positionX, positionY in ((1, 4), (16, 19)):
                        painter.drawLine(lineOffset, positionX, lineOffset, positionY)
                        painter.drawLine(positionX, lineOffset, positionY, lineOffset)
            elif text == "Controls":
                painter.drawRoundedRect(1, 4, 18, 13, 2, 2)
                for positionY in (7, 10):
                    for positionX in (4, 7, 10, 13, 16):
                        painter.drawPoint(positionX, positionY)
                painter.drawLine(6, 14, 14, 14)
            elif text == "Hardware":
                for positionX, positionY in ((7, 4), (13, 10), (9, 16)):
                    painter.drawLine(2, positionY, positionX - 2, positionY)
                    painter.drawLine(positionX + 2, positionY, 18, positionY)
                    painter.drawEllipse(positionX - 2, positionY - 2, 4, 4)
            elif text == "Game Profiler":
                pad = QPainterPath()
                pad.moveTo(6, 4)
                pad.lineTo(14, 4)
                pad.cubicTo(17, 4, 18, 6, 19, 14)
                pad.cubicTo(19.5, 17, 17, 18, 15, 16)
                pad.lineTo(12.5, 13)
                pad.lineTo(7.5, 13)
                pad.lineTo(5, 16)
                pad.cubicTo(3, 18, 0.5, 17, 1, 14)
                pad.cubicTo(2, 6, 3, 4, 6, 4)
                painter.drawPath(pad)
                painter.drawLine(4, 9, 8, 9)
                painter.drawLine(6, 7, 6, 11)
                painter.setPen(QPen(QColor(color), 2.2, Qt.SolidLine, Qt.RoundCap))
                painter.drawPoint(12, 10)
                painter.drawPoint(15, 8)
            elif text == "Session Recorder":
                painter.drawEllipse(2, 2, 16, 16)
                painter.setBrush(QColor(color))
                painter.drawEllipse(7, 7, 6, 6)
            elif text == "Developer Options":
                line((5, 5), (1, 10), (5, 15))
                line((15, 5), (19, 10), (15, 15))
                painter.drawLine(12, 3, 8, 17)
            else:
                painter.drawRoundedRect(5, 1, 10, 18, 2, 2)
                painter.drawLine(9, 16, 11, 16)


class PhoneMenu(QFrame):
    def __init__(self, button, area):
        super().__init__(area)
        self.setObjectName("phoneDrawer")
        self.button = button
        self.opened = False
        self.sections = {}
        self.animation = QPropertyAnimation(self, b"pos", self)
        self.animation.setDuration(170)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.animation.finished.connect(self.finished)
        self.animation.valueChanged.connect(self.slide)
        self.hide()
        area.installEventFilter(self)
        button.clicked.connect(self.toggle)
        scroll = self.scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        base = QWidget()
        base.setObjectName("drawerItems")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 1, 0)
        layout.addWidget(scroll)
        self.column = QVBoxLayout(base)
        self.column.setSizeConstraint(QLayout.SetMinimumSize)
        self.column.setContentsMargins(12, 14, 12, 14)
        self.column.setSpacing(3)
        self.column.setAlignment(Qt.AlignTop)
        scroll.setWidget(base)

    def row(self, action, child=False):
        item = DrawerItem(self, child, isinstance(action, str))
        if child:
            item.setObjectName("command")
        else:
            item.setObjectName("section")
        item.setToolButtonStyle(Qt.ToolButtonTextOnly)
        item.setCursor(Qt.PointingHandCursor)
        if child:
            item.setMinimumHeight(36)
        else:
            item.setMinimumHeight(43)
        item.setFocusPolicy(Qt.StrongFocus)
        # Labels are elided in paintEvent. A long action must not widen the
        # scroll content or cause ensureWidgetVisible to pan it sideways.
        item.setSizePolicy(item.sizePolicy().Policy.Ignored, item.sizePolicy().Policy.Fixed)
        if isinstance(action, str):
            item.setText(action)
            item.setCheckable(True)
        else:
            item.setDefaultAction(action)

            def sync():
                item.setVisible(action.isVisible())
                if action.isCheckable() and child:
                    if action.isChecked():
                        actionState = "    On"
                    else:
                        actionState = "    Off"
                    item.setText(action.text() + actionState)

            action.changed.connect(sync)
            sync()
            if not (child and action.isCheckable()):
                item.released.connect(self.dismiss)
        return item

    def section(self, name, *actions):
        row = self.row(name)
        self.column.addWidget(row)
        if actions:
            group = QWidget()
            box = QVBoxLayout(group)
            box.setContentsMargins(10, 0, 0, 5)
            box.setSpacing(2)
            for action in actions:
                box.addWidget(self.row(action, True))
            group.hide()
            self.column.addWidget(group)
            self.sections[name] = (row, group)

            def toggleMenuGroup(checked):
                return self.showGroup(group, checked)

            row.toggled.connect(toggleMenuGroup)

    def showGroup(self, group, checked):
        group.setVisible(checked)
        if checked:

            def revealMenuGroup():
                return self.reveal(group)

            QTimer.singleShot(0, self, revealMenuGroup)

    def reveal(self, group):
        if self.opened and group.isVisible():
            self.scroll.ensureWidgetVisible(group, 0, 10)

    def slide(self, position):
        area = self.parentWidget()
        # Keep the whole display visible when the window has room for both panels.
        if not self.window().editing and area.width() >= self.width() + 250:
            inset = max(0, self.width() + position.x())
        else:
            inset = 0
        area.layout().setContentsMargins(inset, 0, 0, 0)

    def resizeToArea(self):
        area = self.parentWidget()
        self.resize(min(306, area.width()), area.height())
        if self.opened:
            self.move(0, 0)
        else:
            self.move((-self.width()), 0)
        if self.opened:
            self.slide(self.pos())

    def toggle(self):
        self.setOpen(not self.opened)

    def dismiss(self):
        self.setOpen(False)

    def setOpen(self, opened):
        if self.opened == opened:
            return
        self.animation.stop()
        if opened:
            self.window().release()
            for row, _ in self.sections.values():
                row.setChecked(False)
            self.scroll.verticalScrollBar().setValue(0)
            self.resizeToArea()
            self.show()
            self.raise_()
            QApplication.instance().installEventFilter(self)
        else:
            QApplication.instance().removeEventFilter(self)
            if self.hasFocus() or self.isAncestorOf(QApplication.focusWidget()):
                self.window().face.setFocus()
        self.opened = opened
        self.button.setIcon(menuIcon(opened))
        if opened:
            self.button.setAccessibleName("Close device menu")
        else:
            self.button.setAccessibleName("Device menu")
        self.button.setToolTip(self.button.accessibleName())
        self.animation.setStartValue(self.pos())
        if opened:
            targetPosition = 0
        else:
            targetPosition = -self.width()
        self.animation.setEndValue(QPoint(targetPosition, 0))
        self.animation.start()

    def finished(self):
        if not self.opened:
            self.hide()
        self.slide(self.pos())

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.resizeToArea()
        if self.opened:
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.dismiss()
                return True
            if (
                event.type() == QEvent.MouseButtonPress
                and isinstance(obj, QWidget)
                and obj is not self
                and not self.isAncestorOf(obj)
                and obj is not self.button
                and not self.button.isAncestorOf(obj)
            ):
                self.dismiss()
                return obj is self.window().face
        return False
