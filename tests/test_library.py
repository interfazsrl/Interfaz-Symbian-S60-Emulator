"""Gallery and editing checks. The host camera and firmware are not used."""
from dataclasses import replace
from itertools import combinations
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from PySide6.QtCore import Qt, QPointF
from PySide6.QtWidgets import QApplication
from studio.skins import KEYS, poly, load_skin
from studio.devices import PHONES, DEFAULT_PHONE
from studio.library import (PHOTOS, ORIGINALS, VIEWS, BUNDLED_SKINS, DEFAULTS,
                            Library, catalog, default_photo, main_view, preferred, read_photo, regions)
from app import Studio

class LibraryTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])

    def test_all_bundled_skins_work_without_external_photos(self):
        phones = {phone.code: phone for phone in PHONES if phone.code in DEFAULTS}
        self.assertEqual(phones.keys(), DEFAULTS.keys())
        with TemporaryDirectory() as root, patch('studio.library.PHOTOS', Path(root)):
            expected = {'3650-yellow', '5800-silver'}
            for phone in phones.values():
                for view in VIEWS.get(phone.code, ('Keypad',)):
                    with self.subTest(model=phone.code, view=view):
                        name = preferred(phone, view)
                        expected.add(name)
                        path, zones = default_photo(phone, view)
                        self.assertEqual(path, BUNDLED_SKINS / (name + '.png'))
                        image, mapped = read_photo(path, zones)
                        self.assertFalse(image.isNull())
                        self.assertIn('display', mapped)
                        self.assertTrue(all(0 <= v <= 1 for pts in mapped.values()
                                            for point in pts for v in point))
                        if phone.code == 'RM-38':
                            lcd = poly(mapped['display']).boundingRect()
                            ratio = lcd.width() * image.width() / (lcd.height() * image.height())
                            self.assertAlmostEqual(ratio, 176/208, delta=.002)
            items = catalog(DEFAULT_PHONE, 'Keypad')
            self.assertCountEqual([name for _, _, name, _ in items], expected)
            self.assertEqual(items[0][2], 'N95-8GB-keypad')
            for name, code in [('3650-yellow', 'NHL-8'), ('5800-silver', 'RM-356')]:
                self.assertIn('display', regions(BUNDLED_SKINS / (name + '.png'), phones[code]))

    def test_custom_profiles_reuse_artwork_and_keep_private_skin_paths(self):
        with TemporaryDirectory() as root, patch('studio.library.PHOTOS', Path(root)):
            for base in PHONES:
                if base.template:
                    continue
                clone = replace(base, title='New phone', code='RM-9999', template=base)
                self.assertNotEqual(base.skin, clone.skin)
                self.assertEqual(main_view(base), main_view(clone))
                for view in VIEWS.get(base.code, ('Keypad',)):
                    with self.subTest(model=base.code, view=view):
                        path, zones = default_photo(base, view)
                        self.assertEqual(default_photo(clone, view), (path, zones))
                        self.assertEqual(catalog(clone, view)[0][-1], path)

    def test_saved_skin_takes_priority_over_bundled_artwork(self):
        with TemporaryDirectory() as root, patch('studio.devices.DATA', Path(root)), \
                patch('studio.library.PHOTOS', Path(root) / 'no-photos'):
            w = Studio()
            w.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
            self.addCleanup(w.close)
            w.skin.trigger()
            self.assertTrue(w.editor.has_photo)
            w.editor.pick('5')
            w.face.remove_zone()
            self.assertNotIn('5', load_skin(w.editor.skinfile)[1])
            w.view.setCurrentText('Media')
            self.assertIn('play', w.face.zones)
            w.view.setCurrentText('Keypad')
            self.assertNotIn('5', w.face.zones)
            self.assertIn('5', default_photo(DEFAULT_PHONE, 'Keypad')[1])

    def test_catalog_named_artwork(self):
        names={preferred(m,v):m for m in PHONES for v in VIEWS.get(m.code,('Keypad',))}
        names['3650-yellow']=names['3650-blue']
        names['5800-silver']=names['5800-burgundy']
        self.assertEqual(set(names)-{None}, {*ORIGINALS,'N95-8GB-media'})
        for _,kind,name,path in catalog(DEFAULT_PHONE,'Keypad'):
            if name not in names:continue
            with self.subTest(name=name,kind=kind):
                zones=regions(path,names[name])
                self.assertIsNotNone(zones)
                self.assertIn('display',zones)
                self.assertLessEqual(zones.keys(),KEYS.keys())
                for key,points in zones.items():
                    self.assertTrue(3<=len(points)<=128)
                    self.assertTrue(all(0<=x<=1 for pt in points for x in pt),key)
                for a,b in combinations(zones,2):
                    self.assertTrue(poly(zones[a]).intersected(poly(zones[b])).isEmpty(),(a,b))

    def test_n95_8gb_landscape_media_buttons(self):
        with TemporaryDirectory() as root, patch('studio.devices.DATA', Path(root)), \
                patch('studio.library.PHOTOS', Path(root)):
            w = Studio()
            w.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
            self.addCleanup(w.close)
            w.view.setCurrentText('Media')
            face = w.face
            self.assertEqual(face.quarters(), 3)
            face.resize(960, 720)
            frame = face.geom()
            # Centers measured on the 1536 by 1024 landscape artwork.
            for x, y, key in [(128,335,'next'), (124,455,'play'), (123,574,'stop'),
                              (128,694,'prev'), (700,500,'display'), (1270,512,'f6'),
                              (50,455,'')]:
                point = QPointF(frame.x()+x*frame.width()/1536, frame.y()+y*frame.height()/1024)
                self.assertEqual(face.hit(point), key)

    def test_media_saved_separately_and_reopened(self):
        path=BUNDLED_SKINS/'N95-8GB-media.png'
        with TemporaryDirectory() as root,patch('studio.devices.DATA',Path(root)):
            w=Studio()
            w.list.setCurrentRow(PHONES.index(DEFAULT_PHONE))
            self.addCleanup(w.close)
            w.skin.trigger()
            w.editor.install_photo(path)
            self.assertEqual(w.view.currentText(),'Media')
            self.assertFalse(w.phone.skin.exists())
            self.assertTrue(w.editor.skinfile.exists())
            w.editor.pick('stop')
            w.face.remove_zone()
            self.assertNotIn('stop',load_skin(w.editor.skinfile)[1])
            w.close()
            reopened=Studio()
            self.addCleanup(reopened.close)
            reopened.view.setCurrentText('Media')
            self.assertNotIn('stop',reopened.face.zones)
            self.assertIn('next',reopened.face.zones)
            reopened.view.setCurrentText('Keypad')
            self.assertIn('1',reopened.face.zones)

    def test_library_selection(self):
        dlg=Library(None,DEFAULT_PHONE,'Keypad')
        self.addCleanup(dlg.close)
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
        dlg.show();self.app.processEvents()
        self.assertEqual(dlg.path.name,'N95-8GB-keypad.png')
        self.assertIn('editable',dlg.status.text())
        if (PHOTOS/ORIGINALS['N95-8GB-keypad']).exists():
            dlg.source.setCurrentText('Original')
            self.assertEqual(dlg.path.name,ORIGINALS['N95-8GB-keypad'])
            self.assertIn('editable',dlg.status.text())
        dlg.source.setCurrentText('Interfaz')
        self.assertEqual(dlg.path.name,'N95-8GB-keypad.png')
