"""Interfaz Symbian S60 Emulator for Windows. The emulated phone has its own persistent drives."""
from pathlib import Path
import logging, sys, os, threading, time, json, weakref
from PySide6.QtWidgets import (QApplication,QMainWindow,QHBoxLayout,QVBoxLayout,QListWidget,QPushButton,
    QLineEdit,QComboBox,QDialog,QMessageBox,QFileDialog,QAbstractItemView,QSizePolicy,QSplitter)
from PySide6.QtCore import QSettings
from studio import devices
from PySide6.QtCore import Qt,QEvent,QTimer,QLockFile,QLocale,QSize,QSignalBlocker
from PySide6.QtGui import QImage,QIcon,QDesktopServices,QPixmap,QPainter,QPen,QColor,QTransform
from studio.design import apply_style, label, button, panel, PhoneItem, icon
from studio.phone_menu import PhoneMenu, menu_icon
from studio.workspace import Workspace
from studio.operator_dialog import OperatorDialog, operator_name
from studio.activity_log import ActivityLog
from studio.devices import ROOT,DATA,PHONES,DEFAULT_PHONE
from studio.profiles import ProfileDialog,load_profiles
from studio.editor import Editor
from studio.thumbnails import SkinThumbnails
from studio.library import VIEWS
from studio.canvas import Face
from studio.skins import KEYS
from studio.keymap import FLIP_KEYS, qcode
from studio.runner import Runner,poweroff,warm_engine
from guest.legacy_network import LEGACY_NETWORK_MODELS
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
ARROWS=('up','right','down','left')
N93_VIEWS={Qt.Key_F13:'Landscape',Qt.Key_F14:'Open',Qt.Key_F17:'Camera 90'}
N93_ANGLES={'Landscape':90,'Camera 90':-90}

class Studio(QMainWindow):
    # A companion has no Qt parent. Keep it alive if the first window closes.
    open_companions=set()
    windows=weakref.WeakSet()
    def __init__(self,profile_error=None,*,auxiliary=False):
        super().__init__()
        self.auxiliary=auxiliary
        self.setWindowTitle(f'Interfaz Symbian S60 Emulator v{__version__}')
        self.setWindowIcon(QIcon(icon()))
        self.profile_error=profile_error
        self.worker=None;self.closing=False;self.used=False;self.editing=False;self.problem=None;self.last=''
        self.live_ready=False;self.sending_package=False;self.flip_frame=None
        self.camera_window=None
        self.bt_window=None
        self.resource_window=None
        self.recorder_window=None
        self.activity=ActivityLog(self)
        self.companion=None
        self.camera_idle=QTimer(self)
        self.camera_idle.setSingleShot(True)
        self.camera_idle.setInterval(2000)
        self.camera_idle.timeout.connect(self.viewfinder_closed)
        self.camera_requested=False
        base=panel('main');self.setCentralWidget(base)
        root=QVBoxLayout(base);root.setSpacing(0);root.setContentsMargins(0,0,0,0)
        self.splitter=QSplitter(Qt.Horizontal)
        self.splitter.setObjectName('phonePanels')
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        root.addWidget(self.splitter,1)
        side=panel('side');side.setMinimumWidth(206);self.splitter.addWidget(side)
        self.side=side
        self.fps_timer=QTimer(self)
        self.fps_timer.setInterval(1000)
        self.fps_timer.timeout.connect(lambda: self.face.update_fps(time.monotonic()))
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
        top=self.header=panel('top');bar=QHBoxLayout(top);bar.setContentsMargins(16,21,21,21);bar.setSpacing(12)
        hd=QVBoxLayout();hd.setSpacing(0);self.title=label('','title');self.detail=label('')
        hd.addWidget(self.title);hd.addWidget(self.detail);bar.addLayout(hd,1)
        self.menu_button=QPushButton()
        self.menu_button.setAccessibleName('Device menu')
        self.menu_button.setToolTip('Device menu')
        self.menu_button.setObjectName('menuButton')
        self.menu_button.setCursor(Qt.PointingHandCursor)
        self.menu_button.setIcon(menu_icon())
        self.menu_button.setIconSize(QSize(20,20))
        self.menu_button.setFixedSize(38,34)
        self.menu_button.setStyleSheet('QPushButton {padding:0px;} QPushButton::menu-indicator {image:none;width:0px;}')
        bar.insertWidget(0,self.menu_button)
        area=panel('displayArea')
        self.menu=PhoneMenu(self.menu_button,area)
        self.ram=self.menu.addAction('Resources',self.memory_dialog)
        self.rom=self.menu.addAction('Import ROM',self.import_rom)
        self.rom_folder=self.menu.addAction('Open ROM folder',self.open_rom_folder)
        self.package=self.menu.addAction('Install package',self.install_dialog)
        self.explorer=self.menu.addAction('File explorer',self.open_files)
        self.ringtones = self.menu.addAction('Ringtones', self.openRingtones)
        self.skin=self.menu.addAction('Skin')
        self.skin.setCheckable(True)
        self.skin.toggled.connect(self.toggle)
        self.camera=self.menu.addAction('Host camera',self.camera_dialog)
        self.auto_camera=self.menu.addAction('Automatic camera access')
        self.auto_camera.setCheckable(True)
        self.auto_camera.setChecked(self.layout_settings.value('autoCamera',True,type=bool))
        self.auto_camera.setToolTip('Use the selected webcam while a Symbian app requests live video.')
        self.auto_camera.toggled.connect(self.camera_policy)
        self.internet=self.menu.addAction('Internet (virtual SIM)')
        self.internet.setCheckable(True)
        self.internet.toggled.connect(self.set_internet)
        self.operator_action=self.menu.addAction('Operator...',self.edit_operator)
        self.bluetooth=self.menu.addAction('Bluetooth')
        self.bluetooth.setCheckable(True)
        self.bluetooth.toggled.connect(self.set_bluetooth)
        self.bt_files=self.menu.addAction('Bluetooth files...',self.bluetooth_dialog)
        self.screen_lock=self.menu.addAction('Lock / Unlock',self.toggle_screen_lock)
        self.screen_lock.setShortcut('Ctrl+L')
        self.screen_lock.setAutoRepeat(False)
        self.addAction(self.screen_lock)
        def rotation_action(title, shortcut, step):
            action=self.menu.addAction(title,lambda: self.rotate_phone(step))
            action.setShortcut(shortcut)
            action.setAutoRepeat(False)
            self.addAction(action)
            return action
        self.rotate_right=rotation_action('Rotate right','Ctrl+R',1)
        self.rotate_left=rotation_action('Rotate left','Ctrl+Shift+R',-1)
        self.reset_rotation=rotation_action('Reset rotation','Ctrl+0',0)
        fit=self.menu.addAction('Fit to window',self.face_fit)
        keymap=self.menu.addAction('Keyboard mapping',lambda:self.workspace.shortcuts(edit=True))
        self.log_action=self.menu.addAction('Activity log',self.show_activity)
        self.profiler=self.menu.addAction('Game Profiler',lambda:self.workspace.tool('profiler'))
        self.recorder_action=self.menu.addAction('Session Recorder',self.open_recorder)
        self.debugger=self.menu.addAction('Live Debugger',lambda:self.workspace.tool('debugger'))
        self.inspector=self.menu.addAction('Network Inspector',lambda:self.workspace.tool('inspector'))
        for section in ((self.rom,),('Files',self.explorer,self.ringtones,self.package,self.rom_folder),
                        (self.ram,),('Controls',self.rotate_right,self.rotate_left,self.reset_rotation,fit,self.screen_lock,keymap),
                        (self.skin,),('Hardware',self.internet,self.operator_action,self.bluetooth,self.bt_files,self.camera,self.auto_camera),
                        (self.profiler,),(self.recorder_action,),('Developer Options',self.debugger,self.inspector,self.log_action)):
            self.menu.section(*section)
        self.start=button('Start',self.activate,'primary');self.start.setMinimumWidth(94)
        self.camera_stop=button('Stop camera',self.stop_camera,'primary')
        self.camera_stop.setToolTip('Stop the host camera')
        self.camera_stop.hide()
        bar.addWidget(self.camera_stop)
        bar.addWidget(self.start)
        body.addWidget(top)
        content=QHBoxLayout(area);content.setContentsMargins(0,0,0,0);content.setSpacing(0);body.addWidget(area,1)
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
        self.workspace=Workspace(self,HOST,E72_HOST,N93_VIEWS)
        self.list.currentRowChanged.connect(self.choose)
        self.list.setCurrentRow(self.workspace.initial_row())
        self.windows.add(self)
        size=QApplication.primaryScreen().availableGeometry()
        self.resize(min(1170,size.width()-28),min(926,size.height()-67))
        self.setMinimumSize(877,582)
    def install_dialog(self):
        from studio.package_dialog import open_installer
        self.release()
        open_installer(self)
    def open_files(self):
        from studio.phone_files import open_explorer
        if not self.explorer.isEnabled():return
        self.release()
        open_explorer(self)

    def openRingtones(self):
        from studio.ringtones import RingtoneDialog

        if not self.ringtones.isEnabled():
            return
        self.release()
        dialog = RingtoneDialog(self, self.phone, self.worker)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()
            self.face.setFocus()

    def open_recorder(self):
        from studio.recorder import open_recorder
        self.release()
        open_recorder(self)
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
        self.update_pose()
        self.face_fit()
        self.reset_rotation.setEnabled(bool(self.face.rotation))
        angle=self.face.rotation*90
        self.report('View rotated '+str(angle)+' degrees. Ctrl+0 restores the original view.' if angle
                    else 'Original view. Ctrl+R rotates right. Ctrl+Shift+R rotates left.')
    def show_activity(self):
        self.release()
        if self.activity.isMinimized():self.activity.showNormal()
        else:self.activity.show()
        self.activity.raise_()
        self.activity.activateWindow()
    def record(self,source,message):
        self.activity.record(self.phone.display_name,source,message)
    def engine_message(self,message):
        self.record('Engine',message)
        if self.worker and (self.worker.action!='run' or self.face.frame.isNull()):
            self.report(message)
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
            for window in list(self.windows):
                with QSignalBlocker(window.list):
                    window.list.insertItem(row, phone.title)
                    window.thumbnails.inserted(row)
                window.filter(window.search.text())
            self.search.clear()
            if self.editing:self.skin.setChecked(False)
            self.list.setCurrentRow(row)
            self.list.scrollToItem(self.list.currentItem())
        dialog.deleteLater()
        self.face.setFocus()
    def choose(self,i):
        if i<0:return
        self.menu.dismiss()
        if self.recorder_window:self.recorder_window.close()
        if self.resource_window:self.resource_window.close()
        if self.camera_window:self.camera_window.close()
        m=PHONES[i];self.phone=m
        self.workspace.selected(m)
        self.flip_frame=None
        self.face.rotation=0
        self.title.setText(m.display_name);self.detail.setText('   /   '.join([m.edition,m.code,'%d x %d'%m.size]))
        self.face.down.clear();self.face.frame=QImage();self.face.native=m.size;self.face.touch_enabled=m.touch
        self.view.blockSignals(True);self.view.clear()
        self.view.addItems(VIEWS.get(m.board_code,('Keypad',)))
        self.view.setToolTip('Choose a flip position.' if m.board_code=='RM-55'
                             else 'Choose the keypad, media controls or closed slide. Each has its own skin.')
        self.view.setVisible(self.view.count()>1)
        self.view.blockSignals(False)
        self.editor.model_changed(m);self.state()
        self.face.setFocus()
    def update_pose(self):
        if self.worker and self.worker.action=='run' and not self.worker.stopping:
            self.worker.set_pose((self.face.rotation*90 - (90 if self.view.currentText()=='Media' else 0))%360)
    def panel_orientation(self,landscape):
        if self.face.quarters()==1 and bool(self.face.n95_landscape)!=landscape:
            # Release with the original mapping before reversing the pad.
            for k in self.face.down.intersection(ARROWS):self.key(k,False)
        self.face.n95_landscape=landscape
        self.face.update()
    def send_view_key(self,action):
        code=qcode(self.phone,action)
        if code and self.worker and self.worker.action=='run' and not self.worker.stopping and not self.face.frame.isNull():
            self.worker.send('key',code,True)
            self.worker.send('key',code,False)
    def toggle_screen_lock(self):
        # The 808 lock slide springs back. Release only on the same session.
        worker=self.worker
        if (self.phone.board_code!='RM-807' or self.editing or 'lock' in self.face.down
                or not worker or worker.action!='run' or worker.stopping or self.face.frame.isNull()):
            return
        self.key('lock',True)
        QTimer.singleShot(130,self,lambda: self.key('lock',False) if self.worker is worker else None)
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
        self.update_pose()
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
        from studio.runner import CAMERA_MODELS
        self.camera.setEnabled(not busy or running)
        self.auto_camera.setEnabled(m.engine in CAMERA_MODELS)
        supported=bool(m.engine and (not m.legacy or m.engine in LEGACY_NETWORK_MODELS))
        self.internet.setEnabled(not busy and supported)
        self.operator_action.setEnabled(not busy and supported)
        with QSignalBlocker(self.internet):
            self.internet.setChecked(supported and self.layout_settings.value('virtualSIM',False,type=bool))
        self.internet.setToolTip('This phone has no packet data driver yet.' if not supported else
                                 'Stop the phone to change its SIM.' if busy else
                                 'Use the host internet connection')
        self.has_bluetooth=bool(m.engine)
        self.bluetooth.setText('Bluetooth' if self.has_bluetooth else 'Bluetooth (unavailable)')
        with QSignalBlocker(self.bluetooth):
            self.bluetooth.setChecked(self.has_bluetooth and self.layout_settings.value('bluetooth/'+m.id,False,type=bool))
        self.bluetooth.setEnabled(self.has_bluetooth and not busy)
        self.bluetooth.setToolTip('This profile has no working Bluetooth driver.' if not self.has_bluetooth else
                                  'Stop the phone to change Bluetooth.' if busy else
                                  'Use host Bluetooth for nearby device searches')
        self.bt_files.setEnabled(not busy or running)
        self.screen_lock.setVisible(running and m.board_code=='RM-807' and not self.editing)
        if self.bt_window:self.bt_window.refresh()
        from studio.memory import storage_layout
        card_only=bool(m.legacy and storage_layout(m)[1])
        accessible=(card_only and not busy) if m.legacy else (not busy or running)
        self.explorer.setEnabled(ready and accessible)
        supportsRingtones = m.engine in ('nokia3650', 'nokia7650', 'ngage', 'ngageqd')
        self.ringtones.setVisible(supportsRingtones)
        self.ringtones.setEnabled(supportsRingtones and (not busy or running))
        self.explorer.setToolTip('Stop the phone to open the card.' if card_only and running else '')
        self.start.setText('Stop' if playing else 'Start')
        self.start.setObjectName('stop' if playing else 'primary')
        self.start.style().unpolish(self.start);self.start.style().polish(self.start)
        self.start.setEnabled(running or (not busy and ready))
        self.ram.setEnabled(not busy or running)
        if self.resource_window:self.resource_window.bind(self.worker if running else None)
        if self.recorder_window:self.recorder_window.bind(self.worker if running else None)
        if self.companion:
            self.add.setEnabled(False)
            self.rom.setEnabled(False)
        if not busy and any(peer is not self and peer.worker and peer.phone.id==m.id for peer in self.windows):
            for action in (self.start,self.explorer,self.package,self.camera,self.bluetooth,self.rom):
                action.setEnabled(False)
        self.workspace.session(self.worker if running else None)
        self.skin.setText('Done editing skin' if self.editing else 'Skin')
        self.rotate_right.setEnabled(not self.editing)
        self.rotate_left.setEnabled(not self.editing)
        self.reset_rotation.setEnabled(not self.editing and bool(self.face.rotation))
        self.list.setProperty('runningPhone',m.code if playing else '')
        self.list.viewport().update()
        if not busy:
            self.face.caption='POWER OFF' if ready else ('ROM STORED' if stored else 'NO ROM')
        if self.editing:self.report('Scroll to zoom. Right-drag to pan. Changes are saved automatically.')
        elif playing:self.info.clear()
        elif ready:self.report('Firmware '+active_firmware(m)[0])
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
    def set_internet(self,enabled):
        self.layout_settings.setValue('virtualSIM',enabled)
        self.layout_settings.sync()
        self.record('Network','Virtual SIM enabled' if enabled else 'Virtual SIM disabled')
    def edit_operator(self):
        self.release()
        dialog=OperatorDialog(self,self.layout_settings)
        dialog.exec()
        dialog.deleteLater()
    def set_bluetooth(self,enabled):
        self.layout_settings.setValue('bluetooth/'+self.phone.id,enabled)
        self.layout_settings.sync()
        self.record('Bluetooth','Controller enabled' if enabled else 'Controller disabled')
    def bluetooth_dialog(self):
        from studio.bt_dialog import BluetoothDialog
        self.release()
        if self.bt_window is None:self.bt_window=BluetoothDialog(self)
        self.bt_window.refresh()
        self.bt_window.show()
        self.bt_window.raise_()
        return self.bt_window
    def bt_status(self,scan):
        if self.bt_window:self.bt_window.refresh()
        if scan!=self.last_bt_scan:
            self.last_bt_scan=scan
            self.record('Bluetooth',('Visible' if scan & 1 else 'Hidden') if scan & 2 else 'Off')
    def bt_message(self,text):
        self.record('Bluetooth',text)
        if self.bt_window and self.bt_window.isVisible():self.bt_window.feedback(text)
    def bt_received(self,name,data):
        self.record('Bluetooth',f'Received a file ({len(data):,} bytes)')
        self.bluetooth_dialog().incoming(name,data)
    def can_open_peer(self):
        return bool(not self.companion and self.worker and self.worker.action=='run' and
                    not self.worker.stopping and getattr(self.worker,'bluetooth',False) and
                    not self.face.frame.isNull())
    def second_phone(self):
        if not self.can_open_peer():return
        second=Studio(self.profile_error,auxiliary=True)
        self.open_companions.add(second)
        self.companion=second
        second.companion=self
        idx=next((i for i,p in enumerate(PHONES) if p.id!=self.phone.id and
                  p.engine and p.state.exists()),0)
        second.list.setCurrentRow(idx)
        second.state()
        self.state()
        if self.bt_window:self.bt_window.hide()
        second.show()
    def camera_policy(self,enabled):
        self.layout_settings.setValue('autoCamera',enabled)
        self.layout_settings.sync()
        self.viewfinder_closed()
    def stop_camera(self):
        if self.camera_window:self.camera_window.reject()
    def viewfinder_active(self):
        if (self.sender() is not self.worker or not self.worker or self.worker.stopping
                or not self.auto_camera.isChecked() or self.closing):return
        # Ignore a single boot-time sensor probe. Rearm only after the
        # viewfinder actually closes, so a manual stop stays stopped.
        continuing=self.camera_idle.isActive()
        self.camera_idle.start()
        if not continuing or self.camera_requested:return
        self.camera_requested=True
        dialog=self.camera_controls()
        if dialog:dialog.start_automatic()
    def viewfinder_closed(self):
        self.camera_idle.stop()
        self.camera_requested=False
        if self.camera_window:self.camera_window.end_automatic()
    def camera_controls(self):
        from studio.camera import CameraDialog
        from studio.runner import CAMERA_MODELS
        if self.worker and (self.worker.action!='run' or self.worker.stopping):return
        if not self.camera_window:
            if self.worker and self.phone.engine in CAMERA_MODELS:
                dialog=CameraDialog(self,can_transfer=False,live_runner=self.worker)
            else:
                dialog=CameraDialog(self,can_transfer=not self.worker and self.package.isEnabled())
            self.camera_window=dialog
            dialog.finished.connect(self._camera_closed)
            dialog.previewing.connect(self.camera_preview)
            dialog.camera_error.connect(self.camera_error)
        return self.camera_window
    def camera_preview(self,active):
        self.camera_stop.setVisible(active)
        self.record('Camera','Host camera started' if active else 'Host camera stopped')
    def camera_error(self,message):
        self.record('Camera',message)
        self.report(message)
    def camera_dialog(self):
        self.release()
        dialog=self.camera_controls()
        if not dialog:return
        dialog.show()
        if dialog.isMinimized():dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()
    def _camera_closed(self,result):
        self.camera_stop.hide()
        window,self.camera_window=self.camera_window,None
        path=window.transfer_path if result==QDialog.Accepted else None
        window.deleteLater()
        if path and not self.worker and self.package.isEnabled():
            self.launch('photo',[(path,path.name)])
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
        self.record('Installer','Sending package to Symbian')
        self.report('Sending '+path.name+' to the Symbian installer...')
        try:
            if session.install(path) is False:self.install_error('The installer connection is unavailable.')
        except (OSError,ValueError,RuntimeError) as exc:self.install_error(str(exc))
    def install_ready(self,ready):
        if ready and not self.live_ready:self.record('Installer','Ready')
        self.live_ready=ready
        if ready:self.sending_package=False
        self.package_state()
    def install_error(self,message):
        self.record('Installer',message)
        self.sending_package=False;self.package_state()
        if not self.closing:
            self.report('Could not open the package in the Symbian installer.')
            QMessageBox.warning(self,'Add package',message)
    def launch(self,action,pairs=(),version=None):
        if self.worker:return
        if any(other is not self and other.worker and other.phone.id==self.phone.id for other in self.windows):
            self.report('This phone is already open in the other window.')
            return
        if self.camera_window:self.camera_window.close()
        self.problem=None;self.last=''
        if self.phone.engine:self.used=True
        w=self.worker=Runner(self.phone,action,pairs)
        if version:w.version=version
        w.activity.connect(self.record)
        w.message.connect(self.engine_message);w.failed.connect(self.failure);w.success.connect(self.result)
        w.frame.connect(self.show_frame);w.finished.connect(self.finished)
        if action=='run':
            w.n95_landscape.connect(self.panel_orientation)
            w.online=self.internet.isChecked()
            w.operator=operator_name(self.layout_settings)
            w.bluetooth=self.bluetooth.isChecked()
            self.last_bt_scan=None
            self.record('Session','Starting '+self.phone.code)
            if w.online:self.record('Network','Starting virtual SIM')
            if w.bluetooth:
                self.record('Bluetooth','Starting controller')
                w.bt_state.connect(self.bt_status)
                w.bt_message.connect(self.bt_message)
                w.bt_file.connect(self.bt_received)
            w.viewfinder.connect(self.viewfinder_active)
            self.live_ready=False;self.sending_package=False
            w.install_ready.connect(self.install_ready);w.install_error.connect(self.install_error)
            self.face.start_fps(time.monotonic())
            self.face.fps.setVisible(self.workspace.show_fps())
            self.fps_timer.start()
        self.state()
        self.refresh_peers()
        self.face.setFocus();w.start()
    def refresh_peers(self):
        for peer in list(self.windows):
            if peer is not self and (peer is self.companion or peer.phone.id==self.phone.id):
                peer.state()
    def failure(self,s):
        self.problem=s
        self.record('Error',s)
    def result(self,s):
        self.last=s
        self.record('Engine',s)
    def show_frame(self,img):
        self.workspace.frame()
        self.face.pending_frame=True
        first=self.face.frame.isNull()
        if self.phone.board_code=='RM-55':
            self.flip_frame=img
            self.show_flip_frame(self.view.currentText())
        else:self.face.set_frame(img)
        if first:
            self.record('Display',f'First frame ({img.width()} x {img.height()})')
            if not self.editing:self.info.clear()
            self.package_state()
            if self.bt_window:self.bt_window.refresh()
            view=self.view.currentText()
            if view=='Media':self.send_view_key('media-open')
            elif self.phone.board_code=='RM-55' and view!='Open':self.send_view_key(FLIP_KEYS[view])
            self.update_pose()
    def finished(self):
        self.viewfinder_closed()
        self.stop_camera()
        self.face.n95_landscape=None
        self.flip_frame=None
        self.fps_timer.stop()
        self.face.fps.hide()
        self.face.pending_frame=False
        if self.worker.action=='run':self.record('Session','Stopped')
        w=self.worker;self.worker=None;w.deleteLater();self.face.down.clear();self.face.frame=QImage();self.state()
        self.refresh_peers()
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
            # Both N95 landscape poses use the same Avkon layout. When the
            # camera keys are underneath, the physical pad is upside down.
            route=k
            if k in ARROWS and self.face.n95_landscape and self.face.quarters()==1:
                route=ARROWS[(ARROWS.index(k)+2)%4]
            code=qcode(self.phone,route)
            if code and k in ('f15','f16') and self.phone.board_code in ('RM-159','RM-320'):
                # The N95 shutter makes two contacts. Keep the focus contact
                # closed until both the half press and full press are released.
                if k=='f15':
                    if 'f16' not in self.face.down:self.worker.send('key',code,down)
                else:
                    focus=qcode(self.phone,'f15') if 'f15' not in self.face.down else None
                    if down and focus:self.worker.send('key',focus,True)
                    self.worker.send('key',code,down)
                    if not down and focus:self.worker.send('key',focus,False)
            elif code:self.worker.send('key',code,down)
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
                if e.type()==QEvent.KeyPress and e.modifiers() & (Qt.ControlModifier|Qt.AltModifier|Qt.MetaModifier):return False
                k=self.workspace.keys.get(e.key())
                if k in FLIP_KEYS.values():
                    if e.type()==QEvent.KeyPress and not e.isAutoRepeat():
                        self.view.setCurrentText(next(view for view,code in FLIP_KEYS.items() if code==k))
                    return True
                if k:
                    if k in ARROWS:k=ARROWS[(ARROWS.index(k)-self.face.quarters())%4]
                    if k in ('media-open','media-close') and self.view.findText('Media')>=0:
                        if e.type()==QEvent.KeyPress and not e.isAutoRepeat():
                            self.view.setCurrentText('Media' if k=='media-open' else 'Keypad')
                        return True
                    if not e.isAutoRepeat():self.key(k,e.type()==QEvent.KeyPress)
                    return True
        return super().eventFilter(o,e)
    def memory_dialog(self):
        from studio.memory_dialog import ResourcesDialog
        self.release()
        if not self.resource_window:
            self.resource_window=ResourcesDialog(self,self.phone)
            self.resource_window.finished.connect(self.resources_closed)
        dialog=self.resource_window
        if dialog.isMinimized():dialog.showNormal()
        else:dialog.show()
        dialog.raise_()
        dialog.activateWindow()
    def resources_closed(self):
        dialog=self.resource_window
        self.resource_window=None
        dialog.deleteLater()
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
        if self.workspace.updater and self.workspace.updater.busy:
            self.workspace.updater.cancel()
            e.ignore()
            return
        if self.bt_window and self.bt_window.job:
            self.report('Wait for the Bluetooth operation to finish.')
            e.ignore()
            return
        if self.camera_window:self.camera_window.close()
        if self.worker:
            e.ignore()
            if self.worker.action=='run':
                self.closing=True;self.activate();self.report('Closing session...')
            else:self.report('Wait for the transfer to finish before closing the emulator.')
            return
        if self.bt_window and self.bt_window.pending:
            if QMessageBox.question(self,'Bluetooth files','Discard unsaved Bluetooth files and close?',
                                    QMessageBox.Yes|QMessageBox.Cancel,QMessageBox.Cancel)!=QMessageBox.Yes:
                e.ignore()
                self.closing=False
                self.bluetooth_dialog()
                return
        if self.companion:
            other=self.companion
            other.used=other.used or self.used
            other.companion=None
            self.companion=None
            other.state()
        elif self.used and not any(w is not self and w.worker for w in self.windows):poweroff()
        self.windows.discard(self)
        self.open_companions.discard(self)
        self.menu.dismiss()
        if self.recorder_window:self.recorder_window.close()
        self.workspace.shutdown()
        if self.resource_window:self.resource_window.close()
        self.activity.close()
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
    window.used=warm_engine(PHONES)
    if '--start' in sys.argv and window.start.isEnabled():
        QTimer.singleShot(100,window.start.click)
    sys.exit(app.exec())
if __name__=='__main__':main()
