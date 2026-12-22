"""Filename examples guide selection without constraining a firmware set."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QTreeView

from studio.devices import PHONES
from studio.firmware import FirmwareDialog


class TestImportHints(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.root))
        self.enterContext(patch.dict('os.environ', {
            'ProgramFiles(x86)': str(self.root), 'ProgramFiles': str(self.root),
        }))

    def dialog(self, code):
        phone = next(p for p in PHONES if p.code == code)
        folder = self.root / 'Nokia' / 'Phoenix' / 'Products' / code
        folder.mkdir(parents=True)
        dialog = FirmwareDialog(None, phone)
        dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.addCleanup(self.close_dialog, dialog)
        return dialog

    def close_dialog(self, dialog):
        dialog.close()
        dialog.deleteLater()
        self.app.sendPostedEvents(dialog, QEvent.DeferredDelete)

    def test_examples_follow_the_phone_and_include_optional_components(self):
        for phone in PHONES:
            if not phone.engine:
                continue
            with self.subTest(model=phone.code):
                dialog = self.dialog(phone.code)
                checklist = dialog.checklist
                self.assertEqual(list(checklist.hints), list(dict(dialog.files)))
                self.assertIn('examples', checklist.guide.text())
                for role, optional in dialog.files:
                    example = checklist.hints[role].text()
                    self.assertNotIn('*', example)
                    self.assertEqual('optional' in checklist.boxes[role].text(), optional)
                    if phone.legacy:
                        self.assertEqual(example, phone.legacy[0 if role == 'core' else 1])
                    else:
                        self.assertIn('XXXXXXXX', example)
                        self.assertNotIn(phone.version, example)
                        self.assertIn(phone.title if phone.code == 'RM-132'
                                      else phone.code.replace('-', ''),
                                      example.upper().replace('-', ''))

    def test_5800_examples_remain_readable_in_both_small_windows(self):
        dialog = self.dialog('RM-356')
        dialog.resize(635, 480)
        dialog.show()
        examples = {
            'core': 'RM-356_XXXXXXXX_prd.core.C00',
            'rofs2': 'RM-356_XXXXXXXX_prd.rofs2.V05',
            'rofs3': 'RM-356_XXXXXXXX_C01_prd.rofs3.fpsx',
            'uda': 'RM-356_XXXXXXXX_026_000_U01.uda.fpsx',
        }
        selected = {}
        for role, example in examples.items():
            filename = example.replace('XXXXXXXX', '60.0.003').replace('C01', 'C04').replace('V05', 'V12')
            selected[role] = Path(dialog.folder) / filename
            selected[role].write_bytes(b'firmware fixture')
        dialog.chosen, notice = dialog.merge(selected.values())
        dialog.update_selection(notice)
        self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
        picker = dialog.make_picker()
        picker.setAttribute(Qt.WA_DontShowOnScreen)
        picker.resize(655, 500)
        picker.show()
        self.app.processEvents()
        self.assertEqual(picker.nameFilters(), ['All files (*)'])
        self.assertGreater(picker.findChild(QTreeView, 'treeView').viewport().height(), 40)
        for checklist in (dialog.checklist, picker.checklist):
            for role, sample in examples.items():
                hint = checklist.hints[role]
                self.assertTrue(hint.isVisible())
                self.assertIn(sample, hint.text())
                self.assertGreaterEqual(hint.height(), hint.heightForWidth(hint.width()))
                self.assertGreaterEqual(hint.contentsRect().width(), hint.fontMetrics().horizontalAdvance(sample))
                self.assertIn(selected[role].name, checklist.boxes[role].text())
            for variant in ('C01', 'C02', 'C03', 'C04'):
                self.assertIn(variant, checklist.hints['rofs3'].text())
        picker.reject()
        dialog.remove('rofs3')
        self.assertIn(examples['rofs3'], dialog.checklist.hints['rofs3'].text())

    def test_808_language_and_variant_names_are_hints_only(self):
        dialog = self.dialog('RM-807')
        examples = dialog.checklist.hints
        self.assertIn('<language>_79u_prd.rofs2.fpsx', examples['rofs2'].text())
        self.assertIn('_C00.01_79u_prd.rofs3.fpsx', examples['rofs3'].text())
        self.assertIn('_U11.01_79u.uda.fpsx', examples['uda'].text())
        for role, hint in examples.items():
            name = hint.text().replace('XXXXXXXX', '112.020.0311').replace('<language>', 'English')
            path = Path(dialog.folder) / name
            path.write_bytes(b'firmware fixture')
            dialog.chosen, notice = dialog.merge([path])
            self.assertFalse(notice)
            self.assertEqual(dialog.chosen[role], path)
        dialog.update_selection()
        self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
        self.assertEqual(dialog.version, '112.020.0311')
