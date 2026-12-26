"""Application menus and preferences independent of the selected phone."""

import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTextBrowser,
    QVBoxLayout,
)

from . import __version__
from .design import applyStyle, button, label, night, themeCss
from .devices import PHONES
from .phone_menu import menuIcon
from .shortcuts import KeyboardDialog, defaults, loadMap

NOTES = """### What's new

- Fixed blank screens and startup failures caused by oversized phone RAM on the Nokia N93 and N95 8GB. Settings above 256 MB on the N93 or 896 MB on the N95 8GB now fall back to the phone default. Engine RAM stays unchanged.
- **Files > Delete virtual phone** permanently removes the selected firmware instance and its data after confirmation. The model, skins and original firmware files stay available.
- **Skin > Restore default** reapplies the original artwork and key regions for the current view.
- **View > Full screen** shows the phone on a black background. Click **Exit full screen** in the top left to return.
- **Offline ROM patches** shows the phone name once, with the S60 edition below it.
- **Startup Report** detects the active phone and shows the RAM used at startup. Run `docs/support/Startup report.cmd` with the emulator open.

### Install or update

**Update** — Stop all phones, close extra windows and choose **Help > Check for updates**. Your existing engine and phone data are kept.

**New installation** — Extract the full Windows ZIP and run **Setup Engine.cmd**. ROMs are not included. Use **Import ROM** with the matching Nokia Phoenix firmware files.

**Manual update** — Close the emulator and wait for the engine to stop. Back up your installation, replace the application files and keep your existing `.local` folder next to the executable."""


class Workspace:
    def __init__(self, host, *keyTables):
        self.host = host
        self.keyTables = keyTables
        self.settings = host.layoutSettings
        self.worker = None
        self.dialogs = {}
        self.updater = None
        self.project(self.settings.value("activeProject", ""), save=False)
        bar = host.menuBar()
        bar.setNativeMenuBar(False)
        file = bar.addMenu("File")
        self.add = file.addAction("Add profile", host.addProfile)
        file.addAction("New project…", self.newProject)
        file.addSeparator()
        file.addAction("Close emulator", host.close)
        edit = bar.addMenu("Edit")
        edit.addAction("Settings", self.preferences)
        edit.addAction("Manage projects", self.manage)
        view = bar.addMenu("View")
        self.fullScreen = view.addAction("Full screen", self.enterFullScreen)
        self.exitButton = button("Exit full screen", self.exitFullScreen)
        self.exitButton.setParent(host.face)
        self.exitButton.setStyleSheet(
            "QPushButton { background: #191919; color: #f5f5f5; border: 1px solid #474747; "
            "border-radius: 6px; padding: 6px 12px; }"
            "QPushButton:hover { background: #303030; }"
        )
        self.exitButton.move(14, 14)
        self.exitButton.hide()
        view.addSeparator()
        self.toggles = {}
        for name, widgets in [
            ("Sidebar", (host.side,)),
            ("Header", (host.header,)),
            ("Footer", (host.footer, host.sideFooter)),
        ]:
            act = view.addAction(name)
            act.setCheckable(True)

            def updateSectionVisibility(checked, panelName=name, panelWidgets=widgets):
                return self.visibility(panelName, panelWidgets, checked)

            act.toggled.connect(updateSectionVisibility)
            act.setChecked(self.settings.value("show" + name, True, type=bool))
            if not act.isChecked():
                self.visibility(name, widgets, False)
            self.toggles[name] = act
        self.theme = view.addAction("Night mode")
        self.theme.setCheckable(True)
        self.theme.setChecked(self.settings.value("night", False, type=bool))
        if self.theme.isChecked() != night():
            applyStyle(QApplication.instance(), self.theme.isChecked())
            host.menuButton.setIcon(menuIcon())
        self.theme.triggered.connect(self.changeTheme)
        view.addSeparator()

        def openNetworkMonitor():
            return self.tool("network")

        view.addAction("Network monitor", openNetworkMonitor)

        def openLiveStats():
            return self.tool("stats")

        view.addAction("Live stats", openLiveStats)
        helpMenu = bar.addMenu("Help")
        self.menus = (file, edit, view, helpMenu)
        host.help = helpMenu.addAction("Documentation", host.guide)
        helpMenu.addAction("Keyboard shortcuts", self.shortcuts)
        helpMenu.addSeparator()
        helpMenu.addAction("What's new", self.news)
        helpMenu.addAction("Send feedback", self.feedback)
        helpMenu.addAction("Check for updates", self.checkUpdates)
        helpMenu.addSeparator()
        host.about = helpMenu.addAction("About", host.showAbout)

    def enterFullScreen(self):
        host = self.host
        if host.face.fullScreen:
            return
        host.release()
        host.menu.dismiss()
        self.previousGeometry = host.saveGeometry()
        self.previousSplitter = host.splitter.saveState()
        self.previousMinimum = host.minimumSize()
        self.wasEditing = host.editing
        if self.wasEditing:
            self.editorView = (host.phone, host.view.currentText(), host.face.target)
            self.editorZoom = host.face.zoom
            self.editorPan = host.face.pan
            self.editorPoints = list(host.face.drawing)
            host.skin.setChecked(False)
        panels = (host.menuBar(), host.side, host.header, host.footer)
        self.visiblePanels = [panel for panel in panels if not panel.isHidden()]
        for panel in self.visiblePanels:
            panel.hide()
        host.face.fullScreen = True
        host.setMinimumSize(host.face.minimumSize())
        host.showFullScreen()
        self.exitButton.adjustSize()
        self.exitButton.show()
        self.exitButton.raise_()
        host.face.update()
        host.face.setFocus()

    def exitFullScreen(self):
        host = self.host
        if not host.face.fullScreen:
            return
        host.release()
        self.exitButton.hide()
        host.face.fullScreen = False
        host.setMinimumSize(self.previousMinimum)
        host.restoreGeometry(self.previousGeometry)
        for panel in self.visiblePanels:
            panel.show()
        host.splitter.restoreState(self.previousSplitter)
        if self.wasEditing:
            host.skin.setChecked(True)
            currentView = (host.phone, host.view.currentText(), host.face.target)
            if self.editorView == currentView:
                host.face.zoom = self.editorZoom
                host.face.pan = self.editorPan
                host.face.drawing = self.editorPoints
            self.editorPoints = []
        host.face.update()
        host.face.setFocus()

    def initialRow(self):
        if self.settings.value("rememberPhone", True, type=bool):
            last = self.settings.value("lastPhone")
        else:
            last = None
        return next(
            (
                index
                for index, candidatePhone in enumerate(PHONES)
                if candidatePhone.profileId == last
            ),
            0,
        )

    def selected(self, phone):
        self.defaultKeys = defaults(phone, *self.keyTables)
        self.keys = loadMap(self.settings, phone, self.defaultKeys)
        if not self.host.auxiliary:
            self.settings.setValue("lastPhone", phone.profileId)
        for key in ("profiler", "debugger", "inspector", "rompatcher"):
            if key in self.dialogs:
                self.dialogs[key].close()

    def visibility(self, name, widgets, checked):
        self.host.menu.dismiss()
        for widget in widgets:
            widget.setVisible(checked)
        self.settings.setValue("show" + name, checked)

    def changeTheme(self, dark):
        applyStyle(QApplication.instance(), dark)
        self.settings.setValue("night", dark)
        from .resource_panel import STYLE

        for window in set(self.host.windows) | {self.host}:
            window.menuButton.setIcon(menuIcon(window.menu.opened))
            window.workspace.theme.setChecked(dark)
            window.face.update()
            window.list.viewport().update()
            if window.resourceWindow:
                window.resourceWindow.panel.setStyleSheet(themeCss(STYLE))

    def showFps(self):
        return self.settings.value("showFPS", True, type=bool)

    def preferences(self):
        dialogWindow = QDialog(self.host)
        dialogWindow.setWindowTitle("Settings")
        dialogWindow.setMinimumWidth(365)
        body = QVBoxLayout(dialogWindow)
        body.setContentsMargins(22, 20, 22, 18)
        body.setSpacing(16)
        body.addWidget(label("General", "title"))
        opts = {}
        for key, text in [
            ("rememberPhone", "Reopen the last phone"),
            ("showFPS", "Show FPS while running"),
        ]:
            box = QCheckBox(text)
            box.setChecked(self.settings.value(key, True, type=bool))
            body.addWidget(box)
            opts[key] = box
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button("Cancel", dialogWindow.reject, "subtle"))
        buttons.addWidget(button("Save", dialogWindow.accept, "primary"))
        body.addLayout(buttons)
        if dialogWindow.exec():
            for key, box in opts.items():
                self.settings.setValue(key, box.isChecked())
            for window in self.host.windows:
                if window.worker and window.worker.action == "run":
                    window.face.fps.setVisible(self.showFps())
        dialogWindow.deleteLater()

    def projects(self):
        try:
            rows = json.loads(self.settings.value("projects", "[]"))
            if isinstance(rows, list):
                return [
                    projectPath
                    for projectPath in rows
                    if isinstance(projectPath, str) and projectPath
                ]
        except (ValueError, TypeError):
            pass
        return []

    def project(self, path, save=True):
        if path:
            folder = Path(path)
        else:
            folder = None
        if folder and not folder.is_dir():
            folder = None
        self.host.projectDir = folder
        if folder:
            projectSuffix = "   /   " + folder.name
        else:
            projectSuffix = ""
        self.host.setWindowTitle(f"Interfaz Symbian S60 Emulator v{__version__}" + projectSuffix)
        if save and not self.host.auxiliary:
            if folder:
                self.settings.setValue("activeProject", str(folder))
            else:
                self.settings.setValue("activeProject", "")

    def newProject(self):
        path = QFileDialog.getExistingDirectory(self.host, "Create or choose a project folder")
        if path:
            projects = list(dict.fromkeys([path, *self.projects()]))
            self.settings.setValue("projects", json.dumps(projects))
            self.project(path)

    def manage(self):
        dialogWindow = QDialog(self.host)
        dialogWindow.setWindowTitle("Manage projects")
        dialogWindow.resize(550, 385)
        body = QVBoxLayout(dialogWindow)
        body.setContentsMargins(18, 18, 18, 18)
        projects = QListWidget()
        body.addWidget(projects)
        buttons = QHBoxLayout()
        body.addLayout(buttons)

        def refresh():
            projects.clear()
            for path in self.projects():
                row = QListWidgetItem(str(Path(path)), projects)
                row.setData(Qt.UserRole, path)
                row.setToolTip(path)
                if Path(path) == self.host.projectDir:
                    projects.setCurrentItem(row)
            if projects.currentRow() == -1 and projects.count():
                projects.setCurrentRow(0)

        def action(what):
            row = projects.currentItem()
            if not row:
                return
            path = row.data(Qt.UserRole)
            if what == "remove":
                self.settings.setValue(
                    "projects",
                    json.dumps(
                        [otherProject for otherProject in self.projects() if otherProject != path]
                    ),
                )
                if self.host.projectDir == Path(path):
                    self.project("")
                refresh()
            elif not Path(path).is_dir():
                QMessageBox.warning(dialogWindow, "Projects", "Folder not found.")
            elif what == "folder":
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            else:
                self.project(path)
                dialogWindow.accept()

        def create():
            self.newProject()
            refresh()

        buttons.addWidget(button("New project", create))

        def openProjectFolder():
            return action("folder")

        buttons.addWidget(button("Open folder", openProjectFolder))

        def removeProjectFromList():
            return action("remove")

        buttons.addWidget(button("Remove from list", removeProjectFromList))
        buttons.addStretch()

        def useSelectedProject():
            return action("use")

        buttons.addWidget(button("Use project", useSelectedProject, "primary"))

        def useDoubleClickedProject(*_):
            return action("use")

        projects.itemDoubleClicked.connect(useDoubleClickedProject)
        refresh()
        dialogWindow.exec()
        dialogWindow.deleteLater()

    def shortcuts(self, edit=False):
        self.host.release()
        dialog = KeyboardDialog(self.host, edit)
        dialog.exec()
        dialog.deleteLater()
        self.host.face.setFocus()

    def news(self):
        dialogWindow = QDialog(self.host)
        dialogWindow.setWindowTitle("What's new")
        dialogWindow.resize(610, 485)
        layout = QVBoxLayout(dialogWindow)
        layout.addWidget(label("Interfaz Symbian S60 Emulator v" + __version__, "title"))
        text = QTextBrowser()
        text.setMarkdown(NOTES)
        layout.addWidget(text)
        layout.addWidget(button("Close", dialogWindow.accept), 0, Qt.AlignRight)
        dialogWindow.exec()
        dialogWindow.deleteLater()

    def feedback(self):
        dialogWindow = QDialog(self.host)
        dialogWindow.setWindowTitle("Send feedback")
        body = QVBoxLayout(dialogWindow)
        body.setContentsMargins(24, 20, 24, 16)
        body.setSpacing(16)
        text = QLabel(
            'For technical support, email <a href="mailto:devsupport@interfaz.ro">devsupport@interfaz.ro</a>.'
        )
        text.setOpenExternalLinks(True)
        text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        body.addWidget(text)
        body.addWidget(button("Close", dialogWindow.accept), 0, Qt.AlignRight)
        dialogWindow.exec()
        dialogWindow.deleteLater()

    def checkUpdates(self):
        from .updates import UpdateDialog

        if self.updater is None:
            self.updater = UpdateDialog(self.host)
        self.updater.check()

    def session(self, worker):
        self.add.setEnabled(self.host.add.isEnabled())
        if self.worker is worker:
            return
        self.worker = worker
        for dialog in list(self.dialogs.values()):
            if hasattr(dialog, "bind"):
                dialog.bind(worker)

    def frame(self):
        profiler = self.dialogs.get("profiler")
        if profiler:
            profiler.frame()

    def tool(self, key):
        from .developer import createTool

        self.host.release()
        if key not in self.dialogs:
            dialog = self.dialogs[key] = createTool(key, self.host)

            def forgetClosedDialog():
                return self.dialogs.pop(key, None)

            dialog.finished.connect(forgetClosedDialog)
            dialog.finished.connect(dialog.deleteLater)
            if hasattr(dialog, "bind"):
                dialog.bind(self.worker)
        dialog = self.dialogs[key]
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()

    def shutdown(self):
        if self.updater:
            self.updater.close()
        for dialog in list(self.dialogs.values()):
            dialog.close()
        self.settings.sync()
