"""Interfaz Symbian S60 Emulator for Windows. The emulated phone has its own persistent drives."""
from pathlib import Path
import logging, sys, os, threading, time, json
from PySide6.QtWidgets import (QApplication,QMainWindow,QHBoxLayout,QVBoxLayout,QListWidget,QPushButton,
    QLineEdit,QComboBox,QDialog,QMessageBox,QFileDialog,QAbstractItemView,QSizePolicy,QSplitter)
from PySide6.QtCore import QSettings
from studio import devices
from PySide6.QtCore import Qt,QEvent,QTimer,QLockFile,QLocale,QSize,QSignalBlocker
from PySide6.QtGui import QImage,QIcon,QDesktopServices,QPixmap,QPainter,QPen,QColor,QTransform
from studio.design import apply_style, label, button, panel, PhoneItem, icon
from studio.phone_menu import PhoneMenu
from studio.devices import ROOT,DATA,PHONES,DEFAULT_PHONE
from studio.profiles import ProfileDialog,load_profiles
from studio.editor import Editor
from studio.thumbnails import SkinThumbnails
from studio.library import VIEWS
from studio.canvas import Face
from studio.skins import KEYS
from studio.keymap import FLIP_KEYS, qcode
from studio.runner import Runner,poweroff
from studio.variants import active as active_firmware
from studio import __version__, early_import, rom_library
import machine

HOST={Qt.Key_Up:'up',Qt.Key_Down:'down',Qt.Key_Left:'left',Qt.Key_Right:'right',
      Qt.Key_F13:'media-open',Qt.Key_F14:'media-close',Qt.Key_F15:'f15',Qt.Key_F16:'f16',Qt.Key_F20:'multimedia',Qt.Key_F21:'gallery',
      Qt.Key_MediaPlay:'play',Qt.Key_MediaPause:'play',Qt.Key_MediaTogglePlayPause:'play',
      Qt.Key_MediaStop:'stop',Qt.Key_MediaNext:'next',Qt.Key_MediaPrevious:'prev',
      Qt.Key_VolumeUp:'f11',Qt.Key_VolumeDown:'f12',Qt.Key_CameraFocus:'f15',Qt.Key_Camera:'f16',
      Qt.Key_Return:'f6',Qt.Key_Enter:'f6',Qt.Key_Backspace:'backspace',Qt.Key_Space:'spc',
      Qt.Key_Asterisk:'f9',Qt.Key_NumberSign:'f10',
      **{getattr(Qt,'Key_F'+str(n)):'f'+str(n) for n in range(2,13)},
      **{ord(n):n.lower() for n in '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'}}

E72_HOST={Qt.Key_Shift:'shift',Qt.Key_Comma:'comma',Qt.Key_Period:'dot',
          Qt.Key_Question:'question',Qt.Key_Apostrophe:'apostrophe',Qt.Key_At:'at',
          Qt.Key_Exclam:'exclamation',Qt.Key_F1:'fn',Qt.Key_F14:'sym'}
N93_VIEWS={Qt.Key_F13:'Landscape',Qt.Key_F14:'Open',Qt.Key_F17:'Camera 90'}
N93_ANGLES={'Landscape':90,'Camera 90':-90}

def menu_icon():
    pix=QPixmap(60,60)
    pix.fill(Qt.transparent)
    paint=QPainter(pix)
    paint.setPen(QPen(QColor('#292421'),5,Qt.SolidLine,Qt.RoundCap))
    for y in (14,30,46):paint.drawLine(7,y,53,y)
    paint.end()
    return QIcon(pix)


class Studio(QMainWindow):
    def __init__(self,profile_error=None):
        super().__init__()
        self.setWindowTitle(f'Interfaz Symbian S60 Emulator v{__version__}')
        self.setWindowIcon(QIcon(icon()))
        self.profile_error=profile_error
        self.worker=None;self.closing=False;self.used=False;self.editing=False;self.problem=None;self.last=''
        self.live_ready=False;self.sending_package=False;self.flip_frame=None
        self.camera_window=None
        base=panel('main');self.setCentralWidget(base)
        root=QVBoxLayout(base);root.setSpacing(0);root.setContentsMargins(0,0,0,0)
        self.splitter=QSplitter(Qt.Horizontal)
        self.splitter.setObjectName('phonePanels')
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        root.addWidget(self.splitter,1)
        side=panel('side');side.setMinimumWidth(206);self.splitter.addWidget(side)
        self.side=side
        self.uptime=QTimer(self);self.uptime.setInterval(1000)
        self.uptime.timeout.connect(self.tick)
        column=QVBoxLayout(side);column.setContentsMargins(0,0,0,0);column.setSpacing(0)
        v=QVBoxLayout();v.setContentsMargins(12,21,12,12);v.setSpacing(12)
        column.addLayout(v,1)
        brand=QHBoxLayout();brand.setContentsMargins(6,0,0,0);brand.setSpacing(10)
        mark=label('')
        dpr=mark.devicePixelRatioF()
        size=round(44*dpr)
        badge=icon().scaled(size,size,Qt.KeepAspectRatio,Qt.SmoothTransformation)
        badge.setDevicePixelRatio(dpr);mark.setPixmap(badge)
        brand.addWidget(mark)
        brandtext=QVBoxLayout();brandtext.setSpacing(0)
        wordmark=QHBoxLayout();wordmark.setSpacing(6)
        wordmark.addWidget(label('Interfaz','brand'),0,Qt.AlignBaseline)
        wordmark.addWidget(label(f'v{__version__}','version'),0,Qt.AlignBaseline)
        wordmark.addStretch()
        brandtext.addLayout(wordmark)
        brandtext.addWidget(label('Symbian S60 Emulator','small'))
        brand.addLayout(brandtext);brand.addStretch()
        v.addLayout(brand);v.addSpacing(9)
        self.search=QLineEdit();self.search.setPlaceholderText('Find a model or code');self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter);v.addWidget(self.search)
        self.list=QListWidget();self.list.setMouseTracking(True);self.list.setItemDelegate(PhoneItem(self.list))
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel);self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for m in PHONES:self.list.addItem(m.title)
        v.addWidget(self.list,1)
        self.add=button('Add profile',self.add_profile)
        self.add.setFocusPolicy(Qt.StrongFocus)
        self.note=label('');self.note.setAlignment(Qt.AlignCenter);self.note.hide()
        v.addWidget(self.note)
        self.side_footer=panel('bottom')
        actions=QHBoxLayout(self.side_footer);actions.setContentsMargins(12,12,12,12)
        actions.addWidget(self.add)
        column.addWidget(self.side_footer)
        main_panel=panel('workspace')
        self.splitter.addWidget(main_panel)
        self.splitter.setStretchFactor(0,0)
        self.splitter.setStretchFactor(1,1)
        self.layout_settings=QSettings(str(devices.DATA/'layout.ini'),QSettings.IniFormat)
        try:width=int(self.layout_settings.value('sidebarWidth',224))
        except (ValueError,TypeError):width=224
        self.splitter.setSizes([max(206,min(4096,width)),1000])
        self.splitter.splitterMoved.connect(self.sidebar_resized)
        self.divider=self.splitter.handle(1)
        self.divider.setToolTip('Drag to resize the phone list. Double-click to reset.')
        body=QVBoxLayout(main_panel);body.setSpacing(0);body.setContentsMargins(0,0,0,0)
        top=panel('top');bar=QHBoxLayout(top);bar.setContentsMargins(21,21,21,21);bar.setSpacing(9)
        hd=QVBoxLayout();hd.setSpacing(0);self.title=label('','title');self.detail=label('')
        hd.addWidget(self.title);hd.addWidget(self.detail);bar.addLayout(hd,1)
        self.menu_button=QPushButton()
        self.menu_button.setAccessibleName('Menu')
        self.menu_button.setToolTip('Menu')
        self.menu_button.setObjectName('menuButton')
        self.menu_button.setCursor(Qt.PointingHandCursor)
        self.menu_button.setIcon(menu_icon())
        self.menu_button.setIconSize(QSize(20,20))
        self.menu_button.setFixedSize(38,34)
        self.menu_button.setStyleSheet('QPushButton {padding:0px;} QPushButton::menu-indicator {image:none;width:0px;}')
        self.menu=PhoneMenu(self.menu_button)
        self.menu_button.setMenu(self.menu)
        self.ram=self.menu.addAction('Memory',self.memory_dialog)
        self.ram.setToolTip('Set phone RAM, storage and local engine RAM')
        self.rom=self.menu.addAction('Import ROM',self.import_rom)
        self.rom_folder=self.menu.addAction('Open ROM folder',self.open_rom_folder)
        self.package=self.menu.addAction('Add package',self.send_package)
        self.card=self.menu.addAction('Memory card',self.open_card)
        self.menu.addSeparator()
        self.skin=self.menu.addAction('Skin')
        self.skin.setCheckable(True)
        self.skin.toggled.connect(self.toggle)
        self.camera=self.menu.addAction('PC camera',self.camera_dialog)
        self.menu.addSeparator()
        def rotation_action(title, shortcut, step):
            action=self.menu.addAction(title,lambda: self.rotate_phone(step))
            action.setShortcut(shortcut)
            action.setAutoRepeat(False)
            self.addAction(action)
            return action
        self.rotate_right=rotation_action('Rotate right','Ctrl+R',1)
        self.rotate_left=rotation_action('Rotate left','Ctrl+Shift+R',-1)
        self.reset_rotation=rotation_action('Reset rotation','Ctrl+0',0)
        self.menu.addAction('Fit to window',self.face_fit)
        self.menu.addSeparator()
        self.help=self.menu.addAction('Help',self.guide)
        self.about=self.menu.addAction('About',self.show_about)
        self.start=button('Start',self.activate,'primary');self.start.setMinimumWidth(94)
        bar.addWidget(self.menu_button)
        bar.addWidget(self.start)
        body.addWidget(top)
        content=QHBoxLayout();content.setSpacing(0);body.addLayout(content,1)
        self.face=Face();content.addWidget(self.face,1)
        self.divider.installEventFilter(self)
        self.editor=Editor(self.face,self.report);self.editor.hide();content.addWidget(self.editor)
        self.editor.doneRequested.connect(lambda: self.skin.setChecked(False))
        self.thumbnails=SkinThumbnails(self.list,self.editor)
        self.face.installEventFilter(self);self.face.key.connect(self.key);self.face.touch.connect(self.touch);self.face.hint.connect(self.report)
        bottom=panel('bottom');foot=QHBoxLayout(bottom);foot.setContentsMargins(12,12,12,12)
        foot.setSpacing(12)
        self.info=label('');self.info.setWordWrap(True);self.info.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        self.view=QComboBox()
        self.view.setMinimumWidth(94)
        self.view.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        height=max(36,self.add.sizeHint().height(),self.view.sizeHint().height())
        self.add.setFixedHeight(height)
        self.view.setFixedHeight(height)
        bottom.setMinimumHeight(height+25)
        self.view.setFocusPolicy(Qt.NoFocus)
        self.view.setToolTip('Choose the keypad, media controls or closed slide. Each has its own skin.')
        self.view.currentTextChanged.connect(self.switch_view)
        self.editor.viewRequested.connect(self.view.setCurrentText)
        # Separate footer panels retain the full-height divider.
        foot.addWidget(self.view)
        foot.addWidget(self.info,1)
        body.addWidget(bottom)
        self.footer=bottom
        self.footer.installEventFilter(self)
        self.list.currentRowChanged.connect(self.choose);self.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
        size=QApplication.primaryScreen().availableGeometry()
        self.resize(min(1170,size.width()-28),min(926,size.height()-67))
        self.setMinimumSize(877,582)
    def sidebar_resized(self,position,index):
        self.layout_settings.setValue('sidebarWidth',self.splitter.sizes()[0])

    def face_fit(self):
        self.face.fit()
        self.face.setFocus()
    def rotate_phone(self,step):
        if self.editing:return
        self.release()
        self.face.cancel()
        self.face.rotation=(self.face.rotation+step)%4 if step else 0
        self.face_fit()
        self.reset_rotation.setEnabled(bool(self.face.rotation))
        angle=self.face.rotation*90
        self.report('View rotated '+str(angle)+' degrees. Ctrl+0 restores the original view.' if angle
                    else 'Original view. Ctrl+R rotates right. Ctrl+Shift+R rotates left.')
    def tick(self):
        if self.worker and self.worker.action=='run':
            now=time.monotonic()
            elapsed=int(now-self.started)
            self.face.update_fps(now)
            self.note.setText('%02d:%02d'%divmod(elapsed,60))
            self.note.show()
    def report(self,s):self.info.setText(s)
    def filter(self,q):
        q=q.strip().casefold()
        for i,m in enumerate(PHONES):
            self.list.setRowHidden(i,q not in (m.title+' '+m.code+' '+m.edition).casefold())
        if not q:self.list.scrollToItem(self.list.currentItem())
    def add_profile(self):
        if self.worker or self.profile_error is not None:return
        self.release()
        dialog=ProfileDialog(self,self.phone)
        if dialog.exec()==QDialog.Accepted:
            phone=dialog.phone
            row=PHONES.index(phone)
            with QSignalBlocker(self.list):
                self.list.insertItem(row,phone.title)
                self.thumbnails.inserted(row)
            self.search.clear()
            if self.editing:self.skin.setChecked(False)
            self.list.setCurrentRow(row)
            self.list.scrollToItem(self.list.currentItem())
        dialog.deleteLater()
        self.face.setFocus()
    def choose(self,i):
        if i<0:return
        if self.camera_window:self.camera_window.close()
        m=PHONES[i];self.phone=m
        self.flip_frame=None
        self.face.rotation=0
        self.title.setText(m.display_name);self.detail.setText('   /   '.join([m.edition,m.code,'%d x %d'%m.size]))
        self.face.down.clear();self.face.frame=QImage();self.face.native=m.size;self.face.touch_enabled=m.touch
        self.view.blockSignals(True);self.view.clear()
        self.view.addItems(VIEWS.get(m.board_code,('Keypad',)))
        self.view.setToolTip('Choose a flip position. F13 Landscape, F14 Open, F17 Camera 90.' if m.board_code=='RM-55'
                             else 'Choose the keypad, media controls or closed slide. Each has its own skin.')
        self.view.setVisible(self.view.count()>1)
        self.view.blockSignals(False)
        self.editor.model_changed(m);self.state()
        self.face.setFocus()
    def send_view_key(self,action):
        code=qcode(self.phone,action)
        if code and self.worker and self.worker.action=='run' and not self.worker.stopping and not self.face.frame.isNull():
            self.worker.send('key',code,True)
            self.worker.send('key',code,False)
    def show_flip_frame(self,view):
        # ShmFb returns the fixed portrait panel. On the N93 the LCD turns
        # independently of the keypad, already in position in each photo.
        img=self.flip_frame
        angle=N93_ANGLES.get(view)
        if angle and img.width()<img.height():
            img=img.transformed(QTransform().rotate(angle))
        self.face.set_frame(img)
    def switch_view(self,view):
        self.release()
        self.face.rotation=0
        was_media=self.editor.view=='Media'
        self.editor.model_changed(self.phone,view)
        if self.phone.board_code=='RM-55' and view in FLIP_KEYS:
            if self.flip_frame is not None:self.show_flip_frame(view)
            self.send_view_key(FLIP_KEYS[view])
        elif was_media!=(view=='Media'):self.send_view_key('media-open' if view=='Media' else 'media-close')
        self.face.setFocus()
        self.state()
    def package_state(self):
        m=self.phone;w=self.worker
        enabled=False
        if not m.engine or m.engine in ('nokian70','nokia7650','nokia6630'):tip='Package transfer is unavailable on this model.'
        elif not m.state.exists():tip='Import firmware and start the phone once before adding packages.'
        elif not w:
            enabled=True
            tip='Copy SIS, SISX, JAR or JAD files to E:\\Install.'
        elif m.legacy:tip='Stop this phone to copy a package to the memory card.'
        elif w.action!='run' or w.stopping:tip='Wait for the current operation to finish.'
        elif self.sending_package:tip='Sending the package to the Symbian installer...'
        elif not self.live_ready or self.face.frame.isNull():
            tip='Waiting for the Symbian installer connection. You can also stop the phone and copy files to E:\\Install.'
        else:
            enabled=True
            tip='Open one SIS or SISX file in the Symbian installer on this phone.'
        self.package.setEnabled(enabled)
        self.package.setToolTip(tip)
    def state(self):
        m=self.phone;ready=bool(m.engine and m.state.exists());busy=bool(self.worker);playing=busy and self.worker.action=='run'
        stored=rom_library.current(m)
        running=playing and not self.worker.stopping
        self.list.setEnabled(not busy);self.search.setEnabled(not busy)
        self.add.setEnabled(not busy and self.profile_error is None)
        self.rom.setEnabled(not busy and (bool(m.engine) or early_import.handles(m)))
        self.rom_folder.setVisible(bool(stored))
        self.rom_folder.setEnabled(not busy)
        self.package_state()
        self.camera.setEnabled(not busy or running)
        from studio.memory import storage_layout
        has_card=bool(storage_layout(m)[1])
        self.card.setEnabled(ready and not busy and has_card)
        self.card.setToolTip('No card controller on this profile.' if not has_card else
                             'Stop the phone before opening the card.' if busy else
                             'Import a ROM first.' if not ready else 'Browse drive E and transfer files and folders')
        self.start.setText('Stop' if playing else 'Start')
        self.start.setObjectName('stop' if playing else 'primary')
        self.start.style().unpolish(self.start);self.start.style().polish(self.start)
        self.start.setEnabled(running or (not busy and ready))
        self.skin.setText('Done editing skin' if self.editing else 'Skin')
        self.rotate_right.setEnabled(not self.editing)
        self.rotate_left.setEnabled(not self.editing)
        self.reset_rotation.setEnabled(not self.editing and bool(self.face.rotation))
        self.list.setProperty('runningPhone',m.code if playing else '')
        self.list.viewport().update()
        if not busy:
            self.face.caption='POWER OFF' if ready else ('ROM STORED' if stored else 'NO ROM')
        if self.editing:self.report('Scroll to zoom. Right-drag to pan. Changes are saved automatically.')
        elif playing:self.report('F5 Left softkey    /    Enter OK    /    F7 Right softkey    /    F8 Menu')
        elif ready:self.report('Firmware '+active_firmware(m)[0]+' is ready. Virtual phone data stays on this PC.')
        elif stored and m.engine:self.report('Choose Import ROM, then Use saved ROM to build the phone.')
        elif stored:self.report(f'Firmware {stored["version"]} imported. No emulated board for {m.code} yet.')
        elif not m.engine:self.report('ROM import and skin editing available. No emulated board for '+m.code+' yet.')
        elif not busy and not machine.ready():self.report('Close the emulator and run Setup Engine.cmd before importing your first ROM.')
        else:self.report(('Experimental profile. ' if m.experimental else '')+'Import firmware for '+m.code+'.')
        self.face.update()
    def toggle(self,on):
        self.release();self.editing=on;self.editor.set_edit(on);self.state()
    def activate(self):
        if self.worker:
            if self.worker.action!='run' or self.worker.stopping:return
            self.release();self.worker.stop();self.state();self.report('Stopping the virtual phone...')
        else:
            if 'display' not in self.face.zones:
                QMessageBox.information(self,'Skin','Map the screen in the skin editor before starting.');return
            if self.editing:self.skin.trigger()
            self.face.caption='STARTING';self.launch('run')
    def open_rom_folder(self):
        from PySide6.QtCore import QUrl
        if rom_library.current(self.phone):
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(rom_library.folder(self.phone))))
    def import_rom(self):
        from studio.firmware import FirmwareDialog
        dialog=FirmwareDialog(self,self.phone)
        if dialog.exec() and dialog.pairs:self.launch('build',dialog.pairs,dialog.version)
        dialog.deleteLater()
    def camera_dialog(self):
        from studio.camera import CameraDialog
        from studio.runner import CAMERA_MODELS
        self.release()
        if self.worker and (self.worker.action!='run' or self.worker.stopping):return
        if not self.camera_window:
            if self.worker and self.phone.engine in CAMERA_MODELS:
                dialog=CameraDialog(self,can_transfer=False,live_runner=self.worker)
            else:
                dialog=CameraDialog(self,can_transfer=not self.worker and self.package.isEnabled())
            self.camera_window=dialog
            dialog.finished.connect(self._camera_closed)
            dialog.show()
        if self.camera_window.isMinimized():self.camera_window.showNormal()
        self.camera_window.raise_()
        self.camera_window.activateWindow()
    def _camera_closed(self,result):
        window,self.camera_window=self.camera_window,None
        path=window.transfer_path if result==QDialog.Accepted else None
        window.deleteLater()
        if path and not self.worker and self.package.isEnabled():
            self.launch('photo',[(path,path.name)])
        self.face.setFocus()
    def open_card(self):
        if self.worker or not self.card.isEnabled():return
        from studio.card_browser import CardBrowser
        self.used=True
        dialog=CardBrowser(self,self.phone)
        dialog.exec()
        dialog.deleteLater()
        self.face.setFocus()
    def send_package(self):
        if not self.package.isEnabled():return
        if self.worker:
            self.release()
            try:self.install_package(self.worker)
            finally:self.face.setFocus()
            return
        paths,_=QFileDialog.getOpenFileNames(self,'Copy to E:\\Install','','Apps and themes (*.sis *.sisx *.jar *.jad)')
        if not paths:return
        pairs=[(Path(f),Path(f).name) for f in paths]
        if any(f.suffix.lower() not in ('.sis','.sisx','.jar','.jad') for f,_ in pairs):return
        self.launch('package',pairs)
    def install_package(self,session):
        # Either dialog can outlive the session that opened it.
        def connected():
            if self.worker is session and self.package.isEnabled():return True
            QMessageBox.warning(self,'Add package','The installer connection changed. The package was not sent.')
            return False
        filename,_=QFileDialog.getOpenFileName(self,'Open in Symbian installer','','Symbian packages (*.sis *.sisx)')
        if not filename or not connected():return
        path=Path(filename)
        if path.suffix.lower() not in ('.sis','.sisx'):
            QMessageBox.warning(self,'Add package','Choose a SIS or SISX file. To copy JAR or JAD files, stop the phone first.');return
        question=(f'Send "{path.name}" to {self.phone.display_name} ({self.phone.code}) and open it in the Symbian installer?'
                  '\n\nReview the installation prompts on the virtual phone.')
        answer=QMessageBox.question(self,'Add package',question,QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)
        if answer!=QMessageBox.Yes or not connected():return
        self.sending_package=True;self.package_state()
        self.report('Sending '+path.name+' to the Symbian installer...')
        try:
            if session.install(path) is False:self.install_error('The installer connection is unavailable.')
        except (OSError,ValueError,RuntimeError) as exc:self.install_error(str(exc))
    def install_ready(self,ready):
        self.live_ready=ready
        if ready:self.sending_package=False
        self.package_state()
    def install_error(self,message):
        self.sending_package=False;self.package_state()
        if not self.closing:
            self.report('Could not open the package in the Symbian installer.')
            QMessageBox.warning(self,'Add package',message)
    def launch(self,action,pairs=(),version=None):
        if self.worker:return
        if self.camera_window:self.camera_window.close()
        self.problem=None;self.last=''
        if self.phone.engine:self.used=True
        w=self.worker=Runner(self.phone,action,pairs)
        if version:w.version=version
        w.message.connect(self.report);w.failed.connect(self.failure);w.success.connect(self.result)
        w.frame.connect(self.show_frame);w.finished.connect(self.finished)
        if action=='run':
            self.live_ready=False;self.sending_package=False
            w.install_ready.connect(self.install_ready);w.install_error.connect(self.install_error)
        if action=='run':
            self.started=time.monotonic()
            self.face.start_fps(self.started)
            self.uptime.start()
        self.state();self.face.setFocus();w.start()
    def failure(self,s):self.problem=s
    def result(self,s):self.last=s
    def show_frame(self,img):
        self.face.pending_frame=True
        if self.face.frame.isNull() and not self.editing:
            if self.phone.legacy:self.report('First boot can take several minutes. Leave the phone running at the Nokia logo.')
            elif self.phone.board_code=='RM-807':self.report('First boot can take several minutes. Keep the phone running while the dots move.')
            else:self.report('Startup can take a minute.    /    F5 Left    /    Enter OK    /    F7 Right    /    F8 Menu')
        first=self.face.frame.isNull()
        if self.phone.board_code=='RM-55':
            self.flip_frame=img
            self.show_flip_frame(self.view.currentText())
        else:self.face.set_frame(img)
        if first:
            self.package_state()
            view=self.view.currentText()
            if view=='Media':self.send_view_key('media-open')
            elif self.phone.board_code=='RM-55' and view!='Open':self.send_view_key(FLIP_KEYS[view])
    def finished(self):
        if self.camera_window:self.camera_window.close()
        self.flip_frame=None
        self.uptime.stop();self.note.hide();self.note.clear()
        self.face.fps.hide()
        self.face.pending_frame=False
        w=self.worker;self.worker=None;w.deleteLater();self.face.down.clear();self.face.frame=QImage();self.state()
        if self.last:self.report(self.last)
        if self.closing:self.close()
        elif self.problem:QMessageBox.warning(self,'Interfaz Symbian S60 Emulator',self.problem)
    def release(self):
        if self.face.touch_enabled and self.face.mousekey=='display':
            self.touch(*getattr(self.face,'last_touch',(0,0)),False)
        self.face.mousekey=''
        for k in list(self.face.down):self.key(k,False)
    def key(self,k,down):
        if self.editing:return
        if down==(k in self.face.down):return
        if down:self.face.down.add(k)
        else:self.face.down.discard(k)
        self.face.update()
        if self.worker and self.worker.action=='run' and not self.worker.stopping and not self.face.frame.isNull():
            code=qcode(self.phone,k)
            if code:self.worker.send('key',code,down)
            elif down:self.report(KEYS.get(k,k)+' has no input route for this phone.')
        elif down and k=='f4' and self.start.isEnabled() and not self.worker:self.activate()
        elif self.worker:return
        elif down:self.report('Key   /   '+KEYS.get(k,k)+'       The phone is off.')
    def touch(self,x,y,down):
        if self.worker and self.worker.action=='run' and not self.worker.stopping and not self.face.frame.isNull():self.worker.send('ptr',x,y,down)
    def eventFilter(self,o,e):
        if o==getattr(self,'footer',None) and e.type()==QEvent.Resize:
            self.side_footer.setFixedHeight(e.size().height())
        if o==self.divider and e.type()==QEvent.MouseButtonDblClick and e.button()==Qt.LeftButton:
            self.splitter.setSizes([224,1000])
            self.layout_settings.remove('sidebarWidth')
            return True
        if o==self.face:
            if e.type()==QEvent.FocusOut:self.release()
            if not self.editing and e.type() in (QEvent.KeyPress,QEvent.KeyRelease):
                if e.modifiers() & (Qt.ControlModifier|Qt.AltModifier|Qt.MetaModifier):return False
                if self.phone.board_code=='RM-55' and e.key() in N93_VIEWS:
                    if e.type()==QEvent.KeyPress and not e.isAutoRepeat():
                        self.view.setCurrentText(N93_VIEWS[e.key()])
                    return True
                k=HOST.get(e.key())
                if self.phone.board_code=='RM-530':k=E72_HOST.get(e.key(),k)
                if k:
                    arrows=('up','right','down','left')
                    if k in arrows:k=arrows[(arrows.index(k)-self.face.rotation)%4]
                    if k in ('media-open','media-close') and self.view.findText('Media')>=0:
                        if e.type()==QEvent.KeyPress and not e.isAutoRepeat():
                            self.view.setCurrentText('Media' if k=='media-open' else 'Keypad')
                        return True
                    if not e.isAutoRepeat():self.key(k,e.type()==QEvent.KeyPress)
                    return True
        return super().eventFilter(o,e)
    def memory_dialog(self):
        from studio.memory_dialog import MemoryDialog
        self.release()
        dialog=MemoryDialog(self,self.phone)
        if dialog.exec()==QDialog.Accepted:
            if dialog.engine.value()!=dialog.initial[1]:
                self.report('Memory saved. Close and reopen the emulator to apply engine RAM.')
            elif dialog.storage_values()!=dialog.initial[2:]:
                self.report('Storage saved. Start this phone again to use the selected volumes.')
            elif dialog.board and dialog.board.value()!=dialog.initial[0]:
                self.report('Phone RAM saved for the next start of this phone.')
        dialog.deleteLater()
        self.face.setFocus()
    def show_about(self):
        from studio.help_dialog import AboutDialog
        self.release()
        if not hasattr(self, 'about_window'):
            self.about_window = AboutDialog(self)
        self.about_window.open()
    def guide(self):
        from studio.help_dialog import HelpDialog
        self.release()
        if not hasattr(self, 'help_window'):
            self.help_window = HelpDialog(self)
        self.help_window.show()
        self.help_window.raise_()
        self.help_window.activateWindow()
    def closeEvent(self,e):
        if self.camera_window:self.camera_window.close()
        if self.worker:
            e.ignore()
            if self.worker.action=='run':
                self.closing=True;self.activate();self.report('Closing session...')
            else:self.report('Wait for the transfer to finish before closing the emulator.')
            return
        if self.used:poweroff()
        e.accept()

def main():
    DATA.mkdir(exist_ok=True)
    logging.basicConfig(filename=str(DATA/'studio.log'),level=logging.WARNING,format='%(asctime)s %(message)s')
    sys.excepthook=lambda *exc:logging.error('Unhandled error',exc_info=exc)
    QLocale.setDefault(QLocale(QLocale.English,QLocale.UnitedKingdom))
    QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
    app=QApplication(sys.argv);app.setApplicationVersion(__version__);apply_style(app)
    lock=QLockFile(str(DATA/'studio.lock'));lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None,'Interfaz Symbian S60 Emulator','The emulator is already open.');return
    try:
        load_profiles()
        profile_error=None
    except (OSError,ValueError) as exc:
        profile_error=str(exc)
    window=Studio(profile_error)
    if profile_error is not None:
        window.add.setToolTip('Check .local/custom-profiles.json and restart to add a profile.')
        QMessageBox.warning(window,'Phone profiles',
            'Could not load .local/custom-profiles.json. The file was left unchanged.\n'+profile_error)
    code=next((arg[8:] for arg in sys.argv[1:] if arg.startswith('--model=')),None)
    if code:
        window.list.setCurrentRow(next((i for i,m in enumerate(PHONES) if m.code==code.upper()),window.list.currentRow()))
    window.show()
    if '--start' in sys.argv and window.start.isEnabled():
        QTimer.singleShot(100,window.start.click)
    sys.exit(app.exec())
if __name__=='__main__':main()
