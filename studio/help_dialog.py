"""Step-by-step phone setup and controls, available alongside the emulator."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QGridLayout,
                               QHBoxLayout, QListWidget, QScrollArea, QSplitter, QVBoxLayout, QWidget)

from . import __version__
from .design import button, icon, label, panel


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('About')
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        body = QVBoxLayout(self)
        body.setContentsMargins(32, 26, 32, 22)
        body.setSpacing(6)
        logo = label('')
        logo.setPixmap(icon().scaled(144, 144, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        logo.setFixedSize(72, 72)
        logo.setScaledContents(True)
        body.addWidget(logo, 0, Qt.AlignCenter)
        body.addSpacing(6)
        body.addWidget(label('Interfaz Symbian S60 Emulator', 'title'), 0, Qt.AlignCenter)
        body.addWidget(label(f'Version {__version__}', 'version'), 0, Qt.AlignCenter)
        body.addWidget(label('Created by INTERFAZ SRL'), 0, Qt.AlignCenter)
        body.addSpacing(14)
        close = button('Close', self.accept, 'primary')
        close.setFocusPolicy(Qt.StrongFocus)
        close.setDefault(True)
        close.setMinimumWidth(96)
        body.addWidget(close, 0, Qt.AlignCenter)


TOPICS = (
    ('Getting started', 'Start your first phone', (
        ('Install the engine', 'Extract the ZIP and run Setup Engine.cmd before opening the emulator for the first time. '
         'It installs QEMU if needed. Allow 40 GiB of free space and stay online until setup finishes.'),
        ('Match the firmware', 'Open the emulator and select a phone. Download and extract the Nokia Phoenix firmware files for that product code. '
         'The emulator includes no ROMs.'),
        ('Import the ROM', 'In the menu next to Start, select Import ROM. Click Choose files, select the extracted files and click Use selection. '
         'Check the required files and version, then click Import ROM.'),
        ('Start Symbian', 'Click Start. The Nokia logo may stay on screen for several minutes during the first boot. '
         'Finish setup on the phone and click Stop when you are done.'),
    )),
    ('Phone profiles', 'Add a phone profile', (
        ('Check the phone list', 'Search by model or product code. Drag the divider to adjust the width of the phone list. '
         'Double-click the divider to reset it.'),
        ('Name the phone', 'Stop the phone and click Add profile below the phone list. Enter the brand, model and a unique product code such as RM-505 or GT-I8910.'),
        ('Choose a similar phone', 'Under Use settings from, choose a model with similar hardware and firmware files. '
         'The new profile uses its screen, controls and firmware file mapping.'),
        ('Import the matching ROM', 'Click Add profile, then open Import ROM from the menu. Supply firmware for the new product code. '
         'Compatibility depends on the hardware and firmware version.'),
    )),
    ('Controls', 'Use the phone', (
        ('Check performance', 'While the phone is running, the top-right counter shows new screen frames displayed per second. It can drop to zero on a static screen.'),
        ('Navigate', 'Click the keypad or use the arrow keys to move. Press Enter to select, the number keys to type digits and Backspace to delete.'),
        ('Open the menu', 'Press F8 for the Symbian menu. F5 and F7 activate the left and right softkeys. '
         'F2 starts a call and F3 ends it.'),
        ('Rotate the view', 'Press Ctrl+R to turn right, Ctrl+Shift+R to turn left or Ctrl+0 to reset. '
         'Touch input and arrow keys follow the rotation.'),
        ('Change the slide or flip position', 'Choose a position below the phone. On sliders, F13 opens the media controls and F14 restores the keypad. '
         'On the N93, use F13 for Landscape, F14 for Open and F17 for Camera 90.'),
    )),
    ('Apps and themes', 'Install a package', (
        ('Start the phone once', 'Complete setup in Symbian. Transfer options depend on the phone model. '
         'For live installation on the N95 8GB, see the optional S60 SDK instructions in docs/engine.md.'),
        ('Install while running', 'When Add package becomes available in the menu, select one SIS or SISX file. '
         'Confirm the transfer and follow the installation prompts on the virtual phone.'),
        ('Or copy to the card', r'Stop the phone and choose Add package to copy SIS, SISX, JAR or JAD files to E:\Install. '
         'Start the phone and open the file in Symbian File manager. Java packages require Java support in the firmware.'),
    )),
    ('Memory and files', 'Manage memory and files', (
        ('Set RAM', 'Stop the phone and open Memory in the menu. Under RAM, choose Default or Custom where available. '
         'Values are in MB. Phone RAM changes take effect at the next boot. Reopen the emulator to apply engine RAM changes.'),
        ('Choose storage', 'In the Storage tab, select the internal and card capacities in MB and click Save. '
         'Each capacity has its own files. Select an earlier capacity to return to its files.'),
        ('Browse the card', 'With the phone stopped, choose Memory card to browse drive E. Use New folder, Upload and Download, '
         'or drag files and folders between the window and File Explorer.'),
    )),
    ('Skin editor', 'Design a phone skin', (
        ('Choose a front photo', 'Open Skin in the menu. Use Photo library or Choose front photo. Select Original in the library for a source photo. '
         'Use the menu below the phone to switch positions.'),
        ('Set the proportions', 'Change Width and Height to adjust the phone. Reset size restores both to 100% and keeps the key map.'),
        ('Map the screen and keys', 'Draw the screen first. Select each key and trace its outline. Only the editor displays these outlines.'),
        ('Refine each outline', 'Use Adjust to drag a region or move any corner independently. Double-click an edge to add a point. '
         'Alt-click a point to remove it. Press Ctrl+Z to undo.'),
        ('Save the skin', 'Click Save to keep the skin on this PC. Choose Export to save the photo and the key map together in a file.'),
    )),
    ('PC camera', 'Use a PC camera', (
        ('Start a preview', 'Open PC camera from the menu, select a camera and click Start preview.'),
        ('Share with Symbian', 'On a running 3650, 7650, 6600, 6630, N70 or N93, click Use camera in Symbian. '
         'Keep the preview open and launch Camera on the phone. Other models support preview or JPEG transfer only.'),
        ('Use the N93 camera', 'Choose Landscape for a horizontal viewfinder. Press the center key to take a photo. '
         'Video recording is unavailable. Stop sharing disconnects the phone. Stop preview turns off the PC camera.'),
        ('Copy a photo', r'On phones that support transfers, stop the phone and open PC camera. Use Capture photo or Choose JPEG, '
         r'then click Send to phone to copy the image to E:\Images.'),
    )),
)


class HelpDialog(QDialog):
    """Keep instructions visible while the user follows them on the phone."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle('Help')
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(365, 320)
        screen = parent.screen().availableGeometry()
        self.resize(min(785, screen.width() - 48), min(575, screen.height() - 80))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setObjectName('helpSplit')
        self.split.setHandleWidth(5)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split)

        self.side = panel('helpSide')
        self.side.setMinimumWidth(166)
        self.side.setMaximumWidth(300)
        self.split.addWidget(self.side)
        nav = QVBoxLayout(self.side)
        nav.setContentsMargins(10, 23, 10, 14)
        nav.setSpacing(12)
        nav.addWidget(label('   HELP TOPICS', 'kicker'))
        self.topics = QListWidget()
        self.topics.setObjectName('helpTopics')
        self.topics.setAccessibleName('Help topics')
        self.topics.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        names = [name for name, _, _ in TOPICS]
        self.topics.addItems(names)
        nav.addWidget(self.topics)

        body = QWidget()
        self.split.addWidget(body)
        self.split.handle(1).setToolTip('Drag to resize the topic list.')
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([192, self.width() - 192])
        content = QVBoxLayout(body)
        content.setContentsMargins(22, 18, 18, 16)
        content.setSpacing(10)
        self.picker = QComboBox()
        self.picker.setAccessibleName('Help topics')
        self.picker.addItems(names)
        self.picker.hide()
        content.addWidget(self.picker)
        self.progress = label('', 'saved')
        self.title = label('', 'title')
        self.title.setWordWrap(True)
        content.addWidget(self.progress)
        content.addWidget(self.title)
        content.addWidget(panel('rule'))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.StrongFocus)
        content.addWidget(self.scroll, 1)
        content.addWidget(panel('rule'))

        actions = QHBoxLayout()
        close = button('Close', self.reject, 'subtle')
        self.previous = button('Previous', lambda: self.topics.setCurrentRow(self.topics.currentRow() - 1))
        self.next = button('Next', lambda: self.topics.setCurrentRow(self.topics.currentRow() + 1), 'primary')
        self.next.setMinimumWidth(80)
        for action in (close, self.previous, self.next):
            action.setFocusPolicy(Qt.StrongFocus)
            action.setAutoDefault(False)
            actions.addWidget(action)
            if action is close:
                actions.addStretch()
        content.addLayout(actions)
        self.picker.currentIndexChanged.connect(self.topics.setCurrentRow)
        self.topics.currentRowChanged.connect(self.show_topic)
        self.topics.setCurrentRow(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 660
        self.side.setVisible(not narrow)
        self.picker.setVisible(narrow)

    def show_topic(self, index):
        self.picker.setCurrentIndex(index)
        _, title, steps = TOPICS[index]
        self.title.setText(title)
        self.progress.setText(f'Topic {index + 1} of {len(TOPICS)}')
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(index < len(TOPICS) - 1)
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 6, 12, 8)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        for row, (heading, text) in enumerate(steps):
            number = label(str(row + 1), 'stepNumber')
            number.setFixedSize(24, 24)
            number.setAlignment(Qt.AlignCenter)
            grid.addWidget(number, row * 3, 0, Qt.AlignTop)
            for offset, (copy, role) in enumerate(((heading, 'stepHeading'), (text, 'stepText'))):
                line = label(copy, role)
                line.setWordWrap(True)
                line.setTextInteractionFlags(Qt.TextSelectableByMouse)
                grid.addWidget(line, row * 3 + offset, 1)
            grid.setRowMinimumHeight(row * 3 + 2, 10)
        grid.setRowStretch(grid.rowCount(), 1)
        self.scroll.setAccessibleName(title)
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().setValue(0)
