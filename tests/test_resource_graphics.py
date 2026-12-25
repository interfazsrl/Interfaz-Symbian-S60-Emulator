"""Verify display limits and live rendering choices without a guest or ROM."""

import threading
from unittest import TestCase
from unittest.mock import Mock

from studio_graphics import N95_8GB, PUREVIEW, LiveGraphics, intervals, renderer, settings


class TestRendering(TestCase):
    def testOnlyTheSyglBoardCanSelectSoftwareOrHost(self):
        for suffix in ("", "@35.0.001-ifz-012345abcdef"):
            for mode in ("auto", "host", "soft", "unknown", None):
                with self.subTest(suffix=suffix, mode=mode):
                    if mode == "soft":
                        self.assertEqual(renderer(N95_8GB + suffix, mode), "soft")
                    else:
                        self.assertEqual(renderer(N95_8GB + suffix, mode), "host")
                    self.assertEqual(renderer(PUREVIEW + suffix, mode), "host")
                    for board in (
                        "nokia-n95-rm159",
                        "nokia-n93-rm55",
                        "nokia-5800-rm356",
                        "nokia6600",
                    ):
                        self.assertEqual(renderer(board + suffix, mode), "soft")

    def testAdaptivePeriodsRespectTheCapEvenWhenIdle(self):
        for legacy, default in ((True, (20, 65)), (False, (16, 33))):
            for invalid in (0, None, False, 9, 61, 25.5, "20", {}):
                self.assertEqual(intervals(legacy, invalid), default)
            for fps in range(10, 61):
                active, idle = intervals(legacy, fps)
                self.assertLessEqual(1000 / active, fps)
                self.assertGreaterEqual(idle, active)
            self.assertEqual(intervals(legacy, 10), (100, 100))
        self.assertEqual(intervals(True, 25), (40, 65))
        self.assertEqual(intervals(False, 30), (34, 34))
        self.assertEqual(intervals(False, 60), (17, 33))

    def testBadLaunchOptionsDoNotBreakStartup(self):
        for raw in ("", "{", "[]", "0", "null", None):
            self.assertEqual(settings(raw), {})
        self.assertEqual(settings('{"fps":30}'), {"fps": 30})


class TestLiveGraphics(TestCase):
    def setUp(self):
        self.client = Mock()
        self.done = threading.Event()
        self.notify = Mock()
        self.worker = LiveGraphics(self.client, self.done, self.notify)
        self.addCleanup(self.closeWorker)

    def closeWorker(self):
        self.done.set()
        self.worker.changed.set()
        self.worker.join(2)
        self.assertFalse(self.worker.is_alive())

    def test808LiveChangesAreCheckedAndDoNotBlockInput(self):
        entered, release, restored = threading.Event(), threading.Event(), threading.Event()
        actual = {"msaa": 4, "filter": "auto"}
        writes = []

        def qmp(request, timeout):
            args = request["args"]
            if request["cmd"] == "qom-set":
                entered.set()
                release.wait(2)
                actual[args["property"]] = args["value"]
                writes.append((args["property"], args["value"]))
            elif len(writes) == 4:
                restored.set()
            return {"ok": True, "return": actual[args["property"]]}

        self.client.call.side_effect = qmp
        self.worker.start()
        self.worker.configure({"msaa": 4, "filter": "auto"})
        self.worker.configure({"msaa": 16, "filter": "invalid", "compose": "guest"})
        self.worker.configure({"msaa": 0, "filter": "linear"})
        self.assertTrue(entered.wait(2))
        self.worker.configure({"msaa": 2, "filter": "nearest"})
        self.worker.configure({"msaa": 4, "filter": "auto"})
        release.set()
        self.assertTrue(restored.wait(2))
        self.assertEqual(
            writes, [("msaa", 0), ("filter", "linear"), ("msaa", 4), ("filter", "auto")]
        )
        for (request, timeout), _ in self.client.call.call_args_list:
            self.assertEqual(request["op"], "qmp")
            self.assertEqual(request["args"]["path"], "/machine/gl")
            self.assertEqual(timeout, 2)
        self.notify.assert_not_called()

    def testRejectedAndUnconfirmedChangesReportErrors(self):
        failed = threading.Event()
        self.client.call.side_effect = [{"ok": False}, {"ok": True}, {"ok": True, "return": "auto"}]

        def signalSecondNotification(*args):
            if self.notify.call_count == 2:
                return failed.set()
            else:
                return None

        self.notify.side_effect = signalSecondNotification
        self.worker.start()
        self.worker.configure({"msaa": 2, "filter": "nearest"})
        self.assertTrue(failed.wait(2))
        self.assertEqual(
            [notificationCall.args[0] for notificationCall in self.notify.call_args_list],
            ["resource-message"] * 2,
        )
        self.assertTrue(self.worker.is_alive())
