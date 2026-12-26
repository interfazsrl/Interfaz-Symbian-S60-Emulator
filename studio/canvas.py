import copy
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QRadialGradient, QTransform
from PySide6.QtWidgets import QLabel, QWidget

from .design import night
from .skins import DEFAULT_SIZE, bounds, makePolygon, rect


class Face(QWidget):
    changed = Signal()
    selected = Signal(str)
    key = Signal(str, bool)
    touch = Signal(int, int, bool)
    hint = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self._background = QImage()
        self._backgroundKey = None
        self.fullScreen = False
        self.setMinimumSize(250, 360)
        self.turn = False
        self.n95Landscape = None
        self.rotation = 0
        self.mode = "play"
        self.shape = "rect"
        self.target = "display"
        self.zoom = 1.0
        self.pan = QPointF()
        self.drag = None
        self.drawing = []
        self.history = []
        self.skinSize = DEFAULT_SIZE
        self.down = set()
        self.mousekey = ""
        self.image = QImage()
        self.frame = QImage()
        self.pendingFrame = False
        self.framesShown = 0
        self.fpsValue = 0.0
        self.fps = QLabel(self)
        self.fps.setAlignment(Qt.AlignCenter)
        self.fps.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.fps.setStyleSheet(
            "background:rgba(255,254,250,224);color:#322e2b;"
            'border:1px solid #dedbd6;border-radius:6px;font:600 9pt "Segoe UI";'
        )
        self.fps.setFixedSize(72, 26)
        self.fps.hide()
        self.zones = {}
        self.angles = {}
        self.native = (240, 320)
        self.caption = "POWER OFF"
        self.touchEnabled = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fps.move(self.width() - self.fps.width() - 14, 14)

    def startFps(self, now):
        self.framesShown = 0
        self.fpsValue = 0.0
        self.pendingFrame = False
        self.sampleTime = now
        self.fps.setText("0 FPS")
        self.fps.show()

    def updateFps(self, now):
        elapsed = now - self.sampleTime
        if elapsed > 0:
            self.fpsValue = self.framesShown / elapsed
            self.fps.setText(f"{self.fpsValue:.0f} FPS")
            self.framesShown = 0
            self.sampleTime = now

    def load(self, imageToDraw, zones, size=DEFAULT_SIZE, angles=None):
        self.image = imageToDraw
        self.zones = zones
        self.angles = dict(angles or {})
        self.skinSize = size
        self.history = []
        self.drawing = []
        self.drag = None
        self.fit()

    def setFrame(self, imageToDraw):
        self.frame = imageToDraw
        if "display" in self.zones:
            # Include fractional edge pixels and any bars left by a change in orientation.
            lcd = self.region("display").boundingRect()
            self.update(lcd.toAlignedRect().adjusted(-1, -1, 1, 1))

    def setSkinSize(self, width, height):
        if self.skinSize == (width, height):
            return
        self.cancel()
        self.remember()
        self.skinSize = (width, height)
        self.changed.emit()
        self.update()

    def setAngle(self, angle):
        if self.target not in self.zones or self.angles.get(self.target, 0) == angle:
            return
        self.cancel()
        self.remember()
        if angle:
            self.angles[self.target] = angle
        else:
            self.angles.pop(self.target, None)
        self.changed.emit()
        self.update()

    def fit(self):
        self.pan = QPointF()
        self.zoom = 1.0
        self.update()

    def setTarget(self, keyCode):
        self.cancel()
        self.target = keyCode
        self.update()

    def quarters(self, *, lcd=False):
        # The N95 media keys go on the left (-90), but its portrait
        # framebuffer needs +90. Keep that offset relative to the bezel.
        if self.mode == "play":
            bezel = (self.rotation - int(self.turn)) % 4
        else:
            bezel = 0
        # A left turn can trigger the same native LCD orientation even
        # with the keypad open. A portrait app must keep its original axes.
        if self.n95Landscape is None:
            flip = self.turn
        else:
            flip = self.n95Landscape and bezel == 3
        if lcd and flip:
            return (bezel + 2) % 4
        else:
            return bezel

    def turned(self):
        return bool(self.quarters() % 2)

    def unrotate(self, positionX, positionY, limit, *, lcd=False):
        quarterTurns = self.quarters(lcd=lcd)
        if quarterTurns == 1:
            return positionY, limit - positionX
        if quarterTurns == 2:
            return limit - positionX, limit - positionY
        if quarterTurns == 3:
            return limit - positionY, positionX
        return positionX, positionY

    def skinBounds(self):
        imageWidth, imageHeight = self.image.width(), self.image.height()
        width, height = imageWidth * self.skinSize[0] / 100, imageHeight * self.skinSize[1] / 100
        if self.turned():
            imageWidth, imageHeight, width, height = imageHeight, imageWidth, height, width
        # Percentages refer to the upright photo. Downscale oversized skins as a
        # whole so their controls remain reachable until the user zooms in.
        scaleFactor = self.zoom * min(
            (self.width() - 24) / max(1, imageWidth, width),
            (self.height() - 36) / max(1, imageHeight, height),
        )
        return QRectF(
            (self.width() - width * scaleFactor) / 2 + self.pan.x(),
            (self.height() - height * scaleFactor) / 2 + self.pan.y(),
            width * scaleFactor,
            height * scaleFactor,
        )

    def normal(self, point):
        skinGeometry = self.skinBounds()
        positionX = max(0.0, min(1.0, (point.x() - skinGeometry.x()) / skinGeometry.width()))
        positionY = max(0.0, min(1.0, (point.y() - skinGeometry.y()) / skinGeometry.height()))
        return list(self.unrotate(positionX, positionY, 1.0))

    def skinTransform(self):
        positionX, positionY, width, height = self.skinBounds().getRect()
        quarterTurns = self.quarters()
        if quarterTurns == 1:
            return QTransform(0, height, -width, 0, positionX + width, positionY)
        if quarterTurns == 2:
            return QTransform(-width, 0, 0, -height, positionX + width, positionY + height)
        if quarterTurns == 3:
            return QTransform(0, -height, width, 0, positionX, positionY + height)
        return QTransform(width, 0, 0, height, positionX, positionY)

    def local(self, coordinates):
        return self.skinTransform().map(QPointF(*coordinates))

    def frameRect(self, displayBounds):
        if self.frame.isNull():
            return displayBounds
        width, height = self.frame.width(), self.frame.height()
        if self.turned():
            width, height = height, width
        scale = min(displayBounds.width() / width, displayBounds.height() / height)
        destinationPath = QRectF(0, 0, width * scale, height * scale)
        destinationPath.moveCenter(displayBounds.center())
        return destinationPath

    def drawImage(self, painter, bounds, imageToDraw, *, lcd=False):
        painter.save()
        displayBounds = bounds
        quarterTurns = self.quarters(lcd=lcd)
        if quarterTurns:
            painter.translate(bounds.center())
            painter.rotate(90 * quarterTurns)
            width, height = bounds.width(), bounds.height()
            if quarterTurns % 2:
                width, height = height, width
            displayBounds = QRectF(-width / 2, -height / 2, width, height)
        painter.drawImage(displayBounds, imageToDraw)
        painter.restore()

    def points(self, vertices):
        return self.skinTransform().map(makePolygon(vertices))

    def regionTransform(self, key, center):
        # Rotate in pixels, after scaling. A turn in normalised coordinates
        # would distort the outline on any non-square photo.
        return (
            QTransform()
            .translate(center.x(), center.y())
            .rotate(self.angles.get(key, 0))
            .translate(-center.x(), -center.y())
        )

    def region(self, key):
        shape = self.points(self.zones[key])
        if key not in self.angles:
            return shape
        return self.regionTransform(key, shape.boundingRect().center()).map(shape)

    def editPoint(self, position, original):
        if self.target in self.angles:
            pivot = self.skinTransform().map(bounds(original).center())
            position = self.regionTransform(self.target, pivot).inverted()[0].map(position)
        return self.normal(position)

    def recenter(self, original, edited):
        # A vertex edit can move the pivot. Keep all untouched vertices
        # fixed on the photo by compensating for that shift in the base map.
        if self.target not in self.angles:
            return edited
        transform = self.skinTransform()
        pivot = transform.map(bounds(original).center())
        center = bounds(edited).center()
        rotated = self.regionTransform(self.target, pivot).map(transform.map(center))
        delta = transform.inverted()[0].map(rotated) - center
        shifted = [
            [positionX + delta.x(), positionY + delta.y()] for positionX, positionY in edited
        ]
        if any(
            coordinate < -1e-9 or coordinate > 1 + 1e-9 for pair in shifted for coordinate in pair
        ):
            return None
        return [[min(1.0, max(0.0, coordinate)) for coordinate in pair] for pair in shifted]

    def drawBackground(self, painter, geometry):
        if self.fullScreen:
            painter.fillRect(self.rect().adjusted(0, 0, 1, 1), Qt.black)
        else:
            self.drawGradient(painter)
        if not self.image.isNull():
            self.drawImage(painter, geometry, self.image)

    def drawGradient(self, painter):
        backgroundGradient = QRadialGradient(
            self.width() / 2, self.height() * 0.48, max(self.height(), self.width()) * 0.76
        )
        if night():
            topColor = "#383940"
        else:
            topColor = "#fffcf8"
        backgroundGradient.setColorAt(0, QColor(topColor))
        if night():
            bottomColor = "#18191d"
        else:
            bottomColor = "#e6e3df"
        backgroundGradient.setColorAt(1, QColor(bottomColor))
        painter.fillRect(self.rect().adjusted(0, 0, 1, 1), backgroundGradient)

    def paintEvent(self, event):
        displayPainter = QPainter(self)
        # One viewport-sized layer, even at maximum zoom. Skin edits, panning,
        # rotation and moving to another DPI all change the cache key.
        skinGeometry = self.skinBounds()
        pixelRatio = self.devicePixelRatioF()
        key = (
            self.image.cacheKey(),
            self.size(),
            skinGeometry,
            self.quarters(),
            pixelRatio,
            night(),
            self.fullScreen,
        )
        hints = QPainter.Antialiasing | QPainter.SmoothPixmapTransform
        if self._backgroundKey != key:
            layer = QImage(
                math.ceil(self.width() * pixelRatio),
                math.ceil(self.height() * pixelRatio),
                QImage.Format_RGB32,
            )
            if not layer.isNull():
                layer.setDevicePixelRatio(pixelRatio)
                painter = QPainter(layer)
                painter.setRenderHints(hints)
                self.drawBackground(painter, skinGeometry)
                painter.end()
                self._background = layer
                self._backgroundKey = key
        if self._backgroundKey == key:
            displayPainter.drawImage(0, 0, self._background)
        else:
            displayPainter.setRenderHints(hints)
            self.drawBackground(displayPainter, skinGeometry)
        displayPainter.setRenderHints(hints)
        if self.image.isNull():
            displayPainter.end()
            return
        if "display" in self.zones:
            displayBounds = self.points(self.zones["display"]).boundingRect()
            displayPainter.save()
            if "display" in self.angles:
                displayPainter.setTransform(
                    self.regionTransform("display", displayBounds.center()), True
                )
            displayPainter.fillRect(displayBounds, QColor("#101010"))
            if not self.frame.isNull():
                self.drawImage(displayPainter, self.frameRect(displayBounds), self.frame, lcd=True)
                # Count a new guest frame once, even when Qt merges several
                # updates or repaints the skin without receiving a new frame.
                if self.pendingFrame and event.region().intersects(
                    displayPainter.transform().mapRect(displayBounds).toAlignedRect()
                ):
                    self.framesShown = self.framesShown + 1
                    self.pendingFrame = False
            elif self.mode != "edit":
                displayPainter.setPen(QColor("#d4d2ce"))
                displayPainter.setFont(QFont("Segoe UI", 9, 600))
                displayPainter.drawText(
                    displayBounds, Qt.AlignCenter | Qt.TextWordWrap, self.caption
                )
            displayPainter.restore()
        if self.mode != "edit":
            displayPainter.end()
            return
        for keyCode in self.zones:
            active = keyCode in self.down
            focus = keyCode == self.target
            shape = self.region(keyCode)
            if active or focus:
                color = QColor("#FF4800")
            else:
                color = QColor("#e9d8c8")
            if active or focus:
                outlineWidth = 2
            else:
                outlineWidth = 1
            displayPainter.setPen(QPen(color, outlineWidth))
            if active:
                fillOpacity = 96
            elif focus:
                fillOpacity = 40
            else:
                fillOpacity = 16
            color.setAlpha(fillOpacity)
            displayPainter.setBrush(color)
            displayPainter.drawPolygon(shape)
            if focus and self.mode == "edit":
                displayPainter.setPen(QPen(QColor("#632408"), 1))
                displayPainter.setBrush(QColor("#FF7c42"))
                if len(shape) <= 16:
                    radius = 3.8
                else:
                    radius = 2.7
                for vertex in shape:
                    displayPainter.drawEllipse(vertex, radius, radius)
        if self.drawing:
            points = self.points(self.drawing)
            displayPainter.setPen(QPen(QColor("#FF4800"), 1.8, Qt.DashLine))
            displayPainter.setBrush(QColor(255, 72, 0, 65))
            if self.shape == "poly":
                displayPainter.drawPolyline(points)
                for coordinate in points:
                    displayPainter.drawEllipse(coordinate, 4, 4)
            else:
                displayPainter.drawPolygon(points)
        displayPainter.end()

    def remember(self):
        self.history = (
            self.history + [(copy.deepcopy(self.zones), self.skinSize, self.angles.copy())]
        )[-60:]

    def undo(self):
        self.cancel()
        if self.history:
            self.zones, self.skinSize, self.angles = self.history.pop()
            self.changed.emit()
            self.update()

    def cancel(self):
        if self.drag and self.drag[0] in ("move", "vertex", "corner") and self.history:
            self.zones, self.skinSize, self.angles = self.history.pop()
        self.drag = None
        self.drawing = []
        self.update()

    def removeZone(self):
        self.cancel()
        if self.target in self.zones:
            self.remember()
            del self.zones[self.target]
            self.angles.pop(self.target, None)
            self.changed.emit()
            self.update()

    def hit(self, point):
        for keyCode in reversed(self.zones):
            if keyCode != "display" and self.region(keyCode).containsPoint(point, Qt.OddEvenFill):
                return keyCode
        if "display" in self.zones and self.region("display").containsPoint(point, Qt.OddEvenFill):
            return "display"
        return ""

    def sendTouch(self, position, isDown):
        displayBounds = self.frameRect(self.points(self.zones["display"]).boundingRect())
        if displayBounds.isEmpty():
            return
        if "display" in self.angles:
            position = (
                self.regionTransform("display", displayBounds.center()).inverted()[0].map(position)
            )
        # Measure from the center to keep a centered tap exact on fractional skin bounds.
        delta = position - displayBounds.center()
        positionX, positionY = [
            round(32767 * max(0, min(1, 0.5 + fraction)))
            for fraction in (delta.x() / displayBounds.width(), delta.y() / displayBounds.height())
        ]
        positionX, positionY = self.unrotate(positionX, positionY, 32767, lcd=True)
        self.lastTouch = (positionX, positionY)
        self.touch.emit(positionX, positionY, isDown)

    def mousePressEvent(self, event):
        self.setFocus()
        pressPoint = event.position()
        if event.button() == Qt.MiddleButton or (
            event.button() == Qt.RightButton and not self.drawing
        ):
            self.drag = ("pan", pressPoint - self.pan)
            self.setCursor(Qt.ClosedHandCursor)
            return
        if event.button() == Qt.RightButton:
            self.finishPolygon()
            return
        if event.button() != Qt.LeftButton:
            return
        keyCode = self.hit(pressPoint)
        if not keyCode and not self.skinBounds().adjusted(-3, -3, 3, 3).contains(pressPoint):
            if self.mode != "edit" or self.shape != "move" or self.target not in self.angles:
                return
        if self.mode != "edit":
            self.mousekey = keyCode
            if keyCode == "display":
                if self.touchEnabled:
                    self.sendTouch(pressPoint, True)
                else:
                    self.hint.emit("This phone has no touchscreen. Use the keypad.")
            elif keyCode:
                self.key.emit(keyCode, True)
            return
        if self.shape == "move":
            current = self.zones.get(self.target)
            if current:
                distance, index = min(
                    ((pressPoint - regionPoint).manhattanLength(), index)
                    for index, regionPoint in enumerate(self.region(self.target))
                )
                if distance < 10:
                    if event.modifiers() & Qt.AltModifier and self.target != "display":
                        reduced = current[:index] + current[index + 1 :]
                        if (
                            len(reduced) >= 3
                            and min(bounds(reduced).width(), bounds(reduced).height()) > 0.003
                        ):
                            reduced = self.recenter(current, reduced)
                            if reduced:
                                self.remember()
                                self.zones[self.target] = reduced
                                self.changed.emit()
                                self.update()
                        return
                    self.remember()
                    if self.target == "display":
                        kind = "corner"
                    else:
                        kind = "vertex"
                    self.drag = (kind, pressPoint, current, index)
                    return
            if keyCode:
                self.selected.emit(keyCode)
                self.remember()
                self.drag = ("move", pressPoint, self.zones[keyCode], -1)
            return
        normalizedPoint = self.normal(pressPoint)
        if self.shape == "poly" and self.target != "display":
            if (
                len(self.drawing) >= 3
                and (self.local(self.drawing[0]) - pressPoint).manhattanLength() < 10
            ):
                self.finishPolygon()
                return
            if len(self.drawing) < 128:
                self.drawing.append(normalizedPoint)
        else:
            self.drag = ("draw", normalizedPoint)
            self.drawing = []
        self.update()

    def finishPolygon(self):
        if self.shape == "poly" and len(self.drawing) >= 3:
            self.commit()

    def commit(self):
        vertices = self.drawing
        self.drawing = []
        if len(vertices) >= 3 and min(bounds(vertices).width(), bounds(vertices).height()) > 0.003:
            self.remember()
            self.zones[self.target] = vertices
            self.angles.pop(self.target, None)
            self.changed.emit()
        self.update()

    def mouseMoveEvent(self, event):
        position = event.position()
        if self.mousekey == "display" and self.touchEnabled:
            self.sendTouch(position, True)
        if not self.drag:
            if self.mode == "edit":
                if self.shape == "move":
                    cursorShape = Qt.OpenHandCursor
                else:
                    cursorShape = Qt.CrossCursor
            elif self.hit(position):
                cursorShape = Qt.PointingHandCursor
            else:
                cursorShape = Qt.ArrowCursor
            self.setCursor(cursorShape)
            return
        kind, start, *dragDetails = self.drag
        if kind == "pan":
            self.pan = position - start
            self.update()
            return
        if kind == "draw":
            positionX, positionY = self.normal(position)
            offsetX = positionX - start[0]
            offsetY = positionY - start[1]
            self.drawing = rect(
                min(positionX, start[0]),
                min(positionY, start[1]),
                abs(offsetX),
                abs(offsetY),
                self.shape == "ellipse" and self.target != "display",
            )
        else:
            old, itemIndex = dragDetails
            regionBounds = bounds(old)
            if kind == "move":
                # Rotated edges can extend beyond the photo. Use unclipped
                # mouse deltas, then constrain only the stored coordinates.
                delta = position - start
                skinGeometry = self.skinBounds()
                offsetX = delta.x() / skinGeometry.width()
                offsetY = delta.y() / skinGeometry.height()
                offsetX = max(-regionBounds.left(), min(1 - regionBounds.right(), offsetX))
                offsetY = max(-regionBounds.top(), min(1 - regionBounds.bottom(), offsetY))
                new = [
                    [max(0, min(1, originalX + offsetX)), max(0, min(1, originalY + offsetY))]
                    for originalX, originalY in old
                ]
            else:
                positionX, positionY = self.editPoint(position, old)
                if kind == "corner":
                    if itemIndex in (0, 3):
                        oppositeX = regionBounds.right()
                    else:
                        oppositeX = regionBounds.left()
                    if itemIndex < 2:
                        oppositeY = regionBounds.bottom()
                    else:
                        oppositeY = regionBounds.top()
                    if min(abs(oppositeX - positionX), abs(oppositeY - positionY)) < 0.004:
                        return
                    new = rect(
                        min(positionX, oppositeX),
                        min(positionY, oppositeY),
                        abs(positionX - oppositeX),
                        abs(positionY - oppositeY),
                    )
                else:
                    new = old[:]
                    new[itemIndex] = [positionX, positionY]
                new = self.recenter(old, new)
            if new and min(bounds(new).width(), bounds(new).height()) > 0.003:
                self.zones[self.target] = new
        self.update()

    def mouseReleaseEvent(self, event):
        key = self.mousekey
        self.mousekey = ""
        if key == "display":
            if self.touchEnabled:
                self.sendTouch(event.position(), False)
        elif key:
            self.key.emit(key, False)
        if self.drag:
            what = self.drag[0]
            self.drag = None
            if what == "draw":
                self.commit()
            elif what != "pan":
                if self.history and self.zones == self.history[-1][0]:
                    self.history.pop()
                else:
                    self.changed.emit()
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.mode == "edit" and self.shape == "poly":
            self.finishPolygon()
        elif self.mode == "edit" and self.shape == "move" and event.button() == Qt.LeftButton:
            self.cancel()
            polygonPoints = self.zones.get(self.target, [])
            if self.target == "display" or not polygonPoints or len(polygonPoints) >= 128:
                return
            # Work in screen pixels so the hit tolerance stays constant at any zoom.
            position = event.position()
            best = 9.0
            insert = None
            vertices = self.region(self.target)
            if any((vertex - position).manhattanLength() < 6 for vertex in vertices):
                return
            for index, segmentEnd in enumerate(vertices):
                segmentStart = vertices[index - 1]
                directionVector = segmentEnd - segmentStart
                length2 = QPointF.dotProduct(directionVector, directionVector)
                if length2 < 1:
                    continue
                projection = QPointF.dotProduct(position - segmentStart, directionVector) / length2
                if not 0 < projection < 1:
                    continue
                point = segmentStart + projection * directionVector
                distance = (position - point).manhattanLength()
                if distance < best:
                    best = distance
                    insert = (index, self.editPoint(point, polygonPoints))
            if insert:
                self.remember()
                polygonPoints.insert(*insert)
                self.changed.emit()
                self.update()
        else:
            self.mousePressEvent(event)

    def wheelEvent(self, event):
        if not self.skinBounds().contains(event.position()):
            return
        anchor = self.normal(event.position())
        self.zoom = max(1.0, min(8.0, self.zoom * 1.16 ** (event.angleDelta().y() / 120)))
        anchorOffset = event.position() - self.local(anchor)
        self.pan.setX(self.pan.x() + anchorOffset.x())
        self.pan.setY(self.pan.y() + anchorOffset.y())
        if self.zoom == 1:
            self.pan = QPointF()
        self.update()
