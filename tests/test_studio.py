from unittest import TestCase
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt,QPointF
from PySide6.QtWidgets import QApplication
from studio.skins import load_skin,read_img,front,KEYS,rect
from studio.devices import PHONES
from app import Studio
import json

class TestStudio(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        folder=TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        mock=patch('studio.devices.DATA',self.root);mock.start();self.addCleanup(mock.stop)
        self.w=Studio();self.addCleanup(self.w.close)
        self.initial=self.w.phone
        self.choose('RM-320')
        self.w.setAttribute(Qt.WA_DontShowOnScreen);self.w.show();self.app.processEvents()
        self.f=self.w.face
        self.ed=self.w.editor
        self.keylog=[];self.f.key.connect(lambda k,d:self.keylog.append((k,d)))
    def mode(self):
        self.w.skin.trigger();self.app.processEvents()
    def click(self,x,y):
        QTest.mouseClick(self.f,Qt.LeftButton,pos=self.f.local([x,y]).toPoint())
    def drag(self,x,y,u,v):
        a,b=[self.f.local(p).toPoint() for p in ([x,y],[u,v])]
        QTest.mousePress(self.f,Qt.LeftButton,pos=a)
        QTest.mouseMove(self.f,b,10)
        QTest.mouseRelease(self.f,Qt.LeftButton,pos=b)
    def select(self,name,tool):
        self.ed.target.setCurrentIndex(self.ed.target.findData(name));self.ed.tool(tool)
    def choose(self,code):
        self.w.list.setCurrentRow(next(i for i,m in enumerate(PHONES) if m.code==code))
    def test_phone_order_default_and_search(self):
        phones=self.w.list
        self.assertIs(self.initial,PHONES[0])
        self.choose(self.initial.code)
        self.w.resize(877,582)
        self.app.processEvents()
        def visible():
            return [phones.item(i).text() for i in range(phones.count()) if not phones.isRowHidden(i)]
        titles=visible()
        self.assertEqual(titles,['808 PureView','3250','3650','5800 XpressMusic','6600','6630','7650',
                                 'E71','E72','N70','N73','N93','N95','N95 8GB','N-Gage','N-Gage QD'])
        self.assertEqual(phones.currentItem().text(),titles[0])
        self.assertEqual(self.w.phone.code,'RM-807')
        self.w.search.setText('n95')
        self.assertEqual(visible(),['N95','N95 8GB'])
        self.w.search.setText(' rm-530 ')
        self.assertEqual(visible(),['E72'])
        phones.setCurrentRow(titles.index('E72'))
        self.assertEqual(self.w.phone.code,'RM-530')
        self.assertIs(self.ed.model,self.w.phone)
        self.w.search.clear()
        self.app.processEvents()
        self.assertEqual(visible(),titles)
        self.assertEqual(phones.currentItem().text(),'E72')
        self.assertTrue(phones.viewport().rect().contains(phones.visualItemRect(phones.currentItem())))
    def test_map_roundtrip(self):
        self.mode()
        file=self.root/'front.jpg';self.f.image.save(str(file))
        self.ed.load(read_img(file),{})
        self.drag(.1,.12,.87,.43)
        self.assertIn('display',self.f.zones)
        self.select('1','rect');self.drag(.1,.72,.28,.8)
        self.select('f6','ellipse');self.drag(.39,.5,.61,.6)
        self.select('f7','poly')
        for p in [(.65,.52),(.93,.55),(.78,.64),(.65,.52)]:self.click(*p)
        self.assertEqual(len(self.f.zones['f7']),3)
        skin=self.w.phone.skin;data=load_skin(skin)
        self.assertEqual(data[1],self.f.zones)
        self.ed.load(*data)
        self.mode();self.w.resize(910,631);self.app.processEvents()
        self.click(.2,.76);self.click(.5,.55);self.click(.77,.57)
        self.assertEqual(self.keylog,[(k,d) for k in ('1','f6','f7') for d in (True,False)])
        self.f.zoom=1.6;self.f.pan=QPointF(8,-30);self.click(.5,.55)
        self.assertEqual(self.keylog[-2:],[('f6',True),('f6',False)])
        self.choose('NHL-10');self.choose('RM-320')
        self.assertEqual(self.f.zones,data[1])
    def test_adjustment_undo(self):
        self.mode();self.select('f6','move')
        z=self.f.zones['f6'];p=self.f.points(z).boundingRect().center()
        x,y=self.f.normal(p);self.drag(x,y,x+.03,y+.02)
        self.assertNotEqual(z,self.f.zones['f6'])
        self.f.undo();self.assertEqual(z,self.f.zones['f6'])
        self.f.remove_zone();self.assertNotIn('f6',self.f.zones)
        self.f.undo();self.assertIn('f6',self.f.zones)
    def test_touch(self):
        self.choose('RM-356');self.app.processEvents();a=[]
        self.f.touch.connect(lambda *args:a.append(args))
        p=self.f.points(self.f.zones['display']).boundingRect().center()
        self.click(*self.f.normal(p))
        self.assertEqual([x[-1] for x in a],[True,False])
        for v in a[0][:2]:self.assertLess(abs(16384-v),150)
    def test_all_default_zones(self):
        for i,m in enumerate(PHONES):
            self.w.list.setCurrentRow(i)
            self.assertIs(self.w.phone,m)
            self.assertEqual(self.w.list.currentItem().text(),m.title)
            for k,zone in self.f.zones.items():
                self.assertIn(k,KEYS)
                poly=self.f.points(zone);r=poly.boundingRect()
                # A concave softkey may wrap around another key's center.
                point=r.center()
                if not poly.containsPoint(point,Qt.OddEvenFill):
                    point=next(p for i in range(1,10) for j in range(1,10)
                               if poly.containsPoint(p:=QPointF(r.left()+i*r.width()/10,r.top()+j*r.height()/10),Qt.OddEvenFill))
                self.assertEqual(k,self.f.hit(point),(m.code,k))
            if m.engine:self.assertTrue(m.files)
    def test_invalid_profiles(self):
        p=self.root/'bad.json'
        p.write_text(json.dumps({'schema':1,'zones':{'f6':rect(-1,.2,.3,.3)}}))
        with self.assertRaises(ValueError):load_skin(p)
        for code in ('RM-320','RM-530'):
            phone=next(m for m in PHONES if m.code==code)
            with self.assertRaises(ValueError):phone.match([p])
    def test_device_specific_front(self):
        self.assertIn('multimedia',self.f.zones)
        self.choose('RM-346')
        self.assertTrue(set('qwertyuiopasdfghjklzxcvbnm') <= self.f.zones.keys())
        self.choose('NEM-4')
        self.assertGreater(self.f.image.width(),self.f.image.height())
        self.assertLess(self.f.zones['f6'][0][0],self.f.zones['display'][0][0])
        self.assertGreater(self.f.zones['1'][0][0],self.f.zones['display'][1][0])
    def test_long_press_and_release(self):
        p=self.f.points(self.f.zones['f8']).boundingRect().center().toPoint()
        QTest.mousePress(self.f,Qt.LeftButton,pos=p)
        self.assertEqual(self.f.down,{'f8'})
        QTest.mouseRelease(self.f,Qt.LeftButton,pos=p)
        self.assertEqual(self.f.down,set())
        self.assertEqual(self.keylog,[('f8',True),('f8',False)])
        QTest.keyPress(self.f,Qt.Key_0)
        self.assertEqual(self.f.down,{'0'})
        self.w.release()
        self.assertEqual(self.f.down,set())


    def test_move_each_corner_add_and_remove(self):
        self.mode()
        box=rect(.17,.18,.45,.42)
        self.ed.load(self.f.image,{'f6':box})
        self.select('f6','move')
        self.drag(.17,.18,.24,.13)
        after=self.f.zones['f6']
        self.assertNotEqual(box[0],after[0])
        self.assertEqual(box[1:],after[1:])
        self.assertEqual(load_skin(self.ed.skinfile)[1],self.f.zones)
        self.assertFalse(self.f.hit(self.f.local([.18,.19])))
        self.assertEqual(self.f.hit(self.f.local([.27,.23])),'f6')
        p=self.f.local([.62,.39]).toPoint()
        QTest.mouseDClick(self.f,Qt.LeftButton,pos=p)
        self.assertEqual(len(self.f.zones['f6']),5)
        QTest.mouseClick(self.f,Qt.LeftButton,Qt.AltModifier,pos=p)
        self.assertEqual(len(self.f.zones['f6']),4)
        self.f.undo()
        self.assertEqual(len(self.f.zones['f6']),5)
        self.f.undo()
        self.f.undo()
        self.assertEqual(self.f.zones['f6'],box)

    def test_ellipse_single_point(self):
        self.mode()
        ring=rect(.2,.2,.5,.5,True)
        self.ed.load(self.f.image,{'play':ring})
        self.select('play','move')
        self.drag(.70,.45,.80,.49)
        self.assertNotEqual(self.f.zones['play'][0],ring[0])
        self.assertEqual(self.f.zones['play'][1:],ring[1:])

    def test_no_button_pixels_during_press(self):
        self.app.processEvents()
        p=self.f.points(self.f.zones['f6']).boundingRect().center().toPoint()
        idle=self.f.grab().toImage()
        QTest.mousePress(self.f,Qt.LeftButton,pos=p)
        self.assertIn('f6',self.f.down)
        self.assertEqual(idle,self.f.grab().toImage())
        QTest.mouseRelease(self.f,Qt.LeftButton,pos=p)
        self.mode()
        self.assertNotEqual(idle,self.f.grab().toImage())

    def test_choose_groups_and_independent_slides(self):
        self.mode()
        self.ed.group.setCurrentText('Media')
        self.assertGreaterEqual(self.ed.target.findData('play'),0)
        self.assertEqual(self.ed.target.findData('f15'),-1)
        self.ed.pick('f15')
        self.assertEqual(self.ed.group.currentText(),'Camera')
        self.assertEqual(self.f.target,'f15')
        self.ed.save()
        stored=self.ed.skinfile.read_bytes()
        self.w.view.setCurrentText('Media')
        self.assertNotEqual(self.ed.skinfile,self.w.phone.skin)
        self.ed.load(self.f.image,{'display':rect(.25,.3,.5,.5),'play':rect(.2,.1,.1,.1)})
        self.ed.save()
        self.assertEqual(stored,self.w.phone.skin.read_bytes())
        self.mode()
        self.assertTrue(self.f.turned())
        self.assertGreater(self.f.geom().width(),self.f.geom().height())
        self.click(.25,.15)
        self.assertEqual(self.keylog[-2:],[('play',True),('play',False)])
        QTest.keyClick(self.f,Qt.Key_F14)
        self.assertEqual(self.ed.view,'Keypad')
        self.assertFalse(self.f.turned())
        QTest.keyClick(self.f,Qt.Key_F13)
        self.assertEqual(self.ed.view,'Media')
        self.assertEqual(self.f.zones['play'],rect(.2,.1,.1,.1))
        self.w.view.setCurrentText('Closed')
        self.assertFalse(self.f.turned())
        self.assertNotIn('play',self.f.zones)

    def test_n93_flip_positions_control_the_running_board(self):
        from unittest.mock import Mock
        from PySide6.QtGui import QImage,QColor
        self.choose('RM-55')
        self.assertEqual(self.w.view.currentText(), 'Open')
        self.assertEqual(self.f.native, (240,320))
        QTest.keyClick(self.f, Qt.Key_F13)
        self.assertEqual(self.w.view.currentText(), 'Landscape')
        worker=Mock(action='run',stopping=False)
        self.w.worker=worker
        try:
            frame=QImage(240,320,QImage.Format_RGB32)
            frame.fill(Qt.black)
            frame.setPixelColor(0,0,QColor('red'))
            self.w.show_frame(frame)
            self.assertEqual(self.f.frame.size(),frame.size().transposed())
            self.assertEqual(self.f.frame.pixelColor(319,0),QColor('red'))
            self.w.install_ready(True)
            self.w.install_ready(False)
            self.w.install_ready(True)
            QTest.keyClick(self.f,Qt.Key_F17)
            self.assertEqual(self.ed.view,'Camera 90')
            self.assertEqual(self.f.frame.pixelColor(0,239),QColor('red'))
            self.w.view.setCurrentText('Open')
            self.assertEqual(self.f.frame,frame)
            self.w.key('display-left',True);self.w.key('display-left',False)
            self.assertEqual([x.args for x in worker.send.call_args_list],
                [('key',k,d) for k in ('f13','f17','f14','f5') for d in (True,False)])
        finally:self.w.worker=None

    def test_n93_flip_softkeys(self):
        from unittest.mock import Mock
        from PySide6.QtGui import QImage
        self.choose('RM-55')
        worker=Mock(action='run',stopping=False)
        self.w.worker=worker
        try:
            frame=QImage(240,320,QImage.Format_RGB32)
            frame.fill(Qt.black)
            for view,lcd,pad in (
                ('Open', ((175,129),(549,129)), ((506,1342),(216,1342))),
                ('Landscape', ((1240,127),(1240,444)), ((550,575),(550,806))),
                ('Camera 90', ((154,117),(154,430)), ()),
            ):
                with self.subTest(view=view):
                    self.w.view.setCurrentText(view)
                    self.app.processEvents()
                    self.w.show_frame(frame)
                    worker.reset_mock()
                    for x,y in lcd+pad:
                        self.click(x/self.f.image.width(),y/self.f.image.height())
                    QTest.keyClick(self.f,Qt.Key_F5)
                    QTest.keyClick(self.f,Qt.Key_F7)
                    expected=('f7','f5')*(2 if pad else 1)+('f5','f7')
                    self.assertEqual([x.args for x in worker.send.call_args_list],
                        [('key',k,d) for k in expected for d in (True,False)])
        finally:self.w.worker=None

    def test_n93_saved_flip_key_upgrade_preserves_edits(self):
        self.choose('RM-55')
        for view in ('Open','Landscape','Camera 90'):
            with self.subTest(view=view):
                self.w.view.setCurrentText(view)
                zones=self.f.zones
                left,right='display-left','display-right'
                old={**zones,left:zones[right],right:zones[left],'f8':rect(.18,.18,.04,.04)}
                self.ed.load(self.f.image,old,(110,120))
                self.assertEqual(self.f.zones,{**zones,'f8':old['f8']})
                self.assertEqual(self.f.skin_size,(110,120))
                custom={**old,left:rect(.1,.2,.04,.04)}
                self.ed.load(self.f.image,custom)
                self.assertEqual(self.f.zones,custom)

    def test_n93_pad_and_keyboard_dispatch_the_same_directions(self):
        from unittest.mock import Mock
        from PySide6.QtGui import QImage
        self.choose('RM-55')
        worker=Mock(action='run',stopping=False)
        self.w.worker=worker
        try:
            frame=QImage(240,320,QImage.Format_RGB32)
            frame.fill(Qt.black)
            self.w.show_frame(frame)
            for view in ('Open','Landscape','Camera 90','Open'):
                self.w.view.setCurrentText(view)
                self.app.processEvents()
                worker.reset_mock()
                for k,button in zip(('up','right','down','left'),
                                    (Qt.Key_Up,Qt.Key_Right,Qt.Key_Down,Qt.Key_Left)):
                    points=self.f.zones[k]
                    self.click(*(sum(coords)/len(coords) for coords in zip(*points)))
                    QTest.keyClick(self.f,button)
                self.assertEqual([x.args for x in worker.send.call_args_list],
                    [('key',k,d) for k in ('up','right','down','left') for _ in range(2)
                     for d in (True,False)],view)
        finally:self.w.worker=None

    def test_switch_dispatch_and_shutter(self):
        from unittest.mock import Mock
        from PySide6.QtGui import QImage
        self.f.frame=QImage(240,320,QImage.Format_RGB32)
        worker=Mock(action='run',stopping=False)
        self.w.worker=worker
        try:
            self.w.view.setCurrentText('Media')
            self.w.key('f15',True);self.w.key('f15',False)
            self.w.key('f16',True);self.w.key('f16',False)
            self.w.view.setCurrentText('Keypad')
            self.assertEqual([x.args for x in worker.send.call_args_list],
                [('key',k,d) for k in ('f13','f15') for d in (True,False)] +
                [('key','f15',True), ('key','f16',True), ('key','f16',False), ('key','f15',False),
                 ('key','f14',True), ('key','f14',False)])
        finally:self.w.worker=None

    def test_light_file_dialog(self):
        from PySide6.QtWidgets import QFileDialog,QTreeView,QListView
        from PySide6.QtGui import QPalette,QColor
        from studio.design import apply_style
        old=self.app.palette()
        dark=self.app.palette()
        dark.setColor(QPalette.Base,QColor('#222222'))
        self.app.setPalette(dark)
        apply_style(self.app)
        dlg=QFileDialog(self.w,'Choose a front photo',str(self.root))
        dlg.setOption(QFileDialog.DontUseNativeDialog,True)
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
        dlg.show();self.app.processEvents()
        views=dlg.findChildren(QTreeView)+dlg.findChildren(QListView)
        self.assertGreaterEqual(len(views),3)
        for view in views:
            self.assertGreater(view.palette().color(QPalette.Base).lightness(),220)
            self.assertLess(view.palette().color(QPalette.Text).lightness(),80)
        dlg.close()
        self.app.setPalette(old)

    def test_import_never_browses_automatically(self):
        from app import QDialog,QDesktopServices,QFileDialog
        from PySide6.QtWidgets import QPushButton
        def dismiss(dialog):
            buttons={b.text():b for b in dialog.findChildren(QPushButton)}
            browse.assert_not_called()
            buttons['Open archive'].click()
            self.assertEqual(browse.call_args.args[0].host(),'vintagephonesarchive.go.ro')
            return QDialog.Rejected
        with patch.object(QDesktopServices,'openUrl',return_value=True) as browse, \
             patch.object(QDialog,'exec',dismiss),patch.object(QFileDialog,'getOpenFileNames') as choose:
            self.w.import_rom()
            choose.assert_not_called()
            self.assertIsNone(self.w.worker)
