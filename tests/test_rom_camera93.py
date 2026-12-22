"""Synthetic N93 combined ROFS partitions, with no imported firmware or live instance."""
from contextlib import chdir
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from guest.rom_camera93 import build_provider, camera_rom


TOOLS = Path(__file__).resolve().parents[1] / 'vendor/qembian/tools'
MODEL = 'nokia-n93-rm55@11.0.034-ifz-012345abcdef'


def image(uid):
    raw = bytearray(256)
    struct.pack_into('<III', raw, 0, 0x10000079, 0x1000008d, uid)
    raw[16:20] = b'EPOC'
    struct.pack_into('<I', raw, 0x2c, 0x1200002b)
    struct.pack_into('<I', raw, 0x5c, 9)
    struct.pack_into('<I', raw, 0x64, 156)
    return raw


def flash(rofs):
    # The ROFx directory names a client in the preceding ROFS partition.
    client = image(0x101f8569)
    struct.pack_into('<I', client, 0x54, 1)
    struct.pack_into('<I', client, 0x6c, 164)
    struct.pack_into('<IIIIIII', client, 156, 2, 3, 64, 20, 2, 0, 4)
    link = b'ecam{000a0000}[101fb4c3].dll\0'
    client[184:184+len(link)] = link
    data = bytearray(4096+48)
    data[48:48+len(client)] = client
    lib = dict(name='CAEENGINE.DLL', addr=48, size=len(client), att=1, attx=255, uids=client[:16])
    node = dict(entry=None, dirs=[], files=[lib])
    for subdir in ('Bin', 'Sys'):
        node['entry'] = dict(name=subdir, att=16, attx=255, uids=bytes(16))
        node = dict(entry=None, dirs=[node], files=[])
    directory, tree_size, files_size = rofs.serialize_tree(node, len(data))
    data.extend(directory)
    data[:4] = b'ROFS'
    struct.pack_into('<I', data, 44, 4096)
    struct.pack_into('<4sB', data, 4096, b'ROFx', 48)
    struct.pack_into('<IIII', data, 4096+8, 4096+48, tree_size, 4096+48+tree_size, files_size)
    struct.pack_into('<I', data, 4096+36, len(data)-4096)
    struct.pack_into('<I', data, 4096+44, 4096)
    header = bytearray(4096)
    struct.pack_into('<8sI', header, 0, b'SYBROFS\0', len(data))
    return header + data


class CameraProviderTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(chdir(root))
        self.fp1 = root / 'fp1'
        self.pdk = root / 'build/epocroot/epoc32'
        (self.pdk / 'include').mkdir(parents=True)
        (self.pdk / 'include/ecam.h').write_bytes(b'pdk')
        self.archive = root / 'cache/pdk4.0a/binaries_armv5_lib.7z.zip'
        self.sources = Path('studio-guest')
        self.sources.mkdir()
        for item in ('build_camera93.sh', 'camera93.def', 'camera93.cpp', 'camera93_sensor.h', 'camera93_base.h'):
            (self.sources / item).write_text(item)

    def test_pdk_without_sdk_and_cache_invalidation(self):
        self.archive.parent.mkdir(parents=True)
        self.archive.write_bytes(b'pdklibs')
        run = Mock()
        dll = build_provider(self.fp1, run)
        run.assert_called_once_with('bash', self.sources / 'build_camera93.sh', dll.parent, self.pdk)
        dll.parent.mkdir(parents=True)
        dll.write_bytes(b'dll')
        self.assertEqual(build_provider(self.fp1, run), dll)
        run.assert_called_once()
        self.archive.write_bytes(b'updated')
        rebuilt = build_provider(self.fp1, run)
        self.assertNotEqual(rebuilt, dll)
        (self.sources / 'camera93_base.h').write_bytes(b'changed')
        self.assertNotEqual(build_provider(self.fp1, run), rebuilt)

    def test_older_engine_with_separate_sdk(self):
        (self.fp1 / 'include').mkdir(parents=True)
        (self.fp1 / 'include/ecam.h').write_bytes(b'fp1')
        run = Mock()
        dll = build_provider(self.fp1, run)
        run.assert_called_once_with('bash', self.sources / 'build_camera93.sh', dll.parent, self.fp1)


class CameraRomTests(TestCase):
    def setUp(self):
        self.enterContext(patch.object(sys, 'path', [str(TOOLS), *sys.path]))
        import rofs
        self.rofs = rofs
        root = Path(self.enterContext(TemporaryDirectory()))
        self.instance = Mock()
        self.instance.read.return_value = {'_dir': str(root / 'instance'), 'name': 'phone'}
        self.instance.device_id.return_value = MODEL
        self.instance.running.return_value = False
        self.enterContext(patch.dict(sys.modules, instance=self.instance, device=Mock()))
        self.kernel = root / 'hybrid.img'
        self.kernel.write_bytes(b'kernel')
        self.fs = root / 'hybrid.img.rofs'
        self.fs.write_bytes(flash(rofs))
        self.provider = root / 'ecam.dll'
        self.provider.write_bytes(image(0x101fb4c3))

    def generate(self):
        return Path(camera_rom('phone', MODEL, self.provider, self.kernel))

    def test_isolated_image_and_cache(self):
        original = self.fs.read_bytes()
        rom = self.generate()
        self.assertEqual(self.generate(), rom)
        self.assertEqual(rom.read_bytes(), self.kernel.read_bytes())
        self.assertEqual(self.fs.read_bytes(), original)
        output = rom.with_suffix('.img.rofs').read_bytes()
        self.assertEqual(output[4096:8192], original[4096:8192])
        self.assertEqual(struct.unpack_from('<I', output, 8)[0], len(output)-4096)
        merged = bytearray(output[4096:])
        merged[4:48] = merged[4100:4144]
        size, offset = self.rofs.lookup(merged, 'sys/bin/ifzc.dll')
        self.assertEqual(merged[offset:offset+size], self.provider.read_bytes())
        size, offset = self.rofs.lookup(merged, 'sys/bin/caeengine.dll')
        self.assertIn(b'ifzc{000a0000}[101fb4c3].dll', merged[offset:offset+size])
        self.provider.write_bytes(self.provider.read_bytes() + b'new')
        self.assertNotEqual(self.generate(), rom)

    def test_incompatible_inputs_and_live_instance(self):
        self.instance.running.return_value = True
        with self.assertRaisesRegex(ValueError, 'Stop'):
            self.generate()
        self.instance.running.return_value = False
        self.provider.write_bytes(image(0x12345678))
        with self.assertRaisesRegex(ValueError, 'provider'):
            self.generate()
        self.provider.write_bytes(image(0x101fb4c3))
        self.fs.write_bytes(self.fs.read_bytes().replace(b'ecam{', b'other'))
        with self.assertRaisesRegex(ValueError, 'ECAM import'):
            self.generate()
        self.assertFalse((self.kernel.parent / 'instance').exists())
        self.assertIsNone(camera_rom('phone', 'nokia-n95-rm159'))
