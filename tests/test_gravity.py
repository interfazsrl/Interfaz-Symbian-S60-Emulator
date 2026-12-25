"""Accelerometer coordinates and transport, using only simulated phone replies."""

import math
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from studio_gravity import MODELS, N95, Gravity, acceleration, n95Layout, n95Sample, vector


class GravityTests(TestCase):
    def testDeviceAxes(self):
        for angle, expected in (
            (0, (0, 1000, 0)),
            (90, (-1000, 0, 0)),
            (180, (0, -1000, 0)),
            (270, (1000, 0, 0)),
        ):
            self.assertEqual(acceleration({}, angle), expected)
            self.assertEqual(vector(angle, 90), (0, 0, 1000))
            self.assertEqual(vector(angle, -90), (0, 0, -1000))
        for angle in range(0, 360, 7):
            for tilt in range(-90, 91, 4):
                self.assertAlmostEqual(math.hypot(*vector(angle, tilt)), 1000, delta=1)
        self.assertEqual(n95Sample(vector(270, 0)), bytes((202, 0, 0)))
        self.assertEqual(n95Sample(vector(0, 0)), bytes((0, 54, 0)))
        self.assertEqual(n95Sample(vector(180, 90)), bytes((0, 0, 202)))

    def testManualAutoAndOff(self):
        settings = dict(accelerometer="manual", angle=35, tilt=-40)
        self.assertEqual(acceleration(settings, 90), (-439, 628, -643))
        for invalid in [dict(angle=True), dict(tilt=91), dict(angle=360), dict(tilt=None)]:
            self.assertEqual(acceleration(dict(settings, **invalid), 90), (-1000, 0, 0))
        self.assertEqual(acceleration(dict(settings, accelerometer="off"), 90), (0, 0, 0))

    def testDevicePathAndReadback(self):
        for model in MODELS - N95:
            client = Mock()
            client.call.side_effect = [dict(ok=True), {"ok": True, "return": "-439,628,-643"}]
            worker = Gravity(client, model, threading.Event(), Mock())
            for _ in range(2):
                self.assertTrue(worker.apply((-439, 628, -643)))
            calls = [clientCall.args[0] for clientCall in client.call.call_args_list]
            self.assertEqual([commandData["cmd"] for commandData in calls], ["qom-set", "qom-get"])
            self.assertEqual(
                calls[0]["args"],
                dict(path="/machine/sensor", property="accel", value="-439,628,-643"),
            )

    def testN95WaitsForBootAndUsesNativeSensorWithoutKeys(self):
        for model in N95:
            client = Mock()
            client.call.side_effect = [
                dict(ok=True),
                {"ok": True, "return": "1000,0,0"},
                dict(state="booting", agent=True),
                dict(state="idle", agent=True),
            ]
            worker = Gravity(client, model + "@35.0.002", threading.Event(), Mock())
            with (
                patch("studio_probe.deployGravity", return_value="sensor") as deploy,
                patch(
                    "studio_live.agent",
                    side_effect=[dict(pid=1), dict(bytes=chr(202) + chr(0) * 2)],
                ) as agent,
            ):
                self.assertFalse(worker.apply((1000, 0, 0)))
                deploy.assert_not_called()
                self.assertTrue(worker.apply((1000, 0, 0)))
                deploy.assert_called_once_with(client)
                self.assertEqual(agent.call_args_list[0].kwargs["raw"], "0000ca")
                self.assertEqual(agent.call_args.args[2], ["e0a70224", "0"])
                self.assertEqual(
                    [clientCall.args[0]["op"] for clientCall in client.call.call_args_list],
                    ["qmp", "qmp", "status", "status"],
                )

    def testSlideOverrideOnlyRepairedForStableAutomaticLayout(self):
        for model in N95:
            for angle, landscape, key in [
                (270, False, "f13"),
                (271, False, "f13"),
                (90, False, "f13"),
                (0, True, "f14"),
            ]:
                with self.subTest(model=model, angle=angle):
                    worker = Gravity(Mock(), model, threading.Event(), Mock())
                    worker.landscape = landscape
                    worker.changed.wait = Mock(return_value=False)
                    worker._automatic = Mock(return_value=True)
                    worker.reconcile(vector(angle, 3))
                    self.assertEqual(
                        [clientCall.args[0] for clientCall in worker.client.call.call_args_list],
                        [dict(op="keyev", keys=[key], down=down) for down in (True, False)],
                    )
                    worker.client.reset_mock()
                    worker._automatic.return_value = False
                    worker.reconcile(vector(angle, 3))
                    worker._automatic.reset_mock()
                    worker.landscape = not landscape
                    worker.reconcile(vector(angle, 3))
                    worker.landscape = None
                    worker.reconcile(vector(angle, 3))
                    worker.landscape = landscape
                    worker.changed.wait.return_value = True
                    worker.reconcile(vector(angle, 3))
                    worker._automatic.assert_not_called()
                    worker.client.call.assert_not_called()
        for xyz in [(0, 0, 0), vector(270, 75), vector(45, 0)]:
            self.assertIsNone(n95Layout(xyz))

    def testNativeSettingReadbackIgnoresStaleAutomaticReply(self):
        worker = Gravity(Mock(), "nokia-n95-8gb-rm320", threading.Event(), Mock())
        worker.remote = "sensor"
        stale = bytes([21, 0, 0, 0, 1]).decode("latin-1")
        byteOffset = bytes([22, 0, 0, 0, 0]).decode("latin-1")
        with patch(
            "studio_live.agent",
            side_effect=[dict(pid="0x16"), dict(bytes=stale), dict(bytes=byteOffset)],
        ) as agent:
            self.assertFalse(worker._automatic())
            self.assertEqual(agent.call_count, 3)
            self.assertEqual(agent.call_args.args[2], ["e0a70224", "1"])

    def testSlideAndAutomaticConfirmationRecheckUnchangedPose(self):
        worker = Gravity(Mock(), "nokia-n95-8gb-rm320", threading.Event(), Mock())
        worker.keyReleased("f6")
        self.assertFalse(worker.changed.is_set())
        worker.keyReleased("f14")
        self.assertTrue(worker.changed.is_set())
        worker.changed.clear()
        worker.autoDisabled = True
        worker.keyReleased("down")
        self.assertFalse(worker.changed.is_set())
        worker.keyReleased("f6")
        self.assertTrue(worker.changed.is_set())
        other = Gravity(Mock(), "nokia-808-rm807", threading.Event(), Mock())
        other.keyReleased("f13")
        self.assertFalse(other.changed.is_set())

    def testSupersededChangeRestoresTheOriginalHardwareVector(self):
        worker = Gravity(Mock(), "nokia-n95-rm159", threading.Event(), Mock())
        worker.client.call.return_value = dict(state="idle", agent=True)
        worker._qom = Mock(side_effect=[None, "1000,0,0", None, "0,1000,0"])
        worker._publish = Mock(side_effect=[False, True])
        worker.applied = worker.hardware = (0, 1000, 0)
        self.assertFalse(worker.apply((1000, 0, 0)))
        self.assertTrue(worker.apply((0, 1000, 0)))
        self.assertEqual(worker.hardware, (0, 1000, 0))
        self.assertEqual(worker._publish.call_count, 2)

    def testFailedReadbackDoesNotCacheSuccess(self):
        client = Mock()
        client.call.side_effect = [
            dict(ok=True),
            {"ok": True, "return": "0,1000,0"},
            dict(ok=True),
            {"ok": True, "return": "0,0,0"},
        ]
        worker = Gravity(client, "nokia-808-rm807", threading.Event(), Mock())
        with self.assertRaises(RuntimeError):
            worker.apply((0, 0, 0))
        self.assertTrue(worker.apply((0, 0, 0)))
        self.assertEqual(client.call.call_count, 4)

    def testFirstQmpRequestCanPrecedeSensorRegistration(self):
        done = threading.Event()
        client = Mock()
        ready = threading.Event()

        def request(data, timeout):
            if client.call.call_count == 1:
                return {"ok": False}
            if data["cmd"] == "qom-get":
                ready.set()
            return {"ok": True, "return": "-1000,0,0"}

        client.call.side_effect = request
        worker = Gravity(client, "nokia-808-rm807", done, Mock())
        worker.configure(dict(accelerometer="manual", angle=90, tilt=0))
        worker.start()
        try:
            self.assertTrue(ready.wait(3))
        finally:
            done.set()
            worker.changed.set()
            worker.join(1)
        worker.notify.assert_not_called()
        self.assertEqual(worker.applied, (-1000, 0, 0))

    def testWorkerStopsDuringBootAndIgnoresInvalidTurns(self):
        done = threading.Event()
        client = Mock()
        started = threading.Event()

        def request(data, timeout):
            if data["op"] == "status":
                started.set()
                return {"state": "booting"}
            return {"ok": True, "return": "1000,0,0"}

        client.call.side_effect = request
        worker = Gravity(client, "nokia-n95-8gb-rm320", done, Mock())
        worker.turn(270)
        for bad in (90.0, False, "0", 360):
            worker.turn(bad)
        self.assertEqual(worker.pose, 270)
        worker.start()
        self.assertTrue(started.wait(1))
        done.set()
        worker.changed.set()
        worker.join(1)
        self.assertFalse(worker.is_alive())
        worker.notify.assert_not_called()
