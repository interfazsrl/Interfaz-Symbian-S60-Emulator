"""Key IDs stay portable across phone skins and Qembian boards."""

from dataclasses import replace
from string import ascii_lowercase, digits
from unittest import TestCase

from studio.devices import PHONES
from studio.keymap import GROUPS, KEYS, qcode, supported

MODEL = {phone.code: phone for phone in PHONES}


class TestPhoneKeys(TestCase):
    def testExistingIdsStillLoadAndEachActionHasOneGroup(self):
        old = {
            "display",
            "up",
            "down",
            "left",
            "right",
            "backspace",
            "multimedia",
            "gallery",
            "play",
            "stop",
            "prev",
            "next",
            "spc",
            "shift",
            "ret",
            *ascii_lowercase,
            *digits,
            *(f"f{functionNumber}" for functionNumber in [*range(2, 13), 15, 16]),
        }
        self.assertTrue(old <= KEYS.keys())
        allIds = [keyCode for group in GROUPS.values() for keyCode in group]
        self.assertEqual(len(allIds), len(set(allIds)))
        self.assertEqual(allIds, list(KEYS))
        self.assertTrue(all(KEYS.values()))
        for phone in PHONES:
            self.assertTrue(supported(phone, "display"))
            self.assertIsNone(qcode(phone, "display"))
            self.assertFalse(supported(phone, "bogus"))

    def testN95AndN958gb(self):
        mapping = {
            "prev": "audioprev",
            "play": "audioplay",
            "stop": "audiostop",
            "next": "audionext",
            "multimedia": "f20",
            "gallery": "f21",
            "media-open": "f13",
            "media-close": "f14",
            "f15": "f15",
            "f16": "f16",
            "f11": "f11",
            "f12": "f12",
            "app7": "f17",
            "app8": "f19",
            "variant-b": "f23",
            "variant-c": "f24",
            "f4": "f4",
        }
        for code in ("RM-320", "RM-159"):
            with self.subTest(model=code):
                phoneModel = MODEL[code]
                self.assertEqual(
                    {keyCode: qcode(phoneModel, keyCode) for keyCode in mapping}, mapping
                )
                self.assertFalse(supported(phoneModel, "lock"))
                self.assertFalse(supported(phoneModel, "edit"))

    def testCameraAndLockAreModelSpecific(self):
        self.assertEqual(qcode(MODEL["RM-807"], "f16"), "f14")
        self.assertEqual(qcode(MODEL["RM-807"], "lock"), "f13")
        self.assertFalse(supported(MODEL["RM-807"], "media-close"))
        self.assertEqual(qcode(MODEL["RM-356"], "f15"), "f15")
        self.assertFalse(supported(MODEL["RM-356"], "f16"))
        self.assertEqual(qcode(MODEL["RM-132"], "edit"), "f1")

    def testLegacyQcodes(self):
        for code in ("NHL-10", "RM-84", "NEM-4", "RH-29"):
            phoneModel = MODEL[code]
            self.assertEqual(
                [qcode(phoneModel, keyCode) for keyCode in ("f5", "f6", "f7", "f8", "f9")],
                ["f1", "ret", "f2", "f5", "kp_multiply"],
            )
        self.assertEqual(qcode(MODEL["RM-84"], "f16"), "f10")
        self.assertEqual(qcode(MODEL["RM-84"], "f10"), "f8")
        self.assertEqual(qcode(MODEL["RM-84"], "edit"), "f6")
        self.assertEqual(qcode(MODEL["NEM-4"], "music"), "f7")
        self.assertEqual(qcode(MODEL["NEM-4"], "radio"), "f6")
        self.assertFalse(supported(MODEL["RH-29"], "music"))
        self.assertEqual(qcode(MODEL["NHL-10"], "edit"), "shift")

    def test3250KeypadAndMediaViews(self):
        mapping = {
            "f8": "f8",
            "f6": "f6",
            "f15": "f15",
            "f16": "f16",
            "prev": "audioprev",
            "play": "audioplay",
            "stop": "audiostop",
            "next": "audionext",
        }
        self.assertEqual({keyCode: qcode(MODEL["RM-38"], keyCode) for keyCode in mapping}, mapping)

    def testN93OpenAndFlipControls(self):
        phoneModel = MODEL["RM-55"]
        for key in (
            "f5",
            "f6",
            "f7",
            "f8",
            "f15",
            "f16",
            "f11",
            "f12",
            "backspace",
            "up",
            "down",
            "left",
            "right",
            *digits,
        ):
            self.assertTrue(supported(phoneModel, key), key)
        self.assertEqual(qcode(phoneModel, "display-left"), qcode(phoneModel, "f5"))
        self.assertEqual(qcode(phoneModel, "display-right"), qcode(phoneModel, "f7"))
        self.assertEqual(qcode(phoneModel, "zoom-in"), "f19")
        self.assertEqual(qcode(phoneModel, "zoom-out"), "f22")
        self.assertEqual(qcode(phoneModel, "camera-mode"), "f23")
        self.assertEqual(qcode(phoneModel, "flash"), "f24")
        self.assertEqual(qcode(phoneModel, "edit"), "f1")
        self.assertEqual(qcode(phoneModel, "multimedia"), "f20")

    def testDevicesWithoutABoardCanStoreLabelsButEmitNoCodes(self):
        withoutBoard = replace(MODEL["RM-55"], engine="")
        for action in KEYS:
            self.assertIsNone(qcode(withoutBoard, action))
