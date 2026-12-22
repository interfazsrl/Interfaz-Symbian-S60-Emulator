"""Memory dialog and per-model storage settings without starting a virtual phone."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from studio import devices, memory
from studio.memory_dialog import MemoryDialog


MODELS = {m.code: m for m in devices.PHONES}
N95, N70, N5800, N808 = (MODELS[code] for code in ('RM-320', 'RM-84', 'RM-356', 'RM-807'))


class TestStorageUI(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(devices, 'DATA', self.root))
        self.enterContext(patch.object(memory, 'engine_limit', return_value=16384))

    def dialog(self, phone):
        d = MemoryDialog(None, phone)
        d.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(d.close)
        d.show()
        d.storage_tab.click()
        self.app.processEvents()
        return d

    def test_edit_restore_and_cancel_keep_ram_and_storage_independent(self):
        memory.save(N95, 256, 6144)
        d = self.dialog(N95)
        self.assertEqual(d.initial, (256,6144,0,0))
        self.assertTrue(d.internal.default.isChecked())
        self.assertFalse(d.internal.amount.isEnabled())
        self.assertTrue(d.external.box.isVisible())
        self.assertFalse(d.engine.box.isVisible())
        self.assertIn('previous size', ' '.join(x.text() for x in d.findChildren(QLabel)))
        d.internal.custom.click()
        d.internal.amount.setValue(320)
        d.external.custom.click()
        d.external.amount.setValue(2048)
        d.ram_tab.click()
        self.assertFalse(d.internal.box.isVisible())
        self.assertTrue(d.engine.box.isVisible())
        d.save_button.click()
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(memory.storage_mb(N95), (320,2048))
        self.assertEqual(memory.storage_mb(N5800), (0,0))
        self.assertEqual(memory.phone_mb(N95), 256)
        self.assertEqual(memory.engine_mb(), 6144)
        memory.save(N95, 288, 0)
        self.assertEqual(memory.storage_mb(N95), (320,2048))
        again = self.dialog(N95)
        self.assertEqual(again.storage_values(), (320,2048))
        again.internal.default.click()
        again.reject()
        self.assertEqual(memory.storage_mb(N95), (320,2048))
        reset = self.dialog(N95)
        reset.internal.default.click()
        reset.external.default.click()
        reset.commit()
        self.assertEqual(memory.load(), {N95.id:288})

    def test_storage_defaults_follow_live_profile_without_changing_user_sizes(self):
        memory.save(N5800, 0, 0, 192, 3072)
        self.assertIn('64 MB', self.dialog(N5800).internal.default.text())
        N5800.state.parent.mkdir(parents=True, exist_ok=True)
        for internal, external in ((86,1024), (128,512)):
            state = {'model':N5800.engine, 'storage_defaults':[internal, external]}
            N5800.state.write_text(json.dumps(state), encoding='utf-8')
            d = self.dialog(N5800)
            self.assertIn(f'{internal} MB', d.internal.default.text())
            self.assertIn(f'{external} MB', d.external.default.text())
            self.assertEqual(d.storage_values(), (192,3072))
            d.internal.default.click()
            self.assertEqual(d.internal.amount.value(), internal)
            self.assertEqual(d.storage_values(), (0,3072))

    def test_bad_image_metadata_keeps_the_board_defaults(self):
        N5800.state.parent.mkdir(parents=True, exist_ok=True)
        for text in ('{', '[]', '{"storage_defaults":["86",true]}', '{"storage_defaults":[0]}',
                     '{"storage_defaults":[0,999999]}',
                     '{"model":"wrong", "storage_defaults":[128,256]}'):
            N5800.state.write_text(text, encoding='utf-8')
            self.assertEqual(tuple(d.default for d in memory.storage_layout(N5800)), (64,1024))

    def test_default_drive_sizes_and_bounds_across_eka2_models(self):
        for phone in devices.PHONES:
            if not phone.engine or phone.legacy:
                continue
            with self.subTest(phone=phone.code):
                d = self.dialog(phone)
                self.assertEqual(d.internal.amount.value(), 16 if phone.code == 'RM-38' else 64)
                self.assertEqual(d.external.amount.value(), 8192 if phone == N808 else 1024)
                for row, limit in ((d.internal,2048),(d.external,4096)):
                    row.custom.click()
                    self.assertEqual(row.amount.minimum(), 32)
                    self.assertEqual(row.amount.maximum(), limit)
                    self.assertLessEqual(row.amount.value(), limit)
                    row.default.click()
                    self.assertEqual(row.amount.value(), row.base)
                    self.assertEqual(row.value(), 0)

    def test_legacy_with_card_has_fixed_internal_and_custom_external(self):
        for code in ('NEM-4','RH-29','NHL-10'):
            phone = MODELS[code]
            with self.subTest(phone=code):
                d = self.dialog(phone)
                self.assertIsNone(d.internal)
                self.assertEqual(d.external.amount.value(), 64)
                d.external.custom.click()
                self.assertEqual(d.external.amount.minimum(), 16)
                self.assertEqual(d.external.amount.maximum(), 1024)
                d.external.amount.setValue(256)
                d.commit()
                self.assertEqual(memory.storage_mb(phone), (0,256))
                with self.assertRaises(ValueError):
                    memory.save(phone, 0, 0, 32, 0)
                self.assertEqual(memory.storage_mb(phone), (0,256))

    def test_fixed_storage_and_skin_only_models_have_no_editable_drives(self):
        for phone in (N70, replace(MODELS['RM-55'], engine='', experimental=False)):
            d = self.dialog(phone)
            self.assertIsNone(d.internal)
            self.assertIsNone(d.external)
            self.assertEqual(memory.storage_mb(phone), (0,0))
            with self.assertRaises(ValueError):
                memory.save(phone, 0, 0, 0, 64)

    def test_reject_out_of_range_values_and_corrupt_preferences(self):
        for internal, external in ((31,32),(2049,32),(32,31),(32,4097),('64',32),(32,True)):
            with self.assertRaises(ValueError):
                memory.save(N95, 0, 0, internal, external)
        self.assertFalse((self.root/'memory.json').exists())
        data = {N95.id+'.internal':True, N95.id+'.external':1024}
        self.assertEqual(memory.storage_mb(N95, data), (0,1024))
        self.assertEqual(memory.storage_mb(N95, []), (0,0))
