"""Skin regions use normalised points and optional clockwise angles in degrees."""

from __future__ import annotations

import base64
import json
import math
import os
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
)

from .keymap import KEYS

DEFAULT_SIZE = (100, 100)
MIN_SIZE, MAX_SIZE = 50, 200


def rect(positionX, positionY, width, height, ellipse=False):
    if ellipse:
        return [
            [
                positionX + width * (1 + math.cos(index * math.pi / 16)) / 2,
                positionY + height * (1 + math.sin(index * math.pi / 16)) / 2,
            ]
            for index in range(32)
        ]
    return [
        [positionX, positionY],
        [positionX + width, positionY],
        [positionX + width, positionY + height],
        [positionX, positionY + height],
    ]


def makePolygon(vertices):
    return QPolygonF([QPointF(*point) for point in vertices])


def bounds(points):
    return makePolygon(points).boundingRect()


def readImg(file):
    reader = QImageReader(str(file))
    reader.setAutoTransform(True)
    dims = reader.size()
    if not dims.isValid() or dims.width() * dims.height() > 55000000:
        raise ValueError("Invalid image or larger than 55 megapixels.")
    imageData = reader.read()
    if imageData.isNull():
        raise ValueError(reader.errorString())
    if max(imageData.width(), imageData.height()) > 3200:
        imageData = imageData.scaled(3200, 3200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return imageData


def encode(imageData):
    bufferData = QBuffer()
    bufferData.open(QIODevice.WriteOnly)
    if not imageData.save(bufferData, "PNG"):
        raise ValueError("Cannot encode the photo.")
    return bytes(bufferData.data().toBase64()).decode("ascii")


def saveJson(file, data):
    targetPath = Path(file)
    targetPath.parent.mkdir(exist_ok=True, parents=True)
    temporaryPath = targetPath.with_suffix(targetPath.suffix + ".tmp")
    temporaryPath.write_text(
        json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
    )
    os.replace(temporaryPath, targetPath)


def loadSkin(file, *, withSize=False, withAngles=False):
    if Path(file).stat().st_size > 65000000:
        raise ValueError("File too large.")
    skinData = json.loads(Path(file).read_text(encoding="utf-8-sig"))
    if skinData.get("schema") != 1 or not isinstance(skinData.get("zones"), dict):
        raise ValueError("Unknown format.")
    size = skinData.get("size", DEFAULT_SIZE)
    if (
        not isinstance(size, (tuple, list))
        or len(size) != 2
        or not all(type(value) is int and MIN_SIZE <= value <= MAX_SIZE for value in size)
    ):
        raise ValueError("Invalid skin width or height.")
    for zoneName, vertices in skinData["zones"].items():
        if (
            zoneName not in KEYS
            or not 3 <= len(vertices) <= 128
            or not all(
                len(point) == 2
                and all(isinstance(value, (float, int)) and 0 <= value <= 1 for value in point)
                for point in vertices
            )
        ):
            raise ValueError("Invalid coordinates for " + zoneName)
        if bounds(vertices).width() < 0.001 or bounds(vertices).height() < 0.001:
            raise ValueError("Region too small.")
    angles = skinData.get("angles", {})
    if not isinstance(angles, dict) or any(
        key not in skinData["zones"]
        or type(angleDegrees) is not int
        or not -359 <= angleDegrees <= 359
        for key, angleDegrees in angles.items()
    ):
        raise ValueError("Invalid region rotation.")
    imageData = QImage.fromData(base64.b64decode(skinData["image"], validate=True), "PNG")
    if imageData.isNull():
        raise ValueError("Missing or damaged image.")
    result = (imageData, skinData["zones"])
    if withSize:
        result = result + (tuple(size),)
    if withAngles:
        result = result + (
            {zoneName: angleDegrees for zoneName, angleDegrees in angles.items() if angleDegrees},
        )
    return result


def savedSkin(phone, path):
    """Older versions also saved the untouched generic drawing as a skin."""
    image, zones, size, angles = loadSkin(path, withSize=True, withAngles=True)
    if size == DEFAULT_SIZE and not angles:
        classic, layout = front(phone.title, *phone.size, phone.touch)
        if (
            zones == layout
            and image.size() == classic.size()
            and image.convertToFormat(classic.format()) == classic
        ):
            return None
    return image, zones, size, angles


def front(model, width, height, touch=False):
    """Draw the default face at 2x; buttons and hit shapes share coordinates."""
    canvasWidth = 340
    displayWidth = 284
    displayHeight = round(displayWidth * height / width)
    navigationTop = 92 + displayHeight
    if touch:
        keypadHeight = 118
    else:
        keypadHeight = 364
    canvasHeight = navigationTop + keypadHeight
    if model.startswith("N-Gage"):
        canvasWidth, canvasHeight = 700, 342
    if model == "E71":
        canvasHeight = navigationTop + 310
    imageData = QImage(canvasWidth * 2, canvasHeight * 2, QImage.Format_ARGB32_Premultiplied)
    imageData.fill(Qt.transparent)
    painter = QPainter(imageData)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.scale(2, 2)
    zones = {}

    def createGradient(gradientStart, gradientEnd, *colors):
        gradient = QLinearGradient(*gradientStart, *gradientEnd)
        for index, gradientColor in enumerate(colors):
            gradient.setColorAt(index / (len(colors) - 1), QColor(gradientColor))
        return gradient

    def box(positionX, positionY, width, height, radius, fillColor, line=None, weight=1):
        if line:
            painter.setPen(QPen(QColor(line), weight))
        else:
            painter.setPen(Qt.NoPen)
        if isinstance(fillColor, str):
            painter.setBrush(QColor(fillColor))
        else:
            painter.setBrush(fillColor)
        painter.drawRoundedRect(QRectF(positionX, positionY, width, height), radius, radius)

    def label(
        positionX, positionY, width, height, labelText, size=13, textColor="#e7e7e7", bold=False
    ):
        labelFont = QFont("Segoe UI")
        labelFont.setPixelSize(size)
        labelFont.setBold(bold)
        painter.setFont(labelFont)
        painter.setPen(QColor(textColor))
        painter.drawText(QRectF(positionX, positionY, width, height), Qt.AlignCenter, labelText)

    def bind(key, positionX, positionY, width, height, oval=False):
        zones[key] = rect(
            positionX / canvasWidth,
            positionY / canvasHeight,
            width / canvasWidth,
            height / canvasHeight,
            oval,
        )

    def button(key, positionX, positionY, width, height, labelText, fillColor="#ececec", size=16):
        bind(key, positionX, positionY, width, height)
        box(
            positionX,
            positionY,
            width,
            height,
            7,
            createGradient(
                (positionX, positionY),
                (positionX, positionY + height),
                "#414141",
                "#262626",
                "#151515",
            ),
            "#5c5c5c",
            0.8,
        )
        label(positionX, positionY, width, height - 3, labelText, size, fillColor, True)

    rim = createGradient(
        (0, 0),
        (canvasWidth, 0),
        "#060606",
        "#8a8a8a",
        "#363636",
        "#131313",
        "#3b3b3b",
        "#9a9a9a",
        "#080808",
    )
    if model.startswith("N-Gage"):
        # A landscape housing with the original portrait LCD in the centre.
        box(1, 12, canvasWidth - 2, canvasHeight - 24, 149, rim, "#555555", 2)
        box(
            8,
            19,
            canvasWidth - 16,
            canvasHeight - 38,
            142,
            createGradient((0, 0), (0, canvasHeight), "#4a4a4a", "#111111", "#242424"),
            "#0b0b0b",
            2,
        )
        box(206, 4, 270, 334, 69, rim, "#171717")
        box(212, 9, 258, 324, 65, "#151515")
        label(235, 16, 212, 29, "N O K I A", 17, "#dddddd", True)
        box(232, 47, 218, 254, 9, "#060606", "#555555")
        bind("display", 237, 51, 208, 246)
        label(265, 300, 152, 28, model.upper(), 14, "#eeeeee", True)
        box(
            40,
            84,
            139,
            139,
            69,
            createGradient((45, 84), (112, 211), "#cecece", "#6d6d6d", "#c3c3c3"),
            "#1a1a1a",
            2,
        )
        for key, positionX, positionY, buttonWidth, buttonHeight in [
            ("left", 42, 132, 43, 43),
            ("right", 134, 132, 43, 43),
            ("up", 88, 86, 43, 43),
            ("down", 88, 178, 43, 43),
        ]:
            button(key, positionX, positionY, buttonWidth, buttonHeight, "")
            box(
                positionX + buttonWidth / 2 - 3,
                positionY + buttonHeight / 2 - 3,
                6,
                6,
                3,
                "#eeeeee",
            )
        button("f6", 87, 131, 45, 45, "OK", "#efefef", 14)
        button("f5", 112, 40, 72, 33, "-")
        button("f7", 486, 43, 64, 33, "-")
        button("f8", 61, 232, 61, 33, "Menu", "#eeeeee", 13)
        button("backspace", 127, 232, 53, 33, "C")
        button("f2", 125, 270, 66, 33, "CALL", "#41e58f", 12)
        button("f3", 489, 267, 66, 33, "END", "#ff6b74", 12)
        for index, keyCode in enumerate(
            ["1", "2", "3", "4", "5", "6", "7", "8", "9", "f9", "0", "f10"]
        ):
            column = index % 3
            row = index // 3
            if keyCode in ("5", "7"):
                keyColor = "#fc9d71"
            else:
                keyColor = "#eeeeee"
            button(
                keyCode,
                482 + column * 54,
                82 + row * 45 + (column - 1) * 3,
                49,
                39,
                KEYS[keyCode],
                keyColor,
                18,
            )
        painter.end()
        return imageData, zones
    if not touch:
        box(14, 150, 312, canvasHeight - 152, 30, rim, "#3d3d3d")
        box(19, 164, 302, canvasHeight - 173, 25, "#131313", "#575757")
        if model == "E71":
            for row, letters in enumerate(("qwertyuiop", "asdfghjkl", "zxcvbnm")):
                for column, keyCode in enumerate(letters):
                    positionX = (canvasWidth - len(letters) * 29) / 2 + column * 29
                    button(
                        keyCode,
                        positionX,
                        navigationTop + 121 + row * 39,
                        27,
                        36,
                        keyCode.upper(),
                        "#f1f1f1",
                        14,
                    )
            for keyCode, positionX, buttonWidth, labelText in [
                ("shift", 28, 54, "Shift"),
                ("f9", 85, 33, "*"),
                ("spc", 121, 96, "Space"),
                ("f10", 220, 33, "#"),
                ("ret", 256, 54, "Enter"),
            ]:
                button(
                    keyCode,
                    positionX,
                    navigationTop + 238,
                    buttonWidth,
                    35,
                    labelText,
                    "#f1f1f1",
                    13,
                )
        if model == "E71":
            keypadCodes = []
        else:
            keypadCodes = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "f9", "0", "f10"]
        for buttonIndex, keyCode in enumerate(keypadCodes):
            positionY = navigationTop + 127 + buttonIndex // 3 * 54
            positionX = 27 + (buttonIndex % 3) * 96
            button(keyCode, positionX, positionY, 93, 50, "")
            label(positionX, positionY - 2, 46, 49, KEYS[keyCode], 22, "#f7f7f7", True)
            label(
                positionX + 38,
                positionY,
                50,
                48,
                ["", "abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz", "+", " ", ""][
                    buttonIndex
                ],
                13,
                "#d7d7d7",
            )
    box(1, 1, canvasWidth - 2, navigationTop + 110, 34, rim, "#5e5e5e")
    box(
        7,
        6,
        canvasWidth - 14,
        navigationTop + 98,
        30,
        createGradient(
            (0, 0), (0, navigationTop + 100), "#393939", "#151515", "#090909", "#292929"
        ),
        "#191919",
    )
    box(13, 11, canvasWidth - 26, navigationTop + 88, 27, "#0f0f0f", "#4a4a4a")
    label(26, 21, 97, 32, model, 13, "#c2c2c2", True)
    box(133, 29, 75, 9, 5, "#050505", "#3e3e3e")
    for index in range(16):
        box(140 + 4 * index, 31, 1, 5, 0, "#2e2e2e")
    box(264, 17, 43, 33, 10, "#191919", "#393939")
    box(276, 22, 22, 22, 11, "#080808", "#444444")
    box(281, 27, 12, 12, 6, "#2a2a2a")
    box(283, 28, 4, 4, 2, "#646464")
    box(23, 61, 294, displayHeight + 10, 5, "#030303", "#454545")
    bind("display", 28, 66, displayWidth, displayHeight)
    label(97, 67 + displayHeight, 146, 23, "N O K I A", 13, "#d0d0d0", True)
    if touch:
        for index, (keyCode, labelText, fillColor) in enumerate(
            [("f2", "CALL", "#36e190"), ("f8", "MENU", "#f3f3f3"), ("f3", "END", "#ff5e65")]
        ):
            button(keyCode, 29 + index * 95, navigationTop + 14, 90, 54, labelText, fillColor, 13)
    else:
        for index, (keyCode, labelText, column) in enumerate(
            [
                ("f5", "-", "#bbbbbb"),
                ("f7", "-", "#bbbbbb"),
                ("f8", "Menu", "#dbdbdb"),
                ("backspace", "C", "#dbdbdb"),
                ("f2", "CALL", "#41e58f"),
                ("f3", "END", "#ff6b74"),
            ]
        ):
            if model.startswith("N95") and keyCode == "backspace":
                button("multimedia", 215, navigationTop + 33, 63, 28, "Media", column, 12)
                button(keyCode, 280, navigationTop + 33, 35, 28, labelText, column, 13)
            else:
                button(
                    keyCode,
                    25 + index % 2 * 190,
                    navigationTop + 3 + index // 2 * 30,
                    100,
                    28,
                    labelText,
                    column,
                    13,
                )
        positionX = 129
        positionY = navigationTop + 3
        box(
            positionX,
            positionY,
            82,
            88,
            21,
            createGradient(
                (positionX, positionY),
                (positionX + 50, positionY + 75),
                "#bfbfbf",
                "#424242",
                "#848484",
                "#d1d1d1",
            ),
            "#8c8c8c",
        )
        box(positionX + 3, positionY + 3, 76, 82, 18, "#2a2a2a", "#090909")
        box(
            positionX + 19,
            positionY + 21,
            44,
            46,
            10,
            createGradient(
                (positionX, positionY), (positionX, positionY + 60), "#757575", "#1a1a1a"
            ),
            "#909090",
            2,
        )
        bind("f6", positionX + 19, positionY + 21, 44, 46)
        for keyCode, buttonRectangle in zip(
            ("up", "left", "right", "down"),
            [(18, 0, 46, 21), (0, 20, 19, 48), (63, 20, 19, 48), (18, 67, 46, 21)],
        ):
            leftEdge, topEdge, buttonWidth, buttonHeight = buttonRectangle
            bind(keyCode, positionX + leftEdge, positionY + topEdge, buttonWidth, buttonHeight)
            box(
                positionX + leftEdge + buttonWidth / 2 - 2,
                positionY + topEdge + buttonHeight / 2 - 2,
                4,
                4,
                2,
                "#cbcbcb",
            )
    painter.end()
    return imageData, zones
