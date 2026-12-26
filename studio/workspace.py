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
from .engine_panel import EnginePanel
from .phone_menu import menuIcon
from .shortcuts import KeyboardDialog, defaults, loadMap

NOTES = """### What's new

- **Help > Engine check** compares your setup with the tested configuration. Open the warning in the menu bar to see which components differ.
- Setup uses a private copy of QEMU 11.2.0 and the matching `qemu-img`. New engines use fixed versions of the Debian build tools.
- The emulator checks release files and build tools before importing firmware. It restores missing Qembian import tools from verified local copies.
- Nokia E51 imports recognize compact Phoenix versions for RM-244 and RM-426. For RM-244 profiles based on the N95 8GB, the emulator retries the build if the kernel overlaps the firmware. Compatibility varies by firmware.
- Failed imports show more detail. The updater explains common failures and retries temporary connection errors once.

### Install or update

**Update** — Stop all phones, close extra windows and choose **Help > Check for updates**. If setup does not start automatically, close the emulator and run **Setup Engine.cmd** once. Your engine and phone data stay in place.

**Manual update** — Close the emulator, wait for the engine to stop and back up your installation. Extract the full Windows x64 ZIP over the application files. Keep `.local` beside the executable and run **Setup Engine.cmd**.

**First installation** — Extract the full Windows x64 ZIP and run **Setup Engine.cmd**. Use **Import ROM** with the matching Nokia Phoenix firmware files. ROMs are not included."""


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
        self.engine = EnginePanel(host)
        helpMenu.addAction("Engine check", self.engine.open)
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
            window.workspace.engine.refresh()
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
        self.engine.close()
        if self.updater:
            self.updater.close()
        for dialog in list(self.dialogs.values()):
            dialog.close()
        self.settings.sync()
