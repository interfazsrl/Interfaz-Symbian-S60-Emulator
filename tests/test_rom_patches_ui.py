"""Offline ROM patch controls stay inside Developer Options and fail closed."""
from io import BytesIO
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock
import zipfile
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app import Studio
from studio import developer, devices
from studio.phone_menu import DrawerItem
from studio_rom_patches import EDITION_RULES, INSTALLSERVER_ASSETS, INSTALLSERVER_MODELS, OPEN4ALL


class OfflinePatchUiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(devices, "DATA", self.root))
        self.window = Studio()
        self.addCleanup(self.window.close)
        self.window.setAttribute(Qt.WA_DontShowOnScreen, True)

    def dialog(self):
        from studio.rom_patches import RomPatcherDialog
        return RomPatcherDialog(self.window)

    def test_action_is_under_developer_options(self):
        w = self.window
        self.assertEqual(w.rom_patches.text(), "Offline ROM patches")
        row, group = w.menu.sections["Developer Options"]
        self.assertIn(w.rom_patches, [item.defaultAction() for item in group.findChildren(DrawerItem)
                                      if item.child])

    def test_bundle_ships_engine_helper(self):
        from studio.rom_patches import _bundle
        with zipfile.ZipFile(BytesIO(_bundle())) as archive:
            self.assertEqual(archive.namelist(), ["__main__.py"])
            self.assertIn(b"plan_patches", archive.read("__main__.py"))

    def test_invoke_ignores_engine_build_log_before_result(self):
        from studio.rom_patches import invoke
        ssh = MagicMock()
        stdin, stdout, stderr = MagicMock(), MagicMock(), MagicMock()
        stdout.read.return_value = b'building variant\n{"ok": true, "result": {"eligible": true}}\n'
        stdout.channel.recv_exit_status.return_value = 0
        ssh.exec_command.return_value = (stdin, stdout, stderr)
        result = invoke(ssh, {"op": "status", "engine": "nokia-n95-8gb-rm320",
                              "instance": "srm320", "edition": "S60 3rd FP1"})
        self.assertEqual(result, {"eligible": True})
        stdin.write.assert_called_once()
        stdin.channel.shutdown_write.assert_called_once_with()

    def test_applied_display_and_restore_enablement(self):
        dialog = self.dialog()
        dialog._render({
            "eligible": True, "applied": True, "needs_build": False,
            "edition": "S60 3rd FP1", "platform": "s60v3",
            "installserver": INSTALLSERVER_ASSETS["sym92"]["label"], "open4all": OPEN4ALL["name"],
            "patches": [
                {"name": INSTALLSERVER_ASSETS["sym92"]["label"], "state": "Applied", "detail": "5"},
                {"name": OPEN4ALL["name"], "state": "Applied", "detail": "1"},
            ],
        })
        self.assertEqual(dialog.status.text(), "Applied")
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertTrue(dialog.restore_button.isEnabled())
        self.assertEqual(dialog.grid.topLevelItemCount(), 2)
        self.assertEqual(dialog.grid.topLevelItem(0).text(1), "Applied")

    def test_not_applied_and_running_states_disable_changes(self):
        dialog = self.dialog()
        self.assertFalse(hasattr(dialog, "explanation"))
        dialog._render({"eligible": True, "applied": False, "needs_build": False,
                        "edition": "S60 3rd FP2", "platform": "s60v3",
                        "installserver": INSTALLSERVER_ASSETS["sym93_94"]["label"], "open4all": OPEN4ALL["name"]})
        self.assertTrue(dialog.apply_button.isEnabled())
        self.assertFalse(dialog.restore_button.isEnabled())
        self.assertEqual(dialog.grid.topLevelItem(0).text(1), "Ready")
        self.assertEqual(dialog.detail.text(), "")
        self.assertTrue(dialog.detail.isHidden())
        dialog.worker = object()
        dialog._sync_buttons()
        self.assertFalse(dialog.apply_button.isEnabled())
        self.assertFalse(dialog.restore_button.isEnabled())
        dialog.worker = None
        dialog._render({"eligible": False, "applied": False, "needs_build": False,
                        "edition": "S60 2nd", "reason": "Select an S60 3rd Edition or S60 5th Edition profile."})
        self.assertEqual(dialog.status.text(), "Unsupported")
        self.assertFalse(dialog.apply_button.isEnabled())

    def test_platform_matrix_is_explicit(self):
        self.assertEqual(set(EDITION_RULES), {"S60 3rd", "S60 3rd FP1", "S60 3rd FP2", "S60 5th"})
        self.assertEqual({key: rule["platform"] for key, rule in EDITION_RULES.items()}, {
            "S60 3rd": "s60v3", "S60 3rd FP1": "s60v3",
            "S60 3rd FP2": "s60v3", "S60 5th": "s60v5",
        })
        self.assertEqual(INSTALLSERVER_MODELS["nokia-e71-rm346"], "sym92")
        self.assertEqual(INSTALLSERVER_MODELS["nokia-e72-rm530"], "sym93_94")


if __name__ == "__main__":
    import unittest
    unittest.main()
