"""Application menus and preferences independent of the selected phone."""
from pathlib import Path
import json

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QMessageBox, QTextBrowser, QVBoxLayout)
from . import __version__
from .design import apply_style, button, label, night, theme_css
from .devices import PHONES
from .phone_menu import menu_icon
from .shortcuts import KeyboardDialog, defaults, load_map

NOTES = """### What's new

- Open **Resources** to monitor CPU, memory, graphics, audio and network activity. Save performance settings for each phone.
- Under **Resources > Sensors**, follow the phone or adjust rotation and tilt manually. Changes preview live. Select **Apply** to save them.
- Fixed automatic rotation and arrow keys on the N95 and N95 8GB, including when you switch between Closed, Keypad and Media. In Symbian, set **Display > Rotate screen** to **Automatic**.
- Rotate individual regions in the skin editor.

### Install or update

Download **Interfaz-Symbian-S60-Emulator-0.3.0-win-x64.zip** and extract the entire archive.

**New installation** — Run **Setup Engine.cmd** first. ROMs are not included. Download the matching Nokia Phoenix firmware files and use **Import ROM**.

**Updating from 0.2.3** — Close the emulator and wait for the engine to stop. Back up your installation and keep your existing `.local` folder next to the new executable."""


class Workspace:
    def __init__(self, host, *key_tables):
        self.host = host
        self.key_tables = key_tables
        self.settings = host.layout_settings
        self.worker = None
        self.dialogs = {}
        self.updater = None
        self.project(self.settings.value('activeProject', ''), save=False)
        bar = host.menuBar()
        bar.setNativeMenuBar(False)
        file = bar.addMenu('File')
        self.add = file.addAction('Add profile', host.add_profile)
        file.addAction('New project…', self.new_project)
        file.addSeparator()
        file.addAction('Close emulator', host.close)
        edit = bar.addMenu('Edit')
        edit.addAction('Settings', self.preferences)
        edit.addAction('Manage projects', self.manage)
        view = bar.addMenu('View')
        self.toggles = {}
        for name, widgets in [('Sidebar', (host.side,)), ('Header', (host.header,)),
                              ('Footer', (host.footer, host.side_footer))]:
            act = view.addAction(name)
            act.setCheckable(True)
            act.toggled.connect(lambda checked, n=name, ws=widgets: self.visibility(n, ws, checked))
            act.setChecked(self.settings.value('show' + name, True, type=bool))
            if not act.isChecked():
                self.visibility(name, widgets, False)
            self.toggles[name] = act
        self.theme = view.addAction('Night mode')
        self.theme.setCheckable(True)
        self.theme.setChecked(self.settings.value('night', False, type=bool))
        if self.theme.isChecked() != night():
            apply_style(QApplication.instance(), self.theme.isChecked())
            host.menu_button.setIcon(menu_icon())
        self.theme.triggered.connect(self.change_theme)
        view.addSeparator()
        view.addAction('Network monitor', lambda: self.tool('network'))
        view.addAction('Live stats', lambda: self.tool('stats'))
        help_menu = bar.addMenu('Help')
        self.menus = (file, edit, view, help_menu)
        host.help = help_menu.addAction('Documentation', host.guide)
        help_menu.addAction('Keyboard shortcuts', self.shortcuts)
        help_menu.addSeparator()
        help_menu.addAction("What's new", self.news)
        help_menu.addAction('Send feedback', self.feedback)
        help_menu.addAction('Check for updates', self.check_updates)
        help_menu.addSeparator()
        host.about = help_menu.addAction('About', host.show_about)

    def initial_row(self):
        last = self.settings.value('lastPhone') if self.settings.value('rememberPhone', True, type=bool) else None
        return next((i for i, p in enumerate(PHONES) if p.id == last), 0)

    def selected(self, phone):
        self.default_keys = defaults(phone, *self.key_tables)
        self.keys = load_map(self.settings, phone, self.default_keys)
        if not self.host.auxiliary:
            self.settings.setValue('lastPhone', phone.id)
        for key in ('profiler', 'debugger', 'inspector', 'rompatcher'):
            if key in self.dialogs:
                self.dialogs[key].close()

    def visibility(self, name, widgets, checked):
        self.host.menu.dismiss()
        for widget in widgets:
            widget.setVisible(checked)
        self.settings.setValue('show' + name, checked)

    def change_theme(self, dark):
        apply_style(QApplication.instance(), dark)
        self.settings.setValue('night', dark)
        from .resource_panel import STYLE
        for w in set(self.host.windows) | {self.host}:
            w.menu_button.setIcon(menu_icon(w.menu.opened))
            w.workspace.theme.setChecked(dark)
            w.face.update()
            w.list.viewport().update()
            if w.resource_window:
                w.resource_window.panel.setStyleSheet(theme_css(STYLE))

    def show_fps(self):
        return self.settings.value('showFPS', True, type=bool)

    def preferences(self):
        dlg = QDialog(self.host)
        dlg.setWindowTitle('Settings')
        dlg.setMinimumWidth(365)
        body = QVBoxLayout(dlg)
        body.setContentsMargins(22, 20, 22, 18)
        body.setSpacing(16)
        body.addWidget(label('General', 'title'))
        opts = {}
        for key, text in [('rememberPhone', 'Reopen the last phone'), ('showFPS', 'Show FPS while running')]:
            box = QCheckBox(text)
            box.setChecked(self.settings.value(key, True, type=bool))
            body.addWidget(box)
            opts[key] = box
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button('Cancel', dlg.reject, 'subtle'))
        buttons.addWidget(button('Save', dlg.accept, 'primary'))
        body.addLayout(buttons)
        if dlg.exec():
            for key, box in opts.items():
                self.settings.setValue(key, box.isChecked())
            for w in self.host.windows:
                if w.worker and w.worker.action == 'run':
                    w.face.fps.setVisible(self.show_fps())
        dlg.deleteLater()

    def projects(self):
        try:
            rows = json.loads(self.settings.value('projects', '[]'))
            if isinstance(rows, list):
                return [p for p in rows if isinstance(p, str) and p]
        except (ValueError, TypeError):
            pass
        return []

    def project(self, path, save=True):
        folder = Path(path) if path else None
        if folder and not folder.is_dir():
            folder = None
        self.host.project_dir = folder
        self.host.setWindowTitle(f'Interfaz Symbian S60 Emulator v{__version__}' +
                                 ('   /   ' + folder.name if folder else ''))
        if save and not self.host.auxiliary:
            self.settings.setValue('activeProject', str(folder) if folder else '')

    def new_project(self):
        path = QFileDialog.getExistingDirectory(self.host, 'Create or choose a project folder')
        if path:
            projects = list(dict.fromkeys([path, *self.projects()]))
            self.settings.setValue('projects', json.dumps(projects))
            self.project(path)

    def manage(self):
        dlg = QDialog(self.host)
        dlg.setWindowTitle('Manage projects')
        dlg.resize(550, 385)
        body = QVBoxLayout(dlg)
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
                if Path(path) == self.host.project_dir:
                    projects.setCurrentItem(row)
            if projects.currentRow() == -1 and projects.count():
                projects.setCurrentRow(0)

        def action(what):
            row = projects.currentItem()
            if not row:
                return
            path = row.data(Qt.UserRole)
            if what == 'remove':
                self.settings.setValue('projects', json.dumps([x for x in self.projects() if x != path]))
                if self.host.project_dir == Path(path):
                    self.project('')
                refresh()
            elif not Path(path).is_dir():
                QMessageBox.warning(dlg, 'Projects', 'Folder not found.')
            elif what == 'folder':
                QDesktopServices.openUrl(QUrl.fromLocalFile(path))
            else:
                self.project(path)
                dlg.accept()

        def create():
            self.new_project()
            refresh()

        buttons.addWidget(button('New project', create))
        buttons.addWidget(button('Open folder', lambda: action('folder')))
        buttons.addWidget(button('Remove from list', lambda: action('remove')))
        buttons.addStretch()
        buttons.addWidget(button('Use project', lambda: action('use'), 'primary'))
        projects.itemDoubleClicked.connect(lambda *_: action('use'))
        refresh()
        dlg.exec()
        dlg.deleteLater()

    def shortcuts(self, edit=False):
        self.host.release()
        dialog = KeyboardDialog(self.host, edit)
        dialog.exec()
        dialog.deleteLater()
        self.host.face.setFocus()

    def news(self):
        dlg = QDialog(self.host)
        dlg.setWindowTitle("What's new")
        dlg.resize(610, 485)
        layout = QVBoxLayout(dlg)
        layout.addWidget(label('Interfaz Symbian S60 Emulator v' + __version__, 'title'))
        text = QTextBrowser()
        text.setMarkdown(NOTES)
        layout.addWidget(text)
        layout.addWidget(button('Close', dlg.accept), 0, Qt.AlignRight)
        dlg.exec()
        dlg.deleteLater()

    def feedback(self):
        dlg = QDialog(self.host)
        dlg.setWindowTitle('Send feedback')
        body = QVBoxLayout(dlg)
        body.setContentsMargins(24, 20, 24, 16)
        body.setSpacing(16)
        text = QLabel('For technical support, email <a href="mailto:devsupport@interfaz.ro">devsupport@interfaz.ro</a>.')
        text.setOpenExternalLinks(True)
        text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        body.addWidget(text)
        body.addWidget(button('Close', dlg.accept), 0, Qt.AlignRight)
        dlg.exec()
        dlg.deleteLater()

    def check_updates(self):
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
            if hasattr(dialog, 'bind'):
                dialog.bind(worker)

    def frame(self):
        profiler = self.dialogs.get('profiler')
        if profiler:
            profiler.frame()

    def tool(self, key):
        from .developer import create_tool
        self.host.release()
        if key not in self.dialogs:
            dialog = self.dialogs[key] = create_tool(key, self.host)
            dialog.finished.connect(lambda: self.dialogs.pop(key, None))
            dialog.finished.connect(dialog.deleteLater)
            if hasattr(dialog, 'bind'):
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
