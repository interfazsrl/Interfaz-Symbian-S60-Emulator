"""Step-by-step phone setup and controls, available alongside the emulator."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QListWidget,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .design import button, icon, label, panel


class AboutDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("About")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        body = QVBoxLayout(self)
        body.setContentsMargins(32, 26, 32, 22)
        body.setSpacing(6)
        logo = label("")
        logo.setPixmap(icon().scaled(144, 144, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        logo.setFixedSize(72, 72)
        logo.setScaledContents(True)
        body.addWidget(logo, 0, Qt.AlignCenter)
        body.addSpacing(6)
        body.addWidget(label("Interfaz Symbian S60 Emulator", "title"), 0, Qt.AlignCenter)
        body.addWidget(label(f"Version {__version__}", "version"), 0, Qt.AlignCenter)
        body.addWidget(label("Created by INTERFAZ SRL"), 0, Qt.AlignCenter)
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        def openSourceRepository():
            return QDesktopServices.openUrl(
                QUrl("https://github.com/interfazsrl/Interfaz-Symbian-S60-Emulator")
            )

        source = button(
            "</>   Source code",
            openSourceRepository,
            "subtle",
        )
        body.addWidget(source, 0, Qt.AlignCenter)
        body.addSpacing(14)
        close = button("Close", self.accept, "primary")
        close.setFocusPolicy(Qt.StrongFocus)
        close.setDefault(True)
        close.setMinimumWidth(96)
        body.addWidget(close, 0, Qt.AlignCenter)


TOPICS = (
    (
        "Getting started",
        "Start your first phone",
        (
            (
                "Install the engine",
                "Extract the ZIP and run Setup Engine.cmd before opening the emulator for the first time. "
                "It installs QEMU if needed. Allow 40 GiB of free space and stay online until setup finishes.",
            ),
            (
                "Match the firmware",
                "Open the emulator and select a phone. Download and extract the Nokia Phoenix firmware files for that product code. "
                "The emulator includes no ROMs.",
            ),
            (
                "Import the ROM",
                "Open the menu to the left of the phone name and choose Import ROM. Click Choose files, select the extracted files and click Use selection. "
                "Check the required files and version, then click Import ROM.",
            ),
            (
                "Start Symbian",
                "Click Start. The Nokia logo may stay on screen for several minutes during the first boot. "
                "Finish setup on the phone and click Stop when you are done.",
            ),
        ),
    ),
    (
        "Phone profiles",
        "Add a phone profile",
        (
            (
                "Check the phone list",
                "Search by model or product code. Drag the divider to adjust the width of the phone list. "
                "Double-click the divider to reset it.",
            ),
            (
                "Name the phone",
                "Stop the phone and click Add profile below the phone list. Enter the brand, model and a unique product code such as RM-505 or GT-I8910.",
            ),
            (
                "Choose a similar phone",
                "Under Use settings from, choose a model with similar hardware and firmware files. "
                "The new profile uses its screen, controls and firmware file mapping.",
            ),
            (
                "Import the matching ROM",
                "Click Add profile, then open Import ROM from the menu. Supply firmware for the new product code. "
                "Compatibility depends on the hardware and firmware version.",
            ),
            (
                "Delete a virtual phone",
                "Stop the phone and choose Files > Delete virtual phone. Confirm the model and firmware. "
                "This erases that instance and its storage. The model and skins stay in the list.",
            ),
        ),
    ),
    (
        "Controls",
        "Use the phone",
        (
            (
                "Check performance",
                "While the phone is running, the top-right counter shows new screen frames displayed per second. It can drop to zero on a static screen.",
            ),
            (
                "Keyboard mapping",
                "Open Help > Keyboard shortcuts for this phone. Change assignments under Controls > Keyboard mapping.",
            ),
            (
                "Full screen",
                "Choose View > Full screen. Click Exit full screen in the top left to return.",
            ),
            (
                "Default navigation",
                "Use the arrow keys to move. Press Enter to select, the number keys to type digits and Backspace to delete.",
            ),
            (
                "Default shortcuts",
                "Press F8 for the Symbian menu. F5 and F7 activate the left and right softkeys. "
                "F2 starts a call and F3 ends it.",
            ),
            (
                "Activity log",
                "Open Developer Options > Activity log. Use Ctrl+F to search. Select entries to copy them. "
                "Each emulator window keeps its last 1,500 events in memory until you clear the log or exit.",
            ),
            (
                "Hear phone sound",
                "Sound uses the default host audio output. Select General in Symbian "
                "and check the volume in the app. First-edition phones and the 6600 support tone sequences. "
                "Playback is unavailable on the 6630 and N70.",
            ),
            (
                "Preview ringtones",
                "Select a 3650, 7650, N-Gage or N-Gage QD. Open Files > Ringtones, "
                "select a ROM tone or open a MIDI, Nokia RNG, PCM WAV or RTTTL file and click Play. "
                "The preview volume is independent of Symbian Profiles.",
            ),
            (
                "Rotate the view",
                "Press Ctrl+R to turn right, Ctrl+Shift+R to turn left or Ctrl+0 to reset. "
                "Touch input and arrow keys follow the rotation.",
            ),
            (
                "Nokia 808 screen lock",
                "A key in the status bar means the screen is locked. Press Ctrl+L to toggle the lock.",
            ),
            (
                "Change the slide or flip position",
                "Choose a position below the phone. By default, F13 opens the media controls and F14 restores the keypad. "
                "On the N93, use F13 for Landscape, F14 for Open and F17 for Camera 90.",
            ),
        ),
    ),
    (
        "Apps and themes",
        "Install a package",
        (
            (
                "Start the phone once",
                "Complete setup in Symbian. Transfer options depend on the phone model.",
            ),
            (
                "Choose an app",
                "Open Files > Install package and choose a SIS or SISX file. Select Run the package to launch a supported app after installation.",
            ),
            (
                "Test several phones",
                "Check Also install this package on more devices and select the target profiles. Click Install and confirm each native installer prompt on the phone.",
            ),
            (
                "Or copy to the card",
                r"Stop the phone and use Copy to E:\Install for SIS, SISX, JAR or JAD files. "
                "Start the phone and open the file in Symbian File manager. Java packages require Java support in the firmware.",
            ),
        ),
    ),
    (
        "Files",
        "Transfer and edit files",
        (
            (
                "File explorer",
                "Open Files > File explorer and double-click a drive. Use Up at its root to return to the drive list.",
            ),
            (
                "Drives",
                "C is phone memory and E is storage or a memory card. A running phone may also expose D (temporary), Y and Z (ROM). Y and Z are read-only.",
            ),
            (
                "Memory card",
                "On older phones, stop the phone before opening E. Use Upload, Download or drag and drop to transfer files.",
            ),
            (
                "Edit text",
                "Select a UTF-8 or UTF-16 text file up to 1 MB. Save writes your changes to the phone.",
            ),
        ),
    ),
    (
        "Testing",
        "Profile and record a session",
        (
            (
                "Choose a folder",
                "Use File > New project to create or choose a folder for recordings and exports. Switch folders in Edit > Manage projects.",
            ),
            (
                "Game Profiler",
                "Open the profiler and click Reset before a test. Charts measure new display frames delivered to the emulator window. Static scenes may show zero FPS. Select a process for app CPU and RAM where available.",
            ),
            (
                "Find slow frames",
                "P99 and 1% low use the last minute of frame intervals. The slow frame count and peak RAM cover the session since Reset. Export CSV saves one row per sample.",
            ),
            (
                "Session Recorder",
                "Select tracks and click Start, then Stop. Screen recording creates an AVI. Audio alone creates a WAV. Input and sensor events use JSON Lines.",
            ),
            (
                "Overlays",
                "Touch marks the point of contact while pressed. Accelerometer adds a small gravity indicator.",
            ),
        ),
    ),
    (
        "Developer tools",
        "Inspect a running phone",
        (
            (
                "Live Debugger",
                "Under Developer Options, inspect serial messages or read CPU registers. Pause on panic stops the phone after a new thread panic is reported. Freeze log only holds the displayed messages.",
            ),
            (
                "Network Inspector",
                "Open the inspector to collect virtual SIM endpoints and traffic counts for this phone. Close it to stop collection.",
            ),
            (
                "Compare phones",
                "Open View > Live stats or View > Network monitor to compare all open phones.",
            ),
            (
                "Offline ROM patches",
                "Open Developer Options > Offline ROM patches to view the selected phone's status.",
            ),
        ),
    ),
    (
        "Resources",
        "Control phone resources",
        (
            (
                "Choose a profile",
                "Open Resources. Original restores the default performance settings. Performance raises CPU priority "
                "and reduces audio buffering. Adjust a setting for a Custom profile. Volume and drive sizes stay separate.",
            ),
            (
                "Control CPU use",
                "A limit of 50% allows half of one engine core. Unlimited lets the phone use several cores. "
                "Priority controls how phones share CPU time under load. These settings do not specify a clock speed in MHz.",
            ),
            (
                "Adjust display and audio",
                "Set a display FPS limit or change the volume and audio buffer. Use Apply while running. "
                "A renderer change takes effect on the next phone start.",
            ),
            (
                "Set gravity",
                "Under Sensors, choose Follow phone, Manual or Off. Rotation is clockwise from portrait. "
                "Changes preview live. Apply saves them. On the N95, set Display > Rotate screen to Automatic in Symbian. "
                "For landscape with the media keys on the left, use 270° and 0° tilt.",
            ),
            (
                "Check usage",
                "Overview shows the past minute. Network counts traffic on the virtual SIM. "
                "On phones with a process agent, select a running app under Processes and choose End app to close it.",
            ),
            (
                "Set RAM",
                "Under RAM, choose Default or Custom. Phone RAM changes take effect at the next boot. "
                "Reopen the emulator to apply engine RAM changes.",
            ),
            (
                "Choose storage",
                "In Storage, select the internal and card capacities in MB. "
                "Each capacity has its own files. Select an earlier capacity to return to its files.",
            ),
        ),
    ),
    (
        "Skin editor",
        "Design a phone skin",
        (
            (
                "Choose a front photo",
                "Open Skin in the menu. Use Photo library or Choose front photo. Select Original in the library for a source photo. "
                "Use the menu below the phone to switch positions.",
            ),
            (
                "Set the proportions",
                "Change Width and Height to adjust the phone. Reset size restores both to 100% and keeps the key map.",
            ),
            (
                "Map the screen and keys",
                "Draw the screen first. Select each key and trace its outline. Only the editor displays these outlines.",
            ),
            (
                "Rotate a region",
                "Select a key or the screen. Enter an angle or use the 90° buttons. Reset rotation affects only the selected region.",
            ),
            (
                "Refine each outline",
                "Use Adjust to drag a region or move any corner independently. Double-click an edge to add a point. "
                "Alt-click a point to remove it. Press Ctrl+Z to undo.",
            ),
            (
                "Save the skin",
                "Click Save to keep the skin on this PC. Choose Export to save the photo and the key map together in a file.",
            ),
            (
                "Restore a view",
                "Select the view and click Restore default to load its original artwork and key regions.",
            ),
        ),
    ),
    (
        "Internet",
        "Use mobile data",
        (
            (
                "Operator name",
                "With the phone stopped, choose Hardware > Operator to set the virtual SIM name for all profiles.",
            ),
            (
                "Insert the virtual SIM",
                "Stop the phone. Enable Hardware > Internet (virtual SIM) and start it again. "
                "This setting applies to supported phones. No physical SIM or Wi-Fi password is needed.",
            ),
            (
                "Go online",
                "If the phone shows Offline, press F4 briefly, choose General and accept the network prompt.",
            ),
            (
                "S60 3rd Edition and later",
                "Wait for setup, then choose Interfaz Internet when an app asks for a connection. "
                "If the list was empty, close and reopen the app.",
            ),
            (
                "S60 1st and 2nd Edition",
                "Open Tools > Settings > Connection > Access points. If the list is empty, choose Yes to create the first connection. "
                "Use GPRS or packet data. Name the connection Interfaz Internet and enter internet as the access point name. "
                "Choose Normal authentication and leave the login blank. Press Back to save, then reopen the browser. "
                "On 6630 and N70, you can also hold 0 on the home screen and accept the setup prompt.",
            ),
            (
                "Services on 3650, 7650 and N-Gage",
                "Set Gateway IP address to 10.0.2.2 and Homepage to http://example.com/ "
                "before saving. Services can display short text from public HTTP pages.",
            ),
            (
                "Test a page",
                "Try http://example.com/ first. Older Symbian browsers may not support modern HTTPS sites. "
                "To disconnect, stop the phone and turn off Internet (virtual SIM).",
            ),
        ),
    ),
    (
        "Bluetooth",
        "Find devices and send files",
        (
            (
                "Enable the controller",
                "Stop the phone and check Hardware > Bluetooth. "
                "Start the phone and switch Bluetooth on in Symbian. Set a name when prompted.",
            ),
            (
                "Find nearby devices",
                "Turn on host Bluetooth. Make the device discoverable and search in Symbian. "
                "Only Bluetooth Classic devices appear.",
            ),
            (
                "Send to this PC",
                "In a Symbian app, choose Send > Via Bluetooth. Select Interfaz PC. "
                "Open Bluetooth files in the emulator and click Save as to keep the file. Unsaved files remain in memory until you exit.",
            ),
            (
                "Send to Symbian",
                "Open Bluetooth files, choose Send to phone and select one file up to 16 MB. "
                "Accept it on the phone and open Messaging > Inbox. On the 808, check E:\\Received files. "
                "If Object Push is unavailable, wait until the phone finishes starting its Bluetooth services and try again.",
            ),
            (
                "Connect two phones",
                "In Bluetooth files, choose Open another virtual phone. Start a different profile in the new window. "
                "Enable Bluetooth on both phones and set the receiving phone to Shown to all.",
            ),
            (
                "Use a physical device",
                "Pair it in Host Bluetooth settings. Select a file and choose Forward to device. "
                "For incoming files, choose Receive on host, then Send to phone.",
            ),
            (
                "Compatibility",
                "Support varies by firmware. "
                "Local connections use Bluetooth Classic without pairing. "
                "Headsets, audio streaming and services that require a paired link are unavailable.",
            ),
        ),
    ),
    (
        "Host camera",
        "Use the host camera",
        (
            (
                "Open Camera on the phone",
                "Automatic camera access starts the host webcam when a Symbian app uses "
                "the viewfinder. Stop camera appears in the header while the webcam is on.",
            ),
            (
                "Choose a webcam",
                "Open Host camera to change the default webcam. Stop the preview before switching.",
            ),
            (
                "Take a photo",
                "On N95 and N95 8GB, press the shutter key or use Phone shutter in Host camera. On N93, choose Landscape "
                "and press the center key in image mode.",
            ),
            (
                "Record on N93",
                "Open Options to switch between image and video modes. In video mode, press the center key "
                "to record, then choose Stop. Clips use Motion JPEG without sound. The MMS size limit can shorten a clip. "
                "If the phone cannot play it, copy the file to your PC.",
            ),
            (
                "Disconnect",
                "Leave the viewfinder or click Stop camera. Turn off Hardware > Automatic camera access "
                "to require Connect to phone for each manual session. Preview only keeps video on the PC.",
            ),
            (
                "Copy a photo",
                r"On phones that support transfers, stop the phone and open Host camera. Use Capture photo or Choose JPEG, "
                r"then click Send to phone to copy the image to E:\Images.",
            ),
        ),
    ),
)


class HelpDialog(QDialog):
    """Keep instructions visible while the user follows them on the phone."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Help")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(365, 320)
        screen = parent.screen().availableGeometry()
        self.resize(min(785, screen.width() - 48), min(575, screen.height() - 80))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setObjectName("helpSplit")
        self.split.setHandleWidth(5)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split)

        self.side = panel("helpSide")
        self.side.setMinimumWidth(166)
        self.side.setMaximumWidth(300)
        self.split.addWidget(self.side)
        nav = QVBoxLayout(self.side)
        nav.setContentsMargins(10, 23, 10, 14)
        nav.setSpacing(12)
        nav.addWidget(label("   HELP TOPICS", "kicker"))
        self.topics = QListWidget()
        self.topics.setObjectName("helpTopics")
        self.topics.setAccessibleName("Help topics")
        self.topics.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        names = [name for name, _, _ in TOPICS]
        self.topics.addItems(names)
        nav.addWidget(self.topics)

        body = QWidget()
        self.split.addWidget(body)
        self.split.handle(1).setToolTip("Drag to resize the topic list.")
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([192, self.width() - 192])
        content = QVBoxLayout(body)
        content.setContentsMargins(22, 18, 18, 16)
        content.setSpacing(10)
        self.picker = QComboBox()
        self.picker.setAccessibleName("Help topics")
        self.picker.addItems(names)
        self.picker.hide()
        content.addWidget(self.picker)
        self.progress = label("", "saved")
        self.title = label("", "title")
        self.title.setWordWrap(True)
        content.addWidget(self.progress)
        content.addWidget(self.title)
        content.addWidget(panel("rule"))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.StrongFocus)
        content.addWidget(self.scroll, 1)
        content.addWidget(panel("rule"))

        actions = QHBoxLayout()
        close = button("Close", self.reject, "subtle")

        def showPreviousTopic():
            return self.topics.setCurrentRow(self.topics.currentRow() - 1)

        self.previous = button("Previous", showPreviousTopic)

        def showNextTopic():
            return self.topics.setCurrentRow(self.topics.currentRow() + 1)

        self.next = button("Next", showNextTopic, "primary")
        self.next.setMinimumWidth(80)
        for action in (close, self.previous, self.next):
            action.setFocusPolicy(Qt.StrongFocus)
            action.setAutoDefault(False)
            actions.addWidget(action)
            if action is close:
                actions.addStretch()
        content.addLayout(actions)
        self.picker.currentIndexChanged.connect(self.topics.setCurrentRow)
        self.topics.currentRowChanged.connect(self.showTopic)
        self.topics.setCurrentRow(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        narrow = self.width() < 660
        self.side.setVisible(not narrow)
        self.picker.setVisible(narrow)

    def showTopic(self, index):
        self.picker.setCurrentIndex(index)
        _, title, steps = TOPICS[index]
        self.title.setText(title)
        self.progress.setText(f"Topic {index + 1} of {len(TOPICS)}")
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(index < len(TOPICS) - 1)
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 6, 12, 8)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        for row, (heading, text) in enumerate(steps):
            number = label(str(row + 1), "stepNumber")
            number.setFixedSize(24, 24)
            number.setAlignment(Qt.AlignCenter)
            grid.addWidget(number, row * 3, 0, Qt.AlignTop)
            for offset, (copy, role) in enumerate(((heading, "stepHeading"), (text, "stepText"))):
                line = label(copy, role)
                line.setWordWrap(True)
                line.setTextInteractionFlags(Qt.TextSelectableByMouse)
                grid.addWidget(line, row * 3 + offset, 1)
            grid.setRowMinimumHeight(row * 3 + 2, 10)
        grid.setRowStretch(grid.rowCount(), 1)
        self.scroll.setAccessibleName(title)
        self.scroll.setWidget(page)
        self.scroll.verticalScrollBar().setValue(0)
