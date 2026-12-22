"""Exercise the Qt file picker with temporary Phoenix folders and dummy files."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent, QItemSelectionModel as Selection, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QTreeView

from studio import early_import
from studio.devices import PHONES
from studio.firmware import FirmwareDialog, phoenix_folder


class TestImportPicker(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('studio.devices.DATA', self.root))
        self.enterContext(patch.dict('os.environ', {
            'ProgramFiles(x86)': str(self.root / 'x86'),
            'ProgramFiles': str(self.root / 'native'),
        }))
        self.core = 'RM-320_35.0.001_PR.C0R'
        self.language = 'RM-320_35.0.001_PR.v13'
        self.uda = 'RM320_35.0.001_025_xxx_U01_uda.fpsx'
        self.extra = 'notes.txt'
        self.open_dialog('RM-320', (self.core, self.language, self.uda, self.extra))
        self.lang_role = 'rofs2'

    def open_dialog(self, code, names):
        self.phone = next(phone for phone in PHONES if phone.code == code)
        self.folder = self.root / 'x86' / 'Nokia' / 'Phoenix' / 'Products' / self.phone.code
        self.folder.mkdir(parents=True)
        for name in names:
            (self.folder / name).write_bytes(b'test fixture')
        self.dialog = FirmwareDialog(None, self.phone)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.show()
        self.addCleanup(self.close_dialog, self.dialog)

    def close_dialog(self, dialog):
        dialog.close()
        dialog.deleteLater()
        self.app.sendPostedEvents(dialog, QEvent.DeferredDelete)

    def tree(self, picker):
        picker.setAttribute(Qt.WA_DontShowOnScreen)
        picker.show()
        view = picker.findChild(QTreeView, 'treeView')
        self.assertIsNotNone(view)
        expected = {p.name for p in self.folder.iterdir()}
        # QFileSystemModel enumerates the folder on a background thread.
        deadline = monotonic() + 5
        while True:
            QTest.qWait(10)
            parent = view.rootIndex()
            model = view.model()
            rows = {model.index(i, 0, parent).data() for i in range(model.rowCount(parent))}
            if rows == expected or monotonic() >= deadline:
                self.assertEqual(rows, expected)
                return view

    def select(self, view, name, operation=Selection.Select):
        model = view.model()
        parent = view.rootIndex()
        index = next(idx for i in range(model.rowCount(parent))
                     if (idx := model.index(i, 0, parent)).data() == name)
        view.selectionModel().select(index, operation | Selection.Rows)
        QTest.qWait(10)

    def assert_preview(self, picker, *roles):
        for checklist in (picker.checklist, self.dialog.checklist):
            self.assertTrue(checklist.body.isVisible())
            checks = {role for role, box in checklist.boxes.items() if box.isChecked()}
            self.assertEqual(checks, set(roles))
            needed = {role for role, optional in self.dialog.files if not optional}
            self.assertIn(f'{len(needed.intersection(checks))} / {len(needed)}', checklist.heading.text())

    def browse(self, *names, cancel=False, role=None):
        def execute(picker):
            view = self.tree(picker)
            for name in names:
                self.select(view, name)
            if cancel:
                self.assert_preview(picker, 'core', self.lang_role)
                picker.reject()
            else:
                picker.accept()
                self.assertEqual(picker.result(), QDialog.Accepted)
            return picker.result()

        with patch.object(QFileDialog, 'exec', execute):
            if role:
                self.dialog.checklist.buttons[role].click()
            else:
                self.dialog.browse()

    def test_phoenix_folder_priority_and_fallback(self):
        native = self.root / 'native' / 'Nokia' / 'Phoenix' / 'Products'
        (native / self.phone.code).mkdir(parents=True)
        (native / 'RM-356').mkdir()
        self.assertEqual(Path(phoenix_folder(self.phone.code)), self.folder)
        self.assertEqual(Path(phoenix_folder('RM-356')), native / 'RM-356')
        self.assertEqual(phoenix_folder('missing'), '')
        picker = self.dialog.make_picker()
        self.assertEqual(Path(picker.directory().absolutePath()), self.folder)
        self.assertEqual(picker.fileMode(), QFileDialog.ExistingFiles)
        self.assertNotIn(self.phone.version, picker.windowTitle())
        self.assertEqual(picker.nameFilters(), ['All files (*)'])

    def test_3250_packing_list_is_parsed_once_and_retains_manual_names(self):
        files = ('base.bin', 'language.bin', 'contents.bin')
        self.open_dialog('RM-38', (*files, 'package.vpl'))
        entries = ''.join(f'<File><Name>{name}</Name><FileSubType>{role}</FileSubType></File>'
                          for role, name in zip(('Mcu', 'Ppm', 'Content'), files))
        (self.folder / 'package.vpl').write_text(
            '<VariantPackingList><Variant><VariantIdentification><TypeDesignator>RM-38</TypeDesignator>'
            '</VariantIdentification><SwVersion>04.60</SwVersion>'
            f'<FileList>{entries}</FileList></Variant></VariantPackingList>', encoding='utf-8')
        with patch.object(early_import, 'from_vpl', wraps=early_import.from_vpl) as parse:
            self.browse('package.vpl')
            parse.assert_called_once_with(self.phone, self.folder / 'package.vpl')
        self.assertTrue(self.dialog.build.isEnabled(), self.dialog.note.text())
        self.assertEqual(self.dialog.pairs, [(self.folder / name, name) for name in files])
        self.assertEqual(self.dialog.version, '04.60')
        text = ' '.join(label.text() for label in self.dialog.findChildren(QLabel))
        self.assertIn('experimental', text)
        self.assertNotIn('cannot start', text)

    def test_n93_compact_pair_enables_import_without_uda(self):
        files = ('RM55PE110034.C0', 'RM55PE110034.V01')
        self.open_dialog('RM-55', files)
        d = self.dialog
        text = ' '.join(label.text() for label in d.findChildren(QLabel))
        self.assertIn('experimental', text)
        self.assertNotIn('cannot start', text)
        self.assertIn('RM55PEXXXXXX.C0', d.checklist.hints['core'].text())
        self.assertIn('RM55PEXXXXXX.V01', d.checklist.hints['rofs2'].text())
        self.browse(*reversed(files))
        self.assertEqual(d.version_edit.text(), '11.0.034')
        self.assertTrue(d.version_edit.isReadOnly())
        self.assertFalse(d.checklist.boxes['uda'].isChecked())
        self.assertTrue(d.build.isEnabled(), d.note.text())
        d.build.click()
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(d.pairs, [(self.folder / name, name) for name in files])

    def test_real_tree_selection_and_deselection_mirror_both_checklists(self):
        picker = self.dialog.make_picker()
        view = self.tree(picker)
        self.assert_preview(picker)
        self.select(view, self.core)
        self.assert_preview(picker, 'core')
        self.assertIn(self.core, picker.checklist.boxes['core'].text())
        self.assertIn('35.0.001', picker.checklist.version.text())
        self.select(view, self.language)
        self.assert_preview(picker, 'core', self.lang_role)
        self.select(view, self.core, Selection.Deselect)
        self.assert_preview(picker, self.lang_role)
        self.select(view, self.language, Selection.Deselect)
        self.assert_preview(picker)
        self.assertFalse(self.dialog.chosen)
        self.assertFalse(self.dialog.build.isEnabled())
        picker.reject()

    def test_batch_selection_cancel_remove_and_confirm(self):
        d = self.dialog
        self.browse(self.language)
        self.assertEqual(d.chosen, {self.lang_role: self.folder / self.language})
        self.assertFalse(d.build.isEnabled())
        self.browse(self.core, cancel=True)
        self.assertFalse(d.checklist.boxes['core'].isChecked())
        self.assertTrue(d.checklist.boxes[self.lang_role].isChecked())
        self.assertFalse(d.build.isEnabled())
        self.browse(self.core)
        self.assertTrue(d.build.isEnabled())
        d.checklist.boxes['core'].click()
        self.assertFalse(d.build.isEnabled())
        self.assertFalse(d.pairs)
        self.assertNotIn('core', d.chosen)
        self.browse(self.core)
        d.build.click()
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual([path for path, _ in d.pairs], [self.folder / n for n in (self.core, self.language)])

    def test_ignore_unrelated_files_and_recheck_missing_input_on_confirm(self):
        d = self.dialog
        self.browse(self.core, self.extra, self.language)
        self.assertTrue(d.build.isEnabled())
        self.assertIn('Ignored 1', d.note.text())
        self.assertEqual(set(d.chosen), {'core', self.lang_role})
        (self.folder / self.core).unlink()
        d.confirm()
        self.assertFalse(d.build.isEnabled())
        self.assertFalse(d.pairs)
        self.assertNotEqual(d.result(), QDialog.Accepted)
        self.assertIn(self.core, d.note.text())

    def test_optional_selection_is_shown_by_filename_but_not_required(self):
        self.browse(self.core, self.language, self.uda)
        d = self.dialog
        box = d.checklist.boxes['uda']
        self.assertTrue(box.isChecked())
        self.assertIn(self.uda, box.text())
        self.assertIn('2 / 2', d.checklist.heading.text())
        self.assertEqual(len(d.pairs), 3)
        box.click()
        self.assertTrue(d.build.isEnabled())
        self.assertEqual(len(d.pairs), 2)

    def test_alternate_5800_four_file_selection_uses_core_version(self):
        files = {
            'core': 'RM-356_60.0.003_prd.core.C00',
            'rofs2': 'RM-356_60.0.003_prd.rofs2.V05',
            'rofs3': 'RM-356_60.0.003_C01_prd.rofs3.fpsx',
            'uda': 'RM-356_60.0.001_026_000_U01.uda.fpsx',
        }
        self.open_dialog('RM-356', files.values())
        d = self.dialog
        self.browse(*reversed(files.values()))
        self.assertEqual(d.version, '60.0.003')
        self.assertTrue(d.version_edit.isReadOnly())
        self.assertEqual(d.version_edit.text(), d.version)
        for role, name in files.items():
            self.assertTrue(d.checklist.boxes[role].isChecked())
            self.assertIn(name, d.checklist.boxes[role].text())
            self.assertEqual(d.chosen[role], self.folder / name)
        self.assertEqual(len(d.pairs), 4, d.note.text())
        self.assertTrue(d.build.isEnabled())
        d.confirm()
        self.assertEqual(d.result(), QDialog.Accepted)

    def test_assign_unconventional_names_and_enter_version(self):
        d = self.dialog
        for name in ('alpha.bin','beta.bin'):
            (self.folder / name).write_bytes(b'fixture')
        self.browse('alpha.bin', role='core')
        self.browse('beta.bin', role=self.lang_role)
        self.assertEqual(d.chosen, {'core': self.folder/'alpha.bin', self.lang_role: self.folder/'beta.bin'})
        self.assertFalse(d.build.isEnabled())
        self.assertFalse(d.version_edit.isReadOnly())
        QTest.keyClicks(d.version_edit, '34.0.003')
        self.assertEqual(d.version, '34.0.003')
        self.assertTrue(d.build.isEnabled(), d.note.text())
        self.browse(self.core, role='core')
        self.assertEqual(d.version, '35.0.001')
        self.assertTrue(d.version_edit.isReadOnly())
