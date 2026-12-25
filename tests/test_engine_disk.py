"""Engine drive upgrade and preflight tests, independent of user installations."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import machine
from studio import engine_disk as disk
from studio import runner


class EngineDiskTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "work.qcow2").touch()
        self.enterContext(patch.object(machine, "ENGINE_DIRECTORY", self.folder))
        self.host = self.enterContext(patch.object(disk.shutil, "disk_usage"))
        self.host.return_value.free = 40 * disk.GIB
        self.run = self.enterContext(patch.object(disk.subprocess, "run"))
        self.run.return_value.returncode = 0
        self.request = self.folder / "grow-to-gib"

    def image(self, gib):
        self.run.return_value.stdout = json.dumps(
            {"format": "qcow2", "virtual-size": gib * disk.GIB}
        )
        disk.prepareDisk(self.folder, "qemu-img")

    def client(self, free, size=128, capacity=None):
        client = Mock()
        out = Mock()
        out.read.return_value = f"{size * disk.GIB} {free} {(capacity or size) * disk.GIB}".encode()
        out.channel.recv_exit_status.return_value = 0
        client.exec_command.return_value = (Mock(), out, Mock())
        return client

    def testUpgradesOldAndPreviousReleaseDisksOnly(self):
        for size in (38, 64, 128, 160):
            with self.subTest(size=size):
                self.run.reset_mock()
                self.image(size)
                if size < 128:
                    self.assertEqual(self.run.call_count, 2)
                else:
                    self.assertEqual(self.run.call_count, 1)
                if size < 128:
                    self.assertEqual(
                        self.run.call_args.args[0],
                        ["qemu-img", "resize", "-f", "qcow2", "work.qcow2", "128G"],
                    )
                    self.assertEqual(self.run.call_args.kwargs["cwd"], self.folder)

    def testLiveEngineIsNeverResized(self):
        with (
            patch.object(machine.socket, "socket") as sock,
            patch.object(machine, "launch") as launch,
        ):
            sock.return_value.__enter__.return_value.connect_ex.return_value = 0
            machine.startEngine()
        self.run.assert_not_called()
        launch.assert_not_called()

    def testFullGuestBlocksFirstUploadAndSchedulesGrowth(self):
        client = self.client(0, 38)
        with patch.object(runner, "_connect", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "reopen"):
                runner.connect()
        client.close.assert_called_once()
        client.open_sftp.assert_not_called()
        self.image(38)
        self.assertEqual(self.run.call_args.args[0][-1], "128G")
        self.assertFalse(self.request.exists())

    def testSchedulesOneIncrementAndAccountsForPendingUpload(self):
        client = self.client(9 * disk.GIB)
        disk.verifySpace(client, self.folder)
        self.assertFalse(self.request.exists())
        for _ in range(2):
            disk.verifySpace(client, self.folder, required=2 * disk.GIB)
            self.assertEqual(self.request.read_text(), "160")
        self.image(128)
        self.assertEqual(self.run.call_args.args[0][-1], "160G")
        self.assertFalse(self.request.exists())

    def testFailedResizePreservesRequestAndStopsBeforeLaunch(self):
        self.request.write_text("160")
        self.run.side_effect = [
            Mock(
                returncode=0, stdout=json.dumps({"format": "qcow2", "virtual-size": 128 * disk.GIB})
            ),
            Mock(returncode=1, stderr=b"locked"),
        ]
        with (
            patch.object(machine.socket, "socket") as sock,
            patch.object(machine, "launch") as launch,
        ):
            sock.return_value.__enter__.return_value.connect_ex.return_value = 1
            with self.assertRaisesRegex(RuntimeError, "locked"):
                machine.startEngine()
        launch.assert_not_called()
        self.assertEqual(self.request.read_text(), "160")

    def testIncompleteFilesystemGrowth(self):
        with self.assertRaisesRegex(RuntimeError, "filesystem"):
            disk.verifySpace(self.client(0, capacity=38), self.folder)

    def testHostSpaceIsCheckedSeparately(self):
        self.host.return_value.free = disk.GIB
        client = self.client(85 * disk.GIB)
        with self.assertRaisesRegex(RuntimeError, "host drive"):
            disk.verifySpace(client, self.folder, required=22358)
        client.exec_command.assert_not_called()
        self.assertFalse(self.request.exists())
