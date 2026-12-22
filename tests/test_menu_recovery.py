"""Use a temporary instance and simulated mcopy, with no phone or VM."""

from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import patch

from studio_menu import repair_menu


MODEL = "nokia-n95-8gb-rm320"
CONFIG = f'model = "{MODEL}"\nfirmware = "35.0.001"\n'
FAULT = (b"Exc 1 FAR=00000040 FSR=00000005\r\nR12=00000000 R15=80012b44\r\n"
         b"Thread menu2.exe::menu2 KERN-EXEC 3\r\n")
HEADER = bytes.fromhex("3700001000000000e92b2010856977cc140000000147881f10d24c1f10")
ON = HEADER + bytes(range(247)) * 2 + bytes.fromhex("0d000000 00000001 00 01000000 00000000")
OFF = ON[:532] + b"\x00" + ON[533:]


class MenuRecovery(TestCase):
    def setUp(self):
        self.side = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.side / "instance.toml"
        self.config.write_text(CONFIG, encoding="utf-8")
        self.log = self.side / "serial.log"
        self.log.write_bytes(FAULT)
        self.drive = self.side / "drives/nvmemory.img"
        self.drive.parent.mkdir()
        self.drive.touch()
        self.recovery = self.side / "recovery"
        self.data = ON
        self.writes = []
        self.run = self.enterContext(patch("studio_menu.subprocess.run", side_effect=self.mcopy))

    def mcopy(self, command, **options):
        self.assertTrue(options["check"])
        target = "::/private/10202be9/persists/101f8847.cre"
        if "-o" in command:
            self.assertEqual(command, ["mcopy", "-o", "-i", self.drive, command[-2], target])
            self.assertIn(ON, [path.read_bytes() for path in self.recovery.iterdir()])
            self.data = Path(command[-2]).read_bytes()
            self.writes.append(self.data)
        else:
            self.assertEqual(command, ["mcopy", "-i", self.drive, target, command[-1]])
            path = Path(command[-1])
            self.assertFalse(path.exists())
            path.write_bytes(self.data)

    def test_repairs_once_and_retains_unique_backups(self):
        self.log.write_bytes(b"\xff" * 65500 + FAULT.upper())
        self.assertTrue(repair_menu(self.side, MODEL))
        self.assertEqual(self.data, OFF)
        self.assertEqual(self.run.call_count, 3)
        self.assertFalse(repair_menu(self.side, MODEL))
        self.assertEqual(self.writes, [OFF])
        self.data = ON
        self.assertTrue(repair_menu(self.side, MODEL))
        self.assertEqual([path.read_bytes() for path in self.recovery.iterdir()], [ON, ON])

    def test_wrong_profile_firmware_or_missing_inputs(self):
        self.assertFalse(repair_menu(self.side, "other"))
        for config in ("", "bad TOML", CONFIG.replace(MODEL, "other"),
                       CONFIG.replace("35.0.001", "35.0.002")):
            self.config.write_text(config, encoding="utf-8")
            self.assertFalse(repair_menu(self.side, MODEL))
        self.config.unlink()
        self.assertFalse(repair_menu(self.side, MODEL))
        self.config.write_text(CONFIG, encoding="utf-8")
        self.log.unlink()
        self.assertFalse(repair_menu(self.side, MODEL))
        self.log.write_bytes(FAULT)
        self.drive.unlink()
        self.assertFalse(repair_menu(self.side, MODEL))
        self.run.assert_not_called()
        self.assertFalse(self.recovery.exists())

    def test_requires_a_single_matching_fault_in_order(self):
        for log in (b"", FAULT.replace(b"40", b"41"), FAULT.replace(b"b44", b"b45"),
                    FAULT.replace(b"menu2", b"menu3"), b"\n".join(FAULT.splitlines()[::-1]),
                    FAULT.replace(b"Thread", b"x" * 3000 + b" Thread")):
            self.log.write_bytes(log)
            self.assertFalse(repair_menu(self.side, MODEL))
        self.run.assert_not_called()

    def test_unknown_or_missing_repository_is_untouched(self):
        for data in (ON[:-1], ON + b"\0", OFF, b"\0" * len(ON)):
            self.data = data
            self.assertFalse(repair_menu(self.side, MODEL))
        for index in (0, len(HEADER) - 1, 523, 527, 531, 532, 535, 539):
            unknown = bytearray(ON)
            unknown[index] ^= 2
            self.data = bytes(unknown)
            self.assertFalse(repair_menu(self.side, MODEL))
        self.run.side_effect = subprocess.CalledProcessError(1, "mcopy")
        self.assertFalse(repair_menu(self.side, MODEL))
        self.assertFalse(self.recovery.exists())
        self.assertEqual(self.writes, [])

    def test_partial_write_or_corrupt_readback_rolls_back(self):
        for fail_write in (True, False):
            self.writes = []
            self.run.reset_mock()

            def partial(command, **options):
                self.mcopy(command, **options)
                if self.run.call_count == 2:
                    self.data = self.data[:100]
                    if fail_write:
                        raise subprocess.CalledProcessError(1, command)

            self.run.side_effect = partial
            self.assertFalse(repair_menu(self.side, MODEL))
            self.assertEqual(self.writes, [OFF, ON])
            self.assertEqual(self.data, ON)
            self.assertEqual(self.run.call_count, 4 if fail_write else 5)

    def test_unverified_rollback_reports_backup(self):
        def damaged(command, **options):
            self.mcopy(command, **options)
            if "-o" in command:
                self.data = b""

        self.run.side_effect = damaged
        with self.assertRaises(RuntimeError) as error:
            repair_menu(self.side, MODEL)
        backup, = self.recovery.iterdir()
        self.assertIn(str(backup), str(error.exception))
        self.assertEqual(backup.read_bytes(), ON)
