"""Exercise the Qt file picker with temporary Phoenix folders and dummy files."""

from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtCore import QItemSelectionModel as Selection
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QTreeView

from studio import early_import
from studio.devices import PHONES
from studio.firmware import FirmwareDialog, phoenixFolder


class TestImportPicker(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("studio.devices.DATA", self.root))
        self.enterContext(
            patch.dict(
                "os.environ",
                {
                    "ProgramFiles(x86)": str(self.root / "x86"),
                    "ProgramFiles": str(self.root / "native"),
                },
            )
        )
        self.core = "RM-320_35.0.001_PR.C0R"
        self.language = "RM-320_35.0.001_PR.v13"
        self.uda = "RM320_35.0.001_025_xxx_U01_uda.fpsx"
        self.extra = "notes.txt"
        self.openDialog("RM-320", (self.core, self.language, self.uda, self.extra))
        self.langRole = "rofs2"

    def openDialog(self, code, names):
        self.phone = next(phone for phone in PHONES if phone.code == code)
        self.folder = self.root / "x86" / "Nokia" / "Phoenix" / "Products" / self.phone.code
        self.folder.mkdir(parents=True)
        for name in names:
            (self.folder / name).write_bytes(b"test fixture")
        self.dialog = FirmwareDialog(None, self.phone)
        self.dialog.setAttribute(Qt.WA_DontShowOnScreen)
        self.dialog.show()
        self.addCleanup(self.closeDialog, self.dialog)

    def closeDialog(self, dialog):
        dialog.close()
        dialog.deleteLater()
        self.app.sendPostedEvents(dialog, QEvent.DeferredDelete)

    def tree(self, picker):
        picker.setAttribute(Qt.WA_DontShowOnScreen)
        picker.show()
        view = picker.findChild(QTreeView, "treeView")
        self.assertIsNotNone(view)
        expected = {folderEntry.name for folderEntry in self.folder.iterdir()}
        # QFileSystemModel enumerates the folder on a background thread.
        deadline = monotonic() + 5
        while True:
            QTest.qWait(10)
            parent = view.rootIndex()
            model = view.model()
            rows = {
                model.index(rowIndex, 0, parent).data()
                for rowIndex in range(model.rowCount(parent))
            }
            if rows == expected or monotonic() >= deadline:
                self.assertEqual(rows, expected)
                return view

    def select(self, view, name, operation=Selection.Select):
        model = view.model()
        parent = view.rootIndex()
        candidateIndexes = (
            model.index(rowIndex, 0, parent) for rowIndex in range(model.rowCount(parent))
        )
        index = next(itemIndex for itemIndex in candidateIndexes if itemIndex.data() == name)
        view.selectionModel().select(index, operation | Selection.Rows)
        QTest.qWait(10)

    def assertPreview(self, picker, *roles):
        for checklist in (picker.checklist, self.dialog.checklist):
            self.assertTrue(checklist.body.isVisible())
            checks = {role for role, box in checklist.boxes.items() if box.isChecked()}
            self.assertEqual(checks, set(roles))
            needed = {role for role, optional in self.dialog.files if not optional}
            self.assertIn(
                f"{len(needed.intersection(checks))} / {len(needed)}", checklist.heading.text()
            )

    def browse(self, *names, cancel=False, role=None):
        def execute(picker):
            view = self.tree(picker)
            for name in names:
                self.select(view, name)
            if cancel:
                self.assertPreview(picker, "core", self.langRole)
                picker.reject()
            else:
                picker.accept()
                self.assertEqual(picker.result(), QDialog.Accepted)
            return picker.result()

        with patch.object(QFileDialog, "exec", execute):
            if role:
                self.dialog.checklist.buttons[role].click()
            else:
                self.dialog.browse()

    def testPhoenixFolderPriorityAndFallback(self):
        native = self.root / "native" / "Nokia" / "Phoenix" / "Products"
        (native / self.phone.code).mkdir(parents=True)
        (native / "RM-356").mkdir()
        self.assertEqual(Path(phoenixFolder(self.phone.code)), self.folder)
        self.assertEqual(Path(phoenixFolder("RM-356")), native / "RM-356")
        self.assertEqual(phoenixFolder("missing"), "")
        picker = self.dialog.makePicker()
        self.assertEqual(Path(picker.directory().absolutePath()), self.folder)
        self.assertEqual(picker.fileMode(), QFileDialog.ExistingFiles)
        self.assertNotIn(self.phone.version, picker.windowTitle())
        self.assertEqual(picker.nameFilters(), ["All files (*)"])

    def test3250PackingListIsParsedOnceAndRetainsManualNames(self):
        files = ("base.bin", "language.bin", "contents.bin")
        self.openDialog("RM-38", (*files, "package.vpl"))
        entries = "".join(
            f"<File><Name>{name}</Name><FileSubType>{role}</FileSubType></File>"
            for role, name in zip(("Mcu", "Ppm", "Content"), files)
        )
        (self.folder / "package.vpl").write_text(
            "<VariantPackingList><Variant><VariantIdentification><TypeDesignator>RM-38</TypeDesignator>"
            "</VariantIdentification><SwVersion>04.60</SwVersion>"
            f"<FileList>{entries}</FileList></Variant></VariantPackingList>",
            encoding="utf-8",
        )
        with patch.object(early_import, "fromVpl", wraps=early_import.fromVpl) as parse:
            self.browse("package.vpl")
            parse.assert_called_once_with(self.phone, self.folder / "package.vpl")
        self.assertTrue(self.dialog.build.isEnabled(), self.dialog.note.text())
        self.assertEqual(self.dialog.pairs, [(self.folder / name, name) for name in files])
        self.assertEqual(self.dialog.version, "04.60")
        text = " ".join(label.text() for label in self.dialog.findChildren(QLabel))
        self.assertIn("experimental", text)
        self.assertNotIn("cannot start", text)

    def testN93CompactPairEnablesImportWithoutUda(self):
        files = ("RM55PE110034.C0", "RM55PE110034.V01")
        self.openDialog("RM-55", files)
        importDialog = self.dialog
        text = " ".join(label.text() for label in importDialog.findChildren(QLabel))
        self.assertIn("experimental", text)
        self.assertNotIn("cannot start", text)
        self.assertIn("RM55PEXXXXXX.C0", importDialog.checklist.hints["core"].text())
        self.assertIn("RM55PEXXXXXX.V01", importDialog.checklist.hints["rofs2"].text())
        self.browse(*reversed(files))
        self.assertEqual(importDialog.versionEdit.text(), "11.0.034")
        self.assertTrue(importDialog.versionEdit.isReadOnly())
        self.assertFalse(importDialog.checklist.boxes["uda"].isChecked())
        self.assertTrue(importDialog.build.isEnabled(), importDialog.note.text())
        importDialog.build.click()
        self.assertEqual(importDialog.result(), QDialog.Accepted)
        self.assertEqual(importDialog.pairs, [(self.folder / name, name) for name in files])

    def testRealTreeSelectionAndDeselectionMirrorBothChecklists(self):
        picker = self.dialog.makePicker()
        view = self.tree(picker)
        self.assertPreview(picker)
        self.select(view, self.core)
        self.assertPreview(picker, "core")
        self.assertIn(self.core, picker.checklist.boxes["core"].text())
        self.assertIn("35.0.001", picker.checklist.version.text())
        self.select(view, self.language)
        self.assertPreview(picker, "core", self.langRole)
        self.select(view, self.core, Selection.Deselect)
        self.assertPreview(picker, self.langRole)
        self.select(view, self.language, Selection.Deselect)
        self.assertPreview(picker)
        self.assertFalse(self.dialog.chosen)
        self.assertFalse(self.dialog.build.isEnabled())
        picker.reject()

    def testBatchSelectionCancelRemoveAndConfirm(self):
        importDialog = self.dialog
        self.browse(self.language)
        self.assertEqual(importDialog.chosen, {self.langRole: self.folder / self.language})
        self.assertFalse(importDialog.build.isEnabled())
        self.browse(self.core, cancel=True)
        self.assertFalse(importDialog.checklist.boxes["core"].isChecked())
        self.assertTrue(importDialog.checklist.boxes[self.langRole].isChecked())
        self.assertFalse(importDialog.build.isEnabled())
        self.browse(self.core)
        self.assertTrue(importDialog.build.isEnabled())
        importDialog.checklist.boxes["core"].click()
        self.assertFalse(importDialog.build.isEnabled())
        self.assertFalse(importDialog.pairs)
        self.assertNotIn("core", importDialog.chosen)
        self.browse(self.core)
        importDialog.build.click()
        self.assertEqual(importDialog.result(), QDialog.Accepted)
        self.assertEqual(
            [path for path, _ in importDialog.pairs],
            [self.folder / fileName for fileName in (self.core, self.language)],
        )

    def testIgnoreUnrelatedFilesAndRecheckMissingInputOnConfirm(self):
        importDialog = self.dialog
        self.browse(self.core, self.extra, self.language)
        self.assertTrue(importDialog.build.isEnabled())
        self.assertIn("Ignored 1", importDialog.note.text())
        self.assertEqual(set(importDialog.chosen), {"core", self.langRole})
        (self.folder / self.core).unlink()
        importDialog.confirm()
        self.assertFalse(importDialog.build.isEnabled())
        self.assertFalse(importDialog.pairs)
        self.assertNotEqual(importDialog.result(), QDialog.Accepted)
        self.assertIn(self.core, importDialog.note.text())

    def testOptionalSelectionIsShownByFilenameButNotRequired(self):
        self.browse(self.core, self.language, self.uda)
        importDialog = self.dialog
        box = importDialog.checklist.boxes["uda"]
        self.assertTrue(box.isChecked())
        self.assertIn(self.uda, box.text())
        self.assertIn("2 / 2", importDialog.checklist.heading.text())
        self.assertEqual(len(importDialog.pairs), 3)
        box.click()
        self.assertTrue(importDialog.build.isEnabled())
        self.assertEqual(len(importDialog.pairs), 2)

    def testAlternate5800FourFileSelectionUsesCoreVersion(self):
        files = {
            "core": "RM-356_60.0.003_prd.core.C00",
            "rofs2": "RM-356_60.0.003_prd.rofs2.V05",
            "rofs3": "RM-356_60.0.003_C01_prd.rofs3.fpsx",
            "uda": "RM-356_60.0.001_026_000_U01.uda.fpsx",
        }
        self.openDialog("RM-356", files.values())
        importDialog = self.dialog
        self.browse(*reversed(files.values()))
        self.assertEqual(importDialog.version, "60.0.003")
        self.assertTrue(importDialog.versionEdit.isReadOnly())
        self.assertEqual(importDialog.versionEdit.text(), importDialog.version)
        for role, name in files.items():
            self.assertTrue(importDialog.checklist.boxes[role].isChecked())
            self.assertIn(name, importDialog.checklist.boxes[role].text())
            self.assertEqual(importDialog.chosen[role], self.folder / name)
        self.assertEqual(len(importDialog.pairs), 4, importDialog.note.text())
        self.assertTrue(importDialog.build.isEnabled())
        importDialog.confirm()
        self.assertEqual(importDialog.result(), QDialog.Accepted)

    def testAssignUnconventionalNamesAndEnterVersion(self):
        importDialog = self.dialog
        for name in ("alpha.bin", "beta.bin"):
            (self.folder / name).write_bytes(b"fixture")
        self.browse("alpha.bin", role="core")
        self.browse("beta.bin", role=self.langRole)
        self.assertEqual(
            importDialog.chosen,
            {"core": self.folder / "alpha.bin", self.langRole: self.folder / "beta.bin"},
        )
        self.assertFalse(importDialog.build.isEnabled())
        self.assertFalse(importDialog.versionEdit.isReadOnly())
        QTest.keyClicks(importDialog.versionEdit, "34.0.003")
        self.assertEqual(importDialog.version, "34.0.003")
        self.assertTrue(importDialog.build.isEnabled(), importDialog.note.text())
        self.browse(self.core, role="core")
        self.assertEqual(importDialog.version, "35.0.001")
        self.assertTrue(importDialog.versionEdit.isReadOnly())
