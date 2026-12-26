"""Custom profiles use isolated, synthetic data and never start the local VM."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from app import Studio
from studio import devices, profiles
from studio.firmware import FirmwareDialog
from studio.keymap import qcode
from studio.memory import storageLayout
from studio.runner import Runner
from studio.variants import firmwareVersion, identify, roles, variantId
from studio_variants_legacy import _profile


class Profiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.root))
        self.enterContext(
            patch.dict(
                "os.environ",
                {
                    "ProgramFiles(x86)": str(self.root),
                    "ProgramFiles": str(self.root),
                },
            )
        )
        self.addCleanup(devices.PHONES.__setitem__, slice(None), devices.PHONES.copy())
        profiles.loadProfiles()

    def testSidebarDialogSelectionPersistenceAndSorting(self):
        window = Studio()
        self.addCleanup(window.close)
        window.setAttribute(Qt.WA_DontShowOnScreen)
        window.resize(877, 582)
        window.show()
        self.app.processEvents()
        self.assertGreater(
            window.add.mapTo(window, window.add.rect().topLeft()).y(),
            window.list.mapTo(window, window.list.rect().bottomLeft()).y(),
        )
        window.search.setText("n95")
        window.list.setCurrentRow(devices.PHONES.index(devices.DEFAULT_PHONE))
        original = window.phone
        dialog = profiles.ProfileDialog(window, original)
        self.assertEqual(dialog.base.currentData(), original.code)
        self.assertEqual(dialog.base.count(), len(devices.BUILTINS))
        dialog.name.setText("Nokia N9")
        dialog.code.setText("rm-0320")
        dialog.create.click()
        self.assertIsNone(dialog.phone)
        self.assertIn("already", dialog.error.text())
        dialog.code.setText("rm 600")

        def submit():
            dialog.create.click()
            return dialog.result()

        with (
            patch("app.ProfileDialog", return_value=dialog),
            patch.object(dialog, "exec", side_effect=submit),
        ):
            window.add.click()
        self.assertEqual(window.phone.title, "N9")
        self.assertEqual(window.phone.displayName, "Nokia N9")
        self.assertEqual(window.phone.code, "RM-600")
        self.assertEqual(window.search.text(), "")
        self.assertTrue(window.rom.isEnabled())
        self.assertFalse(window.start.isEnabled())
        self.assertEqual(window.view.count(), 3)
        self.assertIn("display", window.face.zones)
        self.assertEqual(window.list.currentRow(), devices.PHONES.index(window.phone))
        self.assertLess(
            window.list.currentRow(),
            next(
                phoneIndex
                for phoneIndex, candidatePhone in enumerate(devices.PHONES)
                if candidatePhone.title == "N70"
            ),
        )
        window.view.setCurrentText("Media")
        self.assertTrue(window.face.turn)
        self.assertNotEqual(window.editor.skinfile, original.skin)
        window.list.setCurrentRow(devices.PHONES.index(original))
        self.assertEqual(window.phone, original)
        self.assertEqual(window.thumbnails.current, devices.PHONES.index(original))
        window.search.setText("rm-600")
        self.assertEqual(
            [
                candidatePhone.title
                for phoneIndex, candidatePhone in enumerate(devices.PHONES)
                if not window.list.isRowHidden(phoneIndex)
            ],
            ["N9"],
        )
        self.assertEqual(
            json.loads((self.root / "custom-profiles.json").read_text()),
            [dict(title="N9", code="RM-600", template="RM-320")],
        )
        current = devices.PHONES.copy()
        devices.PHONES[:] = devices.BUILTINS
        profiles.loadProfiles()
        self.assertEqual(devices.PHONES, current)

    def testOtherBrandsKeepTheirNameAndIsolateTheirStorage(self):
        self.assertEqual(devices.DEFAULT_PHONE.displayName, "Nokia N95 8GB")
        phone = profiles.addProfile("Samsung i8910", "gt-i8910", "RM-356")
        other = profiles.addProfile("Samsung Omnia", "i8910", "RM-356")
        self.assertEqual(phone.code, "GT-I8910")
        self.assertEqual(phone.displayName, "Samsung i8910")
        self.assertEqual(other.displayName, "Samsung Omnia")
        self.assertNotEqual(phone.state, other.state)
        self.assertNotEqual(phone.skin, phone.template.skin)
        dialog = FirmwareDialog(None, phone)
        self.addCleanup(dialog.deleteLater)
        labels = [widget.text() for widget in dialog.findChildren(QLabel)]
        self.assertIn("Samsung i8910   /   GT-I8910", labels)
        self.assertFalse(any("Nokia Samsung" in text for text in labels))
        with self.assertRaises(ValueError):
            profiles.addProfile("Duplicate", "GTI8910", "RM-356")
        profiles.loadProfiles()
        self.assertIn(phone, devices.PHONES)
        self.assertIn(other, devices.PHONES)
        for bad in (
            "../123",
            "1|2",
            "-I8910",
            'GT-I8910"',
            "GT-I8910/",
            "GT-I8910.",
            "COM1",
            "GT-I8910:1",
            "GT--123",
            "RM-0",
            "GT-I8910000",
            "GT-İ1234",
            "GT-I8\n910",
        ):
            with self.subTest(code=bad), self.assertRaises(ValueError):
                profiles.addProfile("Invalid", bad, "RM-356")

    def testValidationCancelAndWriteFailureLeaveProfilesUnchanged(self):
        for title, code, base in (
            ("", "888", "RM-320"),
            ("<b>bad", "888", "RM-320"),
            ("Test", "../888", "RM-320"),
            ("Test", "999", "RM-999"),
        ):
            with self.assertRaises(ValueError):
                profiles.addProfile(title, code, base)
        with patch("studio.profiles.saveJson", side_effect=OSError("Disk full")):
            dialog = profiles.ProfileDialog(None, devices.DEFAULT_PHONE)
            dialog.name.setText("N97")
            dialog.code.setText("505")
            dialog.create.click()
            self.assertEqual(dialog.error.text(), "Disk full")
            dialog.reject()
            self.assertEqual(dialog.result(), QDialog.Rejected)
        self.assertFalse(list(self.root.iterdir()))
        path = self.root / "custom-profiles.json"
        path.write_text('[{"engine":"untrusted"}]')
        with self.assertRaises(ValueError):
            profiles.loadProfiles()
        self.assertEqual(tuple(devices.PHONES), devices.BUILTINS)

    def testFirmwareMappingAndIsolationForEveryTemplate(self):
        for prefix in ("", "GT-I"):
            with self.subTest(prefix=prefix):
                self.checkTemplateFiles(prefix)

    def checkTemplateFiles(self, prefix):
        for phoneIndex, base in enumerate(devices.BUILTINS):
            with self.subTest(template=base.code):
                phone = profiles.addProfile(
                    "Test " + str(phoneIndex), prefix + str(880 + phoneIndex), base.code
                )
                self.assertEqual(phone.size, base.size)
                self.assertEqual(storageLayout(phone), storageLayout(base))
                self.assertEqual(qcode(phone, "up"), qcode(base, "up"))
                self.assertEqual(roles(phone), roles(base))
                self.assertNotEqual(phone.skin, base.skin)
                self.assertNotEqual(phone.state, base.state)
                dialog = FirmwareDialog(None, phone)
                self.addCleanup(dialog.deleteLater)
                paths = []
                for role, hint in dialog.checklist.hints.items():
                    name = hint.text().split("  or  ")[0].split("  (")[0]
                    name = name.replace("XXXXXXXX", base.version).replace("<language>", "English")
                    name = name.replace("XXXXXXX", "1234567").replace("XXXXXX", "110034")
                    self.assertTrue(name.replace("-", "").startswith(phone.code.replace("-", "")))
                    path = self.root / name
                    path.write_bytes(b"fixture")
                    self.assertEqual(identify(phone, path), role)
                    paths.append(path)
                dialog.chosen, notice = dialog.merge(reversed(paths))
                dialog.updateSelection(notice)
                self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
                self.assertEqual(dialog.version, phone.version)
                self.assertEqual(
                    dialog.pairs, [(firmwarePath, firmwarePath.name) for firmwarePath in paths]
                )
                build = Runner(phone, "build", dialog.pairs)
                build.selectBuild()
                self.assertRegex(build.variant, r"^[0-9a-f]{12}$")
                self.assertNotEqual(build.variant, variantId(base, base.version, dialog.pairs))
                if phone.legacy:
                    self.assertFalse(_profile(phone.engine, build.instance)[1])
                else:
                    self.assertTrue(build.engine.startswith(phone.engine + "@"))
                self.assertNotEqual(build.instance, base.profileId)
                phone.state.parent.mkdir(exist_ok=True)
                phone.state.write_text(
                    json.dumps(
                        dict(model=phone.engine, firmware=phone.version, variant=build.variant)
                    )
                )
                run = Runner(phone, "run")
                self.assertEqual((build.engine, build.instance), (run.engine, run.instance))
                self.assertFalse(base.state.exists())

    def e51Dialog(self, names):
        phone = profiles.addProfile("E51", "RM-244", "RM-320")
        dialog = FirmwareDialog(None, phone)
        self.addCleanup(dialog.deleteLater)
        paths = []
        for name in names:
            path = self.root / name
            path.write_bytes(b"fixture")
            paths.append(path)
        dialog.chosen, notice = dialog.merge(reversed(paths))
        self.assertEqual(notice, "")
        dialog.updateSelection()
        return dialog

    def testE51CompactPhoenixVersionReachesTheGuestWithDots(self):
        names = ["rm244_2003436_prd.c00", "rm244_2003436_prd.v05", "rm244_2003436.01U"]
        dialog = self.e51Dialog(names)
        self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
        self.assertTrue(dialog.versionEdit.isReadOnly())
        self.assertEqual(dialog.versionEdit.text(), "200.34.36")
        self.assertEqual([name for path, name in dialog.pairs], names)
        self.assertEqual(
            firmwareVersion(dialog.phone, {"core": "RM-244_200.34.36_prd.c00"}), "200.34.36"
        )
        self.assertEqual(
            firmwareVersion(dialog.phone, {"rofs2": dialog.chosen["rofs2"]}), "200.34.36"
        )
        self.assertEqual(firmwareVersion(dialog.phone, {"uda": dialog.chosen["uda"]}), "")
        otherPack = self.root / "rm244_3003456_prd.v05"
        otherPack.write_bytes(b"fixture")
        dialog.chosen["rofs2"] = otherPack
        dialog.updateSelection()
        self.assertFalse(dialog.build.isEnabled())
        self.assertIn("300.34.56", dialog.note.text())
        self.assertIsNone(identify(dialog.phone, "RM-320_35.0.001_PR.C0R"))

    def testE51ManualInputPreservesZerosAndRejectsAPartialVersion(self):
        dialog = self.e51Dialog(["phone.c00", "language.v05"])
        self.assertFalse(dialog.versionEdit.isReadOnly())
        for value in ("200.3", "v200.3", "200343", "200343600"):
            dialog.versionEdit.setText(value)
            self.assertFalse(dialog.build.isEnabled())
        for value in ("2003436", "V 200.34.36", "v2003436"):
            dialog.versionEdit.setText(value)
            self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
            self.assertEqual(dialog.version, "200.34.36")
        dialog.versionEdit.setText("40034011")
        dialog.confirm()
        self.assertEqual(dialog.version, "400.34.011")
        self.assertEqual(dialog.versionEdit.text(), dialog.version)

    def testE51ImportFailureShowsActualCoreIdentityInsteadOfAnOldLog(self):
        dialog = self.e51Dialog(["rm244_2003436_prd.c00", "rm244_2003436_prd.v05"])
        worker = Runner(dialog.phone, "build", dialog.pairs)
        worker.version = dialog.version
        worker.upload = Mock()
        connection = Mock()
        channel = connection.get_transport.return_value.open_session.return_value
        channel.recv_ready.return_value = False
        channel.recv_stderr_ready.side_effect = [True, False]
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 1
        channel.recv_stderr.return_value = (
            b"Traceback (most recent call last):\n"
            b"ValueError: The core reports RM-320 35.0.001. Expected RM-244 200.34.36.\n"
        )
        previousLog = Mock()
        previousLog.read.return_value = b"Previous attempt: No space left on device\n"
        connection.exec_command.return_value = None, previousLog, None
        with patch("studio.runner.DATA", self.root):
            with self.assertRaisesRegex(RuntimeError, "reports RM-320 .*Expected RM-244"):
                worker.stream(connection, None)
        command = channel.exec_command.call_args.args[0]
        self.assertIn("nokia-n95-8gb-rm320@200.34.36-ifz-", command)
        self.assertTrue(command.endswith(" RM-244"))
        detail = (self.root / "last-error.txt").read_text(encoding="utf-8")
        self.assertIn("RM-244 | 200.34.36", detail)
        self.assertIn("core SHA256:", detail)
        self.assertNotIn("Previous attempt", detail)
        self.assertFalse(dialog.phone.state.exists())
        self.assertFalse(dialog.phone.template.state.exists())

    def testE51ProductVariantsCannotShareFirmware(self):
        first = profiles.addProfile("E51", "RM-244", "RM-320")
        other = profiles.addProfile("E51", "RM-426", "RM-320")
        self.assertIsNone(identify(first, "rm426_2013401_prd.c00"))
        self.assertIsNone(identify(other, "rm244_2003436_prd.c00"))
        self.assertEqual(firmwareVersion(other, {"core": "rm426_2013401_prd.c00"}), "201.34.01")

    def testCustomIdentityAndManualRoleAssignment(self):
        phone = profiles.addProfile("N97", "RM-505", "RM-356")
        dialog = FirmwareDialog(None, phone)
        self.addCleanup(dialog.deleteLater)
        self.assertIsNone(identify(phone, "RM-356_60.0.003_prd.core.C00"))
        for role, optional in dialog.files:
            if optional:
                continue
            path = self.root / ("custom-" + str(len(dialog.chosen)) + ".fpsx")
            path.write_bytes(b"fixture")
            dialog.chosen, notice = dialog.merge([path], role)
            self.assertEqual(notice, "")
        dialog.versionEdit.setText("22.0.110")
        self.assertTrue(dialog.build.isEnabled(), dialog.note.text())
        self.assertEqual(len(dialog.pairs), 3)
