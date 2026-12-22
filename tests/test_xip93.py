"""N93 synthetic compressed core and separate language extension, no firmware required."""
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import zlib
from guest import build93
from studio.devices import PHONES
from studio.variants import variant_id

TOOLS = Path(__file__).resolve().parents[1] / 'vendor/qembian/tools'
with patch.object(sys, 'path', [str(TOOLS), *sys.path]):
    import rofs
    from guest.xip93 import extract

B2 = b'\xb2' + bytes(4)


def block(payload, address=0, name=None):
    head = bytes(20) + name.ljust(12, b'\0') + bytes(5) if name else bytes(6)
    head += struct.pack('>II', len(payload), address)
    marker = b'\x5d\x01\x27' if name else b'\x54\x01\x17'
    return marker + bytes([len(head)]) + head + b'\0' + payload


def filesystem(version, base=0, model='RM-55'):
    text = f'V {version}\n17-08-06\n{model}\n'.encode('utf-16le')
    entry = dict(uids=bytes(16), attx=255, att=1, name='langsw.txt' if base else 'sw.txt',
                 addr=base + 512, size=len(text))
    node = dict(files=[entry], dirs=[])
    for name in ['Versions', 'Resource']:
        node['entry'] = dict(uids=bytes(16), attx=255, att=16, name=name)
        node = dict(files=[], dirs=[node])
    tree, _, _ = rofs.serialize_tree(node, base + 48)
    data = bytearray(512) + text
    data[:4] = b'ROFx' if base else b'ROFS'
    data[4] = 48
    struct.pack_into('<I', data, 8, base + 48)
    struct.pack_into('<III', data, 36, len(data), 0, 0x2900000)
    data[48:48 + len(tree)] = tree
    return data


class N93ExtractTests(TestCase):
    def test_guest_validates_active_variant_and_detects_changes(self):
        phone = next(p for p in PHONES if p.code == 'RM-55')
        pairs = [(p, p.name) for p in self.paths.values()]
        profile = '11.0.034-ifz-' + variant_id(phone, '11.0.034', pairs)
        names = {role: path.name for role, path in self.paths.items()}
        folder = self.paths['core'].parent
        self.assertEqual(build93._inputs(folder, names, profile), (self.paths, '11.0.034'))
        for bad in (dict(names, core='../file'), dict(names, rofs2=names['core']),
                    dict(names, extra='unknown'), {'core':names['core']}):
            with self.assertRaises(ValueError):
                build93._inputs(folder, bad, profile)
        self.paths['core'].write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            build93._inputs(folder, names, profile)

    def test_n93_display_has_an_independent_cover_driver(self):
        source = (TOOLS.parent / 'src/standins/d_display/d_display.cpp').read_text(encoding='utf-8')
        result = build93._display_source(source)
        self.assertIn('iScreen == 1 ? &CoverRotation : &Rotation', result)
        self.assertIn('CoverRotation = orientation;', result)
        self.assertEqual(result.count('SetFbOrientation();'), source.count('SetFbOrientation();'))
        with self.assertRaises(ValueError):
            build93._display_source(result)

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.out = root / 'out'
        self.paths = {'core': root / 'RM55PE110034.C0', 'rofs2': root / 'RM55PE110034.V01'}
        self.flat = bytearray(4096)
        struct.pack_into('<III', self.flat, 140, 0x80000000, 0xc00000, 0x80000200)
        struct.pack_into('<III', self.flat, 512, 1, 0, 0x80000300)
        struct.pack_into('<II', self.flat, 240, 4096, 4096)
        self.primary = filesystem('11.0.034')
        self.lang = filesystem('11.0.034', 0x2900000)
        header = bytearray(32)
        header[:4] = b'\xa3\x95\x97\x80'
        struct.pack_into('<I', header, 28, len(header))
        packed = zlib.compress(self.flat, wbits=-15)
        self.paths['core'].write_bytes(B2 + block(header, 0x400000, b'SOS*CORE')
                                       + block(packed + self.primary, 0x400020))
        self.paths['rofs2'].write_bytes(B2 + block(self.lang + bytes(50), 0x3500000))

    def test_compressed_core_and_bare_extension_without_content(self):
        originals = {k: p.read_bytes() for k, p in self.paths.items()}
        extract(self.paths, self.out, '11.0.034')
        self.assertEqual((self.out / 'core-flat.img').read_bytes(), self.flat)
        self.assertEqual((self.out / 'rofs1.img').read_bytes(), self.primary)
        self.assertEqual((self.out / 'rofs2.img').read_bytes(), self.lang)
        self.assertFalse((self.out / 'uda-c.img').exists())
        self.assertEqual(originals, {k: p.read_bytes() for k, p in self.paths.items()})

    def test_optional_content_by_part_number(self):
        boot = bytearray(512)
        struct.pack_into('<HBHBHH', boot, 11, 512, 8, 1, 2, 512, 128)
        boot[510:] = b'\x55\xaa'
        self.paths['uda'] = self.out.parent / 'rm55_8495417_V2.00.fpsx'
        self.paths['uda'].write_bytes(B2 + block(boot))
        extract(self.paths, self.out, '11.0.034')
        self.assertEqual((self.out / 'uda-c.img').stat().st_size, 512 * 128)

    def test_named_partitions_use_embedded_versions(self):
        primary = filesystem('20.0.058')
        extension = filesystem('20.0.058.01', 0x2900000)
        self.paths['core'].write_bytes(B2 + block(b'header', name=b'SOS+CORE')
                                       + block(self.flat) + block(b'header', name=b'SOS+ROFS')
                                       + block(primary))
        self.paths['rofs2'].write_bytes(B2 + block(b'header', name=b'SOS+ROFX') + block(extension))
        extract(self.paths, self.out, '20.0.058')
        self.assertEqual((self.out / 'rofs1.img').read_bytes(), primary)
        self.assertEqual((self.out / 'rofs2.img').read_bytes(), extension)

    def test_wrong_release_model_offset_and_truncated_data_are_not_published(self):
        for data in (block(filesystem('20.0.058', 0x2900000)),
                     block(filesystem('11.0.034', 0x2900000, 'RM-132')),
                     block(filesystem('11.0.034', 0x2800000)), block(self.lang)[:-1]):
            self.paths['rofs2'].write_bytes(B2 + data)
            with self.assertRaises(ValueError):
                extract(self.paths, self.out, '11.0.034')
            self.assertEqual(list(self.out.iterdir()), [])
