"""Sliding, phone-specific commands. The header button stays outside the drawer."""
from PySide6.QtCore import QEvent, QEasingCurve, QPoint, QPropertyAnimation, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from .design import night
from PySide6.QtWidgets import (QApplication, QFrame, QLayout, QScrollArea, QToolButton, QVBoxLayout, QWidget)


def menu_icon(opened=False):
    pix = QPixmap(60, 60)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QApplication.palette().windowText().color(), 5, Qt.SolidLine, Qt.RoundCap))
        if opened:
            p.drawLine(13, 13, 47, 47)
            p.drawLine(13, 47, 47, 13)
        else:
            for y in (14, 30, 46):
                p.drawLine(7, y, 53, y)
    return QIcon(pix)


class DrawerItem(QToolButton):
    def __init__(self, parent, child, expandable):
        super().__init__(parent)
        self.child = child
        self.expandable = expandable

    def paintEvent(self, event):
        dark = night()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            active = self.isChecked() and not self.child
            accent = '#ff9c73' if dark else '#a2370e'
            color = accent if active else ('#f2efeb' if dark else '#252321')
            if not self.isEnabled():
                color = '#93908d'
            if active or self.hasFocus() or (self.underMouse() and self.isEnabled()):
                bg = (('#513023' if dark else '#ffe8de') if active else
                      ('#393a41' if dark else '#f1eee9'))
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(bg))
                p.drawRoundedRect(self.rect(), 7, 7)
            right = 32 if self.expandable else 10
            bounds = self.rect().adjusted(33 if self.child else 44, 0, -right, 0)
            text = self.text()
            if self.child and self.defaultAction().isCheckable():
                text = self.defaultAction().text()
                enabled = self.isChecked()
                green = '#62d998' if dark else '#128044'
                red = '#ff8585' if dark else '#bf2929'
                p.setPen(QColor(green if enabled else red))
                p.drawText(bounds, Qt.AlignVCenter | Qt.AlignRight, 'On' if enabled else 'Off')
                bounds.adjust(0, 0, -32, 0)
            p.setPen(QColor(color))
            p.drawText(bounds, Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, bounds.width()))
            if self.child:
                return
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(color), 1.55, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if self.expandable:
                p.save()
                p.translate(self.width()-19, self.height()//2)
                if active:p.rotate(90)
                p.drawPolyline([QPoint(-2,-4), QPoint(2,0), QPoint(-2,4)])
                p.restore()
            p.translate(12, self.height()//2-10)
            def line(*points):
                p.drawPolyline([QPoint(x,y) for x,y in points])
            if text == 'Import ROM':
                line((10,2),(10,13));line((6,9),(10,13),(14,9))
                line((2,12),(2,17),(18,17),(18,12))
            elif text == 'Files':
                line((2,5),(2,17),(18,17),(18,6),(10,6),(8,3),(2,3),(2,5))
            elif text == 'Resources':
                p.drawRoundedRect(4,4,12,12,2,2)
                p.drawRect(8,8,4,4)
                for t in (7,13):
                    for x,y in ((1,4),(16,19)):
                        p.drawLine(t,x,t,y);p.drawLine(x,t,y,t)
            elif text == 'Controls':
                p.drawRoundedRect(1, 4, 18, 13, 2, 2)
                for y in (7, 10):
                    for x in (4, 7, 10, 13, 16):
                        p.drawPoint(x, y)
                p.drawLine(6, 14, 14, 14)
            elif text == 'Hardware':
                for x,y in ((7,4),(13,10),(9,16)):
                    p.drawLine(2,y,x-2,y);p.drawLine(x+2,y,18,y)
                    p.drawEllipse(x-2,y-2,4,4)
            elif text == 'Game Profiler':
                pad = QPainterPath()
                pad.moveTo(6, 4)
                pad.lineTo(14, 4)
                pad.cubicTo(17, 4, 18, 6, 19, 14)
                pad.cubicTo(19.5, 17, 17, 18, 15, 16)
                pad.lineTo(12.5, 13)
                pad.lineTo(7.5, 13)
                pad.lineTo(5, 16)
                pad.cubicTo(3, 18, .5, 17, 1, 14)
                pad.cubicTo(2, 6, 3, 4, 6, 4)
                p.drawPath(pad)
                p.drawLine(4, 9, 8, 9)
                p.drawLine(6, 7, 6, 11)
                p.setPen(QPen(QColor(color), 2.2, Qt.SolidLine, Qt.RoundCap))
                p.drawPoint(12, 10)
                p.drawPoint(15, 8)
            elif text == 'Session Recorder':
                p.drawEllipse(2,2,16,16);p.setBrush(QColor(color));p.drawEllipse(7,7,6,6)
            elif text == 'Developer Options':
                line((5,5),(1,10),(5,15));line((15,5),(19,10),(15,15));p.drawLine(12,3,8,17)
            else:
                p.drawRoundedRect(5,1,10,18,2,2);p.drawLine(9,16,11,16)


class PhoneMenu(QFrame):
    def __init__(self, button, area):
        super().__init__(area)
        self.setObjectName('phoneDrawer')
        self.button = button
        self.opened = False
        self.sections = {}
        self.animation = QPropertyAnimation(self, b'pos', self)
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
        base.setObjectName('drawerItems')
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
        item.setObjectName('command' if child else 'section')
        item.setToolButtonStyle(Qt.ToolButtonTextOnly)
        item.setCursor(Qt.PointingHandCursor)
        item.setMinimumHeight(36 if child else 43)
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
                    item.setText(action.text() + ('    On' if action.isChecked() else '    Off'))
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
            row.toggled.connect(lambda checked: self.show_group(group, checked))

    def show_group(self, group, checked):
        group.setVisible(checked)
        if checked:
            QTimer.singleShot(0, self, lambda: self.reveal(group))

    def reveal(self, group):
        if self.opened and group.isVisible():
            self.scroll.ensureWidgetVisible(group, 0, 10)

    def slide(self, pos):
        area = self.parentWidget()
        # Keep the whole display visible when the window has room for both panels.
        inset = max(0, self.width()+pos.x()) if not self.window().editing and area.width() >= self.width()+250 else 0
        area.layout().setContentsMargins(inset, 0, 0, 0)

    def resize_to_area(self):
        area = self.parentWidget()
        self.resize(min(306, area.width()), area.height())
        self.move(0 if self.opened else -self.width(), 0)
        if self.opened:
            self.slide(self.pos())

    def toggle(self):
        self.set_open(not self.opened)

    def dismiss(self):
        self.set_open(False)

    def set_open(self, opened):
        if self.opened == opened:
            return
        self.animation.stop()
        if opened:
            self.window().release()
            for row, _ in self.sections.values():
                row.setChecked(False)
            self.scroll.verticalScrollBar().setValue(0)
            self.resize_to_area()
            self.show()
            self.raise_()
            QApplication.instance().installEventFilter(self)
        else:
            QApplication.instance().removeEventFilter(self)
            if self.hasFocus() or self.isAncestorOf(QApplication.focusWidget()):
                self.window().face.setFocus()
        self.opened = opened
        self.button.setIcon(menu_icon(opened))
        self.button.setAccessibleName('Close device menu' if opened else 'Device menu')
        self.button.setToolTip(self.button.accessibleName())
        self.animation.setStartValue(self.pos())
        self.animation.setEndValue(QPoint(0 if opened else -self.width(), 0))
        self.animation.start()

    def finished(self):
        if not self.opened:
            self.hide()
        self.slide(self.pos())

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Resize:
            self.resize_to_area()
        if self.opened:
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self.dismiss()
                return True
            if (event.type() == QEvent.MouseButtonPress and isinstance(obj, QWidget)
                    and obj is not self and not self.isAncestorOf(obj)
                    and obj is not self.button and not self.button.isAncestorOf(obj)):
                self.dismiss()
                return obj is self.window().face
        return False
