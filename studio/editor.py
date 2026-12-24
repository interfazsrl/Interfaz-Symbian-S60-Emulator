from PySide6.QtWidgets import QVBoxLayout,QHBoxLayout,QComboBox,QMessageBox,QFileDialog,QScrollArea,QGridLayout,QSpinBox,QFrame
from PySide6.QtGui import QShortcut,QKeySequence
from PySide6.QtCore import Signal,QSignalBlocker
from .design import label,button,panel
from .skins import *
from .keymap import GROUPS, supported
from .library import PHOTOS, VIEWS, Library, default_photo, regions, read_photo, main_view

class SkinField(QSpinBox):
    def __init__(self,name,minimum=MIN_SIZE,maximum=MAX_SIZE,suffix='%'):
        super().__init__()
        self.setAccessibleName('Skin '+name.lower())
        self.setRange(minimum,maximum);self.setSuffix(suffix)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QSpinBox.NoButtons);self.setAlignment(Qt.AlignCenter)
        self.setFocusPolicy(Qt.StrongFocus)
    def wheelEvent(self,event):
        if self.hasFocus():super().wheelEvent(event)
        else:event.ignore()

def stepper(field):
    box=panel('dimension')
    adjust=QHBoxLayout(box);adjust.setContentsMargins(2,2,2,2);adjust.setSpacing(0)
    less=button('−',field.stepDown);more=button('+',field.stepUp)
    less.setAccessibleName('Decrease '+field.accessibleName().lower())
    more.setAccessibleName('Increase '+field.accessibleName().lower())
    adjust.addWidget(less);adjust.addWidget(field,1);adjust.addWidget(more)
    return box

class Editor(QFrame):
    viewRequested=Signal(str)
    previewChanged=Signal()
    doneRequested=Signal()
    def __init__(self,face,report):
        super().__init__();self.face=face;self.report=report
        self.setObjectName('inspector');self.setFixedWidth(274)
        outer=QVBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)
        header=QHBoxLayout();header.setContentsMargins(17,9,13,6)
        header.addWidget(label('Skin','title'));header.addStretch()
        self.done_button=button('Done',self.doneRequested.emit,'subtle')
        header.addWidget(self.done_button);outer.addLayout(header)
        self.scroll=QScrollArea();self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(self.scroll,1)
        wrap=panel('controls');self.scroll.setWidget(wrap)
        v=QVBoxLayout(wrap);v.setContentsMargins(17,5,17,10);v.setSpacing(9)
        v.addWidget(button('Photo library',self.library))
        v.addWidget(button('Choose front photo',self.photo))
        sizes=QGridLayout();sizes.setVerticalSpacing(4);sizes.setHorizontalSpacing(10)
        sizes.addWidget(label('SKIN SIZE','kicker'),0,0)
        self.reset_size=button('Reset size',self.reset_dimensions,'sizeReset')
        sizes.addWidget(self.reset_size,0,1,Qt.AlignRight)
        self.width_field=SkinField('Width');self.height_field=SkinField('Height')
        for col,(text,field) in enumerate((('Width',self.width_field),('Height',self.height_field))):
            title=label(text);title.setBuddy(field)
            field.setValue(100)
            field.setToolTip(text+' of the upright skin. Large skins scale down to fit the preview.')
            sizes.addWidget(title,1,col);sizes.addWidget(stepper(field),2,col)
            sizes.setColumnStretch(col,1)
            field.valueChanged.connect(self.resize_skin)
        v.addLayout(sizes)
        v.addSpacing(6);v.addWidget(label('ACTIVE REGION','kicker'))
        self.group=QComboBox()
        self.group.addItems(['All controls',*GROUPS])
        self.group.currentIndexChanged.connect(self.rebuild)
        v.addWidget(self.group)
        self.target=QComboBox()
        self.target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setToolTip('An asterisk after a name means the region is already mapped.');self.target.setMaxVisibleItems(20);self.target.currentIndexChanged.connect(self.select)
        v.addWidget(self.target)
        self.route=label('')
        self.route.setWordWrap(True)
        v.addWidget(self.route)
        self.angle_field=SkinField('Region rotation',-359,359,'°')
        self.angle_field.valueChanged.connect(face.set_angle)
        row=QHBoxLayout();v.addLayout(row)
        title=label('Rotation');title.setBuddy(self.angle_field)
        self.reset_angle=button('Reset rotation',lambda:self.angle_field.setValue(0),'sizeReset')
        row.addWidget(title);row.addStretch();row.addWidget(self.reset_angle)
        self.angle_controls=panel('regionRotation')
        row=QHBoxLayout(self.angle_controls);row.setContentsMargins(0,0,0,0);row.setSpacing(6)
        self.turn_left=button('−90°',lambda:self.turn_region(-90))
        self.turn_right=button('+90°',lambda:self.turn_region(90))
        row.addWidget(self.turn_left);row.addWidget(stepper(self.angle_field),1);row.addWidget(self.turn_right)
        v.addWidget(self.angle_controls)
        row=QHBoxLayout();v.addLayout(row)
        row.addWidget(button('Next unmapped',self.next_zone,'subtle'));row.addStretch()
        self.total=label('');row.addWidget(self.total)
        v.addWidget(label('TOOL','kicker'))
        self.shapes={};grid=QGridLayout();v.addLayout(grid);grid.setSpacing(6)
        tools=[('rect','Rectangle','Drag between opposite corners.'),
               ('ellipse','Ellipse','Drag a box around the key.'),
               ('poly','Polygon','Click each corner. Double-click to finish. Esc cancels.'),
               ('move','Adjust','Drag a region or one of its points.')]
        for i,(name,text,hint) in enumerate(tools):
            b=button(text,lambda _,k=name:self.tool(k));b.setCheckable(True)
            b.setToolTip(hint)
            grid.addWidget(b,i//2,i%2);self.shapes[name]=b
        row=QHBoxLayout();v.addLayout(row)
        row.addWidget(button('Undo',face.undo));row.addWidget(button('Delete region',face.remove_zone))
        v.addStretch(1)
        outer.addWidget(panel('rule'))
        footer=QGridLayout();footer.setContentsMargins(17,8,17,12);footer.setSpacing(7)
        self.saved=label('','saved');footer.addWidget(self.saved,0,0,1,2)
        self.load_button=button('Load',self.open_file)
        self.export_button=button('Export',self.export)
        self.reset_button=button('Reset',self.reset)
        self.reset_button.setToolTip('Restore the original photo, size and regions for this view')
        self.save_button=button('Save',self.save_now,'primary')
        self.save_button.setToolTip('Save the current skin on this PC (Ctrl+S)')
        for i,b in enumerate((self.load_button,self.export_button,self.reset_button,self.save_button)):
            b.setFocusPolicy(Qt.StrongFocus)
            footer.addWidget(b,1+i//2,i%2)
        outer.addLayout(footer)
        self.shortcut=QShortcut(QKeySequence.Save,self)
        self.shortcut.activated.connect(self.save_now)
        face.selected.connect(self.pick)
        face.changed.connect(self.save)
        face.changed.connect(self.previewChanged.emit)
        for seq,fn in [('Ctrl+Z',face.undo),('Esc',face.cancel),('Return',face.finish_polygon),('Delete',face.remove_zone)]:
            shortcut=QShortcut(QKeySequence(seq),face)
            shortcut.setContext(Qt.WidgetShortcut);shortcut.activated.connect(lambda f=fn:f() if self.isVisible() else None)
            shortcut.setEnabled(False)
    def verticalScrollBar(self):
        return self.scroll.verticalScrollBar()
    def set_edit(self,on):
        for sc in self.face.findChildren(QShortcut):sc.setEnabled(on)
        self.face.cancel();self.face.mode='edit' if on else 'play'
        self.setVisible(on);self.face.fit();self.face.setFocus()
        self.previewChanged.emit()
    def tool(self,kind):
        if self.face.target=='display' and kind not in ('move','rect'):kind='rect'
        self.face.cancel();self.face.shape=kind
        for k,b in self.shapes.items():
            b.setChecked(k==kind)
            b.setEnabled(self.face.target!='display' or k in ('move','rect'))
        self.face.setFocus()
    def rebuild(self):
        group=self.group.currentText()
        keys=GROUPS.get(group,KEYS)
        self.target.blockSignals(True)
        self.target.clear()
        for key in keys:self.target.addItem(KEYS[key],key)
        self.target.setCurrentIndex(max(0,self.target.findData(self.face.target)))
        self.target.blockSignals(False)
        self.refresh();self.select()
    def pick(self,key):
        if self.target.findData(key)<0:
            self.group.setCurrentText(next(name for name,ids in GROUPS.items() if key in ids))
        self.target.setCurrentIndex(self.target.findData(key))
    def select(self):
        key=self.target.currentData()
        if not key:return
        self.face.set_target(key)
        self.refresh_angle()
        self.tool(self.face.shape)
        routed=supported(self.model,key)
        self.route.setText('' if routed else 'Skin mapping only. This key has no input route.')
        self.route.setVisible(not routed)
    def turn_region(self,step):
        self.angle_field.interpretText()
        angle=self.angle_field.value()+step
        if abs(angle)>=360:angle-=360 if angle>0 else -360
        self.angle_field.setValue(angle)
    def refresh_angle(self):
        key=self.face.target
        angle=self.face.angles.get(key,0)
        with QSignalBlocker(self.angle_field):self.angle_field.setValue(angle)
        self.angle_controls.setEnabled(key in self.face.zones)
        self.reset_angle.setEnabled(bool(angle))
    def refresh(self):
        self.refresh_angle()
        with QSignalBlocker(self.width_field),QSignalBlocker(self.height_field):
            self.width_field.setValue(self.face.skin_size[0])
            self.height_field.setValue(self.face.skin_size[1])
        self.reset_size.setEnabled(self.face.skin_size!=DEFAULT_SIZE)
        self.target.blockSignals(True)
        for i in range(self.target.count()):
            k=self.target.itemData(i)
            mapped=k in self.face.zones
            self.target.setItemText(i,KEYS[k]+('   *' if mapped else ''))
            self.target.setItemData(i,KEYS[k]+(' - mapped' if mapped else ' - not mapped'),Qt.ToolTipRole)
        self.target.blockSignals(False)
        self.total.setText(str(len(self.face.zones))+' regions')
        # Accommodate large system fonts without hiding the rightmost controls.
        needed=self.scroll.widget().minimumSizeHint().width()+self.verticalScrollBar().sizeHint().width()+2*self.frameWidth()
        if self.width()<needed:self.setFixedWidth(needed)
    def next_zone(self):
        count=self.target.count()
        for delta in range(1,count+1):
            idx=(self.target.currentIndex()+delta)%count
            if self.target.itemData(idx) not in self.face.zones:
                self.target.setCurrentIndex(idx)
                if self.face.shape=='move':self.tool('rect')
                return
        self.report('All controls in this group are mapped.')
    def resize_skin(self):
        self.face.set_skin_size(self.width_field.value(),self.height_field.value())
    def reset_dimensions(self):
        self.face.set_skin_size(*DEFAULT_SIZE);self.face.fit();self.face.setFocus()
    def load(self,img,zones,size=DEFAULT_SIZE,angles=None,*,photo=True):
        self.has_photo=photo
        if self.model.board_code=='RM-55':
            from .fold import restore_flip_keys
            zones=restore_flip_keys(self.view,img,zones)
        self.face.load(img,zones,size,angles);self.encoded=None
        self.face.set_target('display')
        self.group.blockSignals(True);self.group.setCurrentIndex(0);self.group.blockSignals(False)
        self.rebuild();self.tool('move' if zones else 'rect')
        self.previewChanged.emit()
    def default(self):
        pair=default_photo(self.model, self.view)
        if pair:
            self.load(*read_photo(*pair))
        else:
            self.load(*front(self.model.title,*self.model.size,self.model.touch),photo=False)
    def model_changed(self,phone,view=None):
        view=view or main_view(phone)
        self.model=phone;self.view=view
        self.face.turn=view=='Media' and phone.board_code in ('RM-159','RM-320')
        self.skinfile=phone.skin if view==main_view(phone) else phone.skin.with_name(phone.id+'-'+view.lower().replace(' ','-')+'.json')
        if self.skinfile.exists():
            try:
                saved=saved_skin(phone,self.skinfile)
                if saved:
                    self.load(*saved);self.saved.setText('Saved on this PC')
                    return
            except Exception as e:self.warn(e)
        try:self.default()
        except (ValueError,OSError) as exc:
            self.load(*front(phone.title,*phone.size,phone.touch),photo=False);self.report(str(exc))
        self.saved.setText('Default skin')
    def warn(self,e):QMessageBox.warning(self,'Skin',str(e))
    def write(self,path):
        if not self.encoded:self.encoded=encode(self.face.image)
        data=dict(schema=1,model=self.model.code,image=self.encoded,zones=self.face.zones,size=self.face.skin_size)
        if self.face.angles:data['angles']=self.face.angles
        save_json(path,data)
    def save(self):
        self.refresh()
        try:
            self.write(self.skinfile);self.saved.setText('Saved for '+self.model.code)
            return True
        except Exception as e:
            self.saved.setText('Could not save');self.warn(e)
            return False
    def save_now(self):
        if self.face.shape=='poly' and self.face.drawing:
            if len(self.face.drawing)<3:
                self.report('Add at least three points or press Esc to cancel the polygon.')
                return
            self.face.finish_polygon()
        for field in (self.width_field,self.height_field,self.angle_field):field.interpretText()
        if self.save():
            self.report('Skin saved for '+self.model.display_name+' ('+self.view+').')
            self.face.setFocus()
    def confirm(self):
        if self.encoded is None and not self.skinfile.exists():return True
        return QMessageBox.question(self,'Replace skin','Replace the '+self.view.lower()+' skin for '+self.model.display_name+'? Export it first to keep a separate copy.',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
    def library(self):
        dialog=Library(self,self.model,self.view)
        if dialog.exec():self.install_photo(dialog.path)
        dialog.deleteLater()
    def photo(self):
        folder=str(PHOTOS) if PHOTOS.is_dir() else ''
        path,_=QFileDialog.getOpenFileName(self,'Choose a front photo',folder,'Images (*.png *.jpg *.jpeg *.webp *.bmp)')
        if path:self.install_photo(path)
    def install_photo(self,path):
        try:
            img,zones=read_photo(path,regions(path,self.model) or {})
            if zones and self.model.board_code in VIEWS:
                if self.model.board_code=='RM-55':
                    from .fold import fold_view
                    position=fold_view(path)
                else:
                    position='Media' if 'play' in zones else 'Keypad' if '1' in zones else 'Closed'
                if position!=self.view:
                    self.viewRequested.emit(position)
            if not self.confirm():return
            self.load(img,zones);self.save()
            self.report('Drag a point to refine a key.' if zones else 'Draw the screen area, then select a key.')
        except Exception as e:self.warn(e)
    def export(self):
        path,_=QFileDialog.getSaveFileName(self,'Export photo and key map',self.model.code+'-'+self.view.lower()+'.skin.json','Phone skin (*.json)')
        if path:
            try:self.write(path);self.report('Skin exported.')
            except Exception as e:self.warn(e)
    def open_file(self):
        path,_=QFileDialog.getOpenFileName(self,'Skin','','Phone skin (*.json)')
        if path:
            try:
                skin=load_skin(path,with_size=True,with_angles=True)
                if self.confirm():self.load(*skin);self.save()
            except Exception as e:self.warn(e)
    def reset(self):
        if not self.confirm():return
        try:self.default()
        except (ValueError,OSError) as exc:self.warn(exc);return
        if self.save():
            self.face.fit()
            self.saved.setText('Default skin')
            self.report('Default skin restored for '+self.model.display_name+' ('+self.view+').')
