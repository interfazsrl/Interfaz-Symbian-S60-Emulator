from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock

from guest.hinge93 import Hinge


class N93InputTests(TestCase):
    def setUp(self):
        self.client = Mock()
        self.hinge = Hinge(self.client)

    def events(self):
        return [
            (event.args[0]["keys"][0], event.args[0]["down"])
            for event in self.client.call.call_args_list
        ]

    def press(self, code):
        self.hinge.key(code, True)
        self.hinge.key(code, False)

    def testSetupAndHeldKeys(self):
        self.hinge.observe(b"SYBPROP: Telephone sets 101f8766/41 = 213")
        self.press("down")
        self.hinge.key("up", True)
        self.hinge.observe(b"SYBPROP: Startup sets 101f8766/41 = 212")
        self.hinge.key("up", False)
        self.press("up")
        self.assertEqual(
            self.events(),
            [(key, down) for key in ("down", "up", "right") for down in (True, False)],
        )

    def testDirectionsInAllThreePositions(self):
        self.hinge.observe(b"SYBPROP: SysAp sets 101f8766/41 = 203")
        for mode in ("f14", "f13", "f17", "f14"):
            with self.subTest(mode=mode):
                self.client.reset_mock()
                for key in (mode, "up", "right", "down", "left", "f6", "f5", "f7"):
                    self.press(key)
                expected = (mode, "right", "down", "left", "up", "f6", "f5", "f7")
                self.assertEqual(
                    self.events(), [(key, down) for key in expected for down in (True, False)]
                )

    def testRestoreRequestedPoseAfterSetupWithoutInstaller(self):
        for mode in Hinge.states:
            with self.subTest(mode=mode), TemporaryDirectory() as folder:
                self.hinge = Hinge(self.client)
                self.press(mode)
                self.client.reset_mock()
                path = Path(folder) / "serial.log"
                path.write_bytes(
                    b"0 SYBPROP: Startup sets 101f8766/41 = 212\n"
                    b"1 SYBPROP: akncapserver sets 101f8773/8 = 2\n"
                    b"2 SYBPROP: akncapserver sets 101f8773/8 = %d\n"
                    b"3 SYBPROP: SysAp sets 101f8766/41 = 203\n"
                    b"4 SYBPROP: akncapserver sets 101f8773/8 = 2\n" % Hinge.states[mode]
                )
                self.hinge.monitor(path, Event())
                if mode == "f17":
                    self.assertEqual(self.events(), [])
                else:
                    self.assertEqual(self.events(), [(mode, True), (mode, False)])
