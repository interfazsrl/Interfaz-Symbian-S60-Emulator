"""Key IDs stay portable across phone skins and Qembian boards."""
from dataclasses import replace
from string import ascii_lowercase, digits
from unittest import TestCase

from studio.devices import PHONES
from studio.keymap import GROUPS, KEYS, qcode, supported


MODEL = {phone.code: phone for phone in PHONES}


class TestPhoneKeys(TestCase):
    def test_existing_ids_still_load_and_each_action_has_one_group(self):
        old = {
            'display', 'up', 'down', 'left', 'right', 'backspace', 'multimedia',
            'gallery', 'play', 'stop', 'prev', 'next', 'spc', 'shift', 'ret',
            *ascii_lowercase, *digits, *(f'f{i}' for i in [*range(2, 13), 15, 16]),
        }
        self.assertTrue(old <= KEYS.keys())
        all_ids = [k for group in GROUPS.values() for k in group]
        self.assertEqual(len(all_ids), len(set(all_ids)))
        self.assertEqual(all_ids, list(KEYS))
        self.assertTrue(all(KEYS.values()))
        for phone in PHONES:
            self.assertTrue(supported(phone, 'display'))
            self.assertIsNone(qcode(phone, 'display'))
            self.assertFalse(supported(phone, 'bogus'))

    def test_n95_and_n95_8gb(self):
        mapping = {
            'prev': 'audioprev', 'play': 'audioplay', 'stop': 'audiostop',
            'next': 'audionext', 'multimedia': 'f20', 'gallery': 'f21',
            'media-open': 'f13', 'media-close': 'f14', 'f15': 'f15', 'f16': 'f16',
            'f11': 'f11', 'f12': 'f12', 'app7': 'f17', 'app8': 'f19',
            'variant-b': 'f23', 'variant-c': 'f24', 'f4': 'f4',
        }
        for code in ('RM-320', 'RM-159'):
            with self.subTest(model=code):
                m = MODEL[code]
                self.assertEqual({k: qcode(m, k) for k in mapping}, mapping)
                self.assertFalse(supported(m, 'lock'))
                self.assertFalse(supported(m, 'edit'))

    def test_camera_and_lock_are_model_specific(self):
        self.assertEqual(qcode(MODEL['RM-807'], 'f16'), 'f14')
        self.assertEqual(qcode(MODEL['RM-807'], 'lock'), 'f13')
        self.assertFalse(supported(MODEL['RM-807'], 'media-close'))
        self.assertEqual(qcode(MODEL['RM-356'], 'f15'), 'f15')
        self.assertFalse(supported(MODEL['RM-356'], 'f16'))
        self.assertEqual(qcode(MODEL['RM-132'], 'edit'), 'f1')

    def test_legacy_qcodes(self):
        for code in ('NHL-10', 'RM-84', 'NEM-4', 'RH-29'):
            m = MODEL[code]
            self.assertEqual([qcode(m, k) for k in ('f5', 'f6', 'f7', 'f8', 'f9')],
                             ['f1', 'ret', 'f2', 'f5', 'kp_multiply'])
        self.assertEqual(qcode(MODEL['RM-84'], 'f16'), 'f10')
        self.assertEqual(qcode(MODEL['RM-84'], 'f10'), 'f8')
        self.assertEqual(qcode(MODEL['RM-84'], 'edit'), 'f6')
        self.assertEqual(qcode(MODEL['NEM-4'], 'music'), 'f7')
        self.assertEqual(qcode(MODEL['NEM-4'], 'radio'), 'f6')
        self.assertFalse(supported(MODEL['RH-29'], 'music'))
        self.assertEqual(qcode(MODEL['NHL-10'], 'edit'), 'shift')

    def test_3250_keypad_and_media_views(self):
        mapping = {
            'f8': 'f8', 'f6': 'f6', 'f15': 'f15', 'f16': 'f16',
            'prev': 'audioprev', 'play': 'audioplay', 'stop': 'audiostop', 'next': 'audionext',
        }
        self.assertEqual({k: qcode(MODEL['RM-38'], k) for k in mapping}, mapping)

    def test_n93_open_and_flip_controls(self):
        m = MODEL['RM-55']
        for key in ('f5', 'f6', 'f7', 'f8', 'f15', 'f16', 'f11', 'f12', 'backspace',
                    'up', 'down', 'left', 'right', *digits):
            self.assertTrue(supported(m, key), key)
        self.assertEqual(qcode(m, 'display-left'), qcode(m, 'f5'))
        self.assertEqual(qcode(m, 'display-right'), qcode(m, 'f7'))
        self.assertEqual(qcode(m, 'zoom-in'), 'f19')
        self.assertEqual(qcode(m, 'zoom-out'), 'f22')
        self.assertEqual(qcode(m, 'camera-mode'), 'f23')
        self.assertEqual(qcode(m, 'flash'), 'f24')
        self.assertEqual(qcode(m, 'edit'), 'f1')
        self.assertEqual(qcode(m, 'multimedia'), 'f20')

    def test_devices_without_a_board_can_store_labels_but_emit_no_codes(self):
        without_board = replace(MODEL['RM-55'], engine='')
        for action in KEYS:
            self.assertIsNone(qcode(without_board, action))
