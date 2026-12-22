"""Use synthetic Phoenix packages only, without an installed Phoenix directory."""
from pathlib import Path
import tempfile
import unittest

from studio import early_import as early
from studio.devices import PHONES
from studio.variants import firmware_version, identify, prepare, roles, route, variant_id


MODELS = {ph.code: ph for ph in PHONES}
RM38 = MODELS['RM-38']
RM55 = MODELS['RM-55']
RM1 = MODELS['RM-1']


class EarlyImport(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def image(self, name):
        path = self.folder / name
        path.write_bytes(b'fixture')
        return path

    def vpl(self, core, language, content, code='RM-38', version='04.60'):
        entries = ''.join(f'<File><Name>{name}</Name><FileSubType>{role}</FileSubType></File>'
                          for role, name in [('Dcp', 'sidecar.dcp'), ('Mcu', core),
                                             ('Ppm', language), ('Content', content)])
        path = self.folder / 'package.vpl'
        path.write_text(f'<VariantPackingList><Variant><VariantIdentification>'
                        f'<TypeDesignator>{code}</TypeDesignator></VariantIdentification>'
                        f'<SwVersion>{version}</SwVersion><FileList>{entries}</FileList>'
                        f'</Variant></VariantPackingList>', encoding='utf-8')
        return path

    def test_phoenix_examples_preserve_names_for_early_boards(self):
        self.assertEqual({ph.code for ph in PHONES if early.handles(ph)}, {'RM-38', 'RM-55'})
        self.assertEqual(RM38.engine, 'nokia-3250-rm38')
        self.assertTrue(RM38.experimental)
        self.assertEqual(RM55.engine, 'nokia-n93-rm55')
        self.assertTrue(RM55.experimental)
        for phone in (RM38, RM55):
            with self.subTest(phone=phone.code):
                self.assertEqual(early.roles(phone), [('core', False), ('rofs2', False), ('uda', True)])
                self.assertTrue(phone.version)
                self.assertEqual(phone.files, early.files(phone))
                self.assertEqual(roles(phone), early.roles(phone))
                paths = [self.image(name.upper()) for name, _ in early.files(phone)]
                chosen = {identify(phone, p): p for p in paths}
                self.assertEqual(firmware_version(phone, chosen), phone.version)
                self.assertEqual(prepare(phone, chosen), phone.match(reversed(paths)))
                self.assertEqual(early.match(phone, reversed(paths)), [(p, p.name) for p in paths])
                self.assertEqual(early.match(phone, paths[:2]), [(p, p.name) for p in paths[:2]])
                with self.assertRaises(ValueError):
                    early.match(phone, paths[:1])

    def test_3250_phoenix_vpl_filters_metadata_and_handles_case(self):
        paths = [self.image(name) for name, _ in early.files(RM38)]
        vpl = self.vpl(*(p.name.upper() for p in paths))
        chosen, release = early.from_vpl(RM38, vpl)
        self.assertEqual(release, '04.60')
        self.assertEqual(chosen, dict(zip(['core', 'rofs2', 'uda'], paths)))
        self.assertEqual(early.match(RM38, [vpl]), [(p, p.name) for p in paths])
        self.assertEqual(RM38.match([vpl]), early.match(RM38, [vpl]))
        with self.assertRaises(ValueError):
            early.from_vpl(RM55, vpl)
        paths[-1].unlink()
        with self.assertRaisesRegex(ValueError, 'Missing firmware'):
            early.from_vpl(RM38, vpl)

    def test_3250_vpl_skips_erase_only_record_and_never_resolves_paths_outside_package(self):
        core = self.image('rm38_04.60_prod_core.fpsx')
        pack = self.image('rm38_04.60_prod_variant_30.fpsx')
        erase = self.image('rm38_04.60_prod_content_erase.fpsx')
        chosen, _ = early.from_vpl(RM38, self.vpl(core.name, pack.name, erase.name))
        self.assertEqual(chosen, {'core': core, 'rofs2': pack})
        self.assertIsNone(early.identify(RM38, erase))
        for bad in ['../Core.fpsx', r'..\Core.fpsx', 'C:/Core.fpsx']:
            with self.assertRaises(ValueError):
                early.from_vpl(RM38, self.vpl(bad, pack.name, erase.name))

    def test_3250_apac2_has_a_distinct_core_and_content(self):
        core = self.image('rm38_04.60_prod_core_APAC2.fpsx')
        language = self.image('rm38_04.60_prod_variant_14_APAC2.fpsx')
        content = self.image('rm38_04.60_LFFS_Image_APAC2.fpsx')
        pairs = early.match(RM38, [core, language, content])
        self.assertEqual(len(pairs), 3)
        tag = variant_id(RM38, RM38.version, pairs)
        self.assertEqual(route(RM38, RM38.version, tag),
                         ('nokia-3250-rm38@04.60-ifz-' + tag, 'srm38v' + tag))
        with self.assertRaisesRegex(ValueError, 'APAC2'):
            early.match(RM38, [self.image('rm38_04.60_prod_core.fpsx'), language])
        with self.assertRaisesRegex(ValueError, 'APAC2'):
            early.match(RM38, [core, language, self.image('rm38_04.60_LFFS_Image_EMEA.fpsx')])

    def test_n93_compact_versions_and_separate_content_revision(self):
        core = self.image('RM55PE110034.C0')
        pack = self.image('RM55PE110034.V01')
        content = self.image('rm55_8495417_V2.00.fpsx')
        self.assertEqual(identify(RM55, content), 'uda')
        self.assertEqual(firmware_version(RM55, {'uda': content}), '')
        self.assertEqual(firmware_version(RM55, {'rofs2': pack}), '11.0.034')
        self.assertEqual(firmware_version(RM55, {'core': Path('rm-55pe200058.c0')}), '20.0.058')
        self.assertEqual(RM55.match([pack, core]), [(core, core.name), (pack, pack.name)])
        vpl = self.vpl(core.name, pack.name, content.name, 'RM-55', '11.0.034')
        images = [core, pack, content]
        self.assertEqual(RM55.match([vpl]), [(p, p.name) for p in images])
        self.assertEqual(RM55.match(reversed(images)), RM55.match([vpl]))
        with self.assertRaisesRegex(ValueError, '20.0.058'):
            RM55.match([core, self.image('rm55pe200058.v09')])
        for phone, language in [(RM55, 'rm153pe110034.v01'), (RM38, 'RM55PE110034.V01')]:
            self.assertIsNone(identify(phone, language))
            with self.assertRaisesRegex(ValueError, 'another model'):
                prepare(phone, {'core': self.image('manual.bin'), 'rofs2': self.image(language)})

    def test_n93_alternative_naming_and_release_validation(self):
        core = self.image('N93_20.0.058_western_C00_PRD_cc.fpsx')
        pack = self.image('N93_rofx_20.0.058_PRD.V16')
        self.assertEqual(early.firmware_version(RM55, {'rofs2': pack}), '20.0.058')
        self.assertEqual(early.match(RM55, [pack, core]), [(core, core.name), (pack, pack.name)])
        with self.assertRaisesRegex(ValueError, '20.0.058'):
            early.match(RM55, [core, self.image('RM55_20.0.057.v12')])
        for bad in ['RM-153_20.0.058.v05', 'RM-38_20.0.058.v05', 'N93i_20.0.058.v05']:
            self.assertIsNone(early.identify(RM55, bad))
            with self.assertRaisesRegex(ValueError, 'another model'):
                early.prepare(RM55, {'core': core, 'rofs2': self.image(bad)})

    def test_manual_roles_and_no_sidecars_or_duplicate_components(self):
        core = self.image('Manual core image.bin')
        language = self.image('Language pack.bin')
        chosen = {'core': core, 'rofs2': language}
        self.assertEqual(early.prepare(RM38, chosen, '05.01'), [(p, p.name) for p in chosen.values()])
        for invalid in [core, self.image('RM38_signature.bin'), self.image('metadata.vpl'),
                        self.image('service.pm'), self.image('RM38_05.01_prod_core.fpsx')]:
            with self.assertRaises(ValueError):
                early.prepare(RM38, {'core': core, 'rofs2': invalid}, '05.01')
        language.write_bytes(b'')
        with self.assertRaises(ValueError):
            early.prepare(RM38, chosen, '05.01')

    def test_invalid_flash_header_or_wrong_partition(self):
        language = self.image('Language.bin')
        core = self.image('Image.bin')
        for data in [b'\xb2\x01', b'\xb2' + bytes(4), b'MZ\x00', b'\xa2\x00',
                     b'\xb2' + bytes(4) + b'\x5d\x01\x27\x2d' + bytes(20) + b'SOS+EXT0' + bytes(17)]:
            core.write_bytes(data)
            with self.assertRaises(ValueError):
                prepare(RM38, {'core': core, 'rofs2': language}, '04.60')

    def test_6630_is_a_dedicated_board_with_alternate_pack_isolation(self):
        self.assertEqual(RM1.engine, 'nokia6630')
        core, language = [self.image(name.upper()) for name in RM1.legacy]
        self.assertEqual(RM1.match([language, core]), list(zip([core, language], RM1.legacy)))
        pack = self.image('RM1_6.050340.v23')
        self.assertEqual(firmware_version(RM1, {'ppm': pack}), '6.03.40')
        pairs = RM1.match([core, pack])
        engine, profile = route(RM1, RM1.version, variant_id(RM1, RM1.version, pairs))
        self.assertEqual(engine, 'nokia6630')
        self.assertRegex(profile, '^srm1v[0-9a-f]{12}$')
        for bad in ['RM-132_6.050340.v23', 'RM1_6.050337.v23', 'RM84_51003301.V05']:
            with self.assertRaises(ValueError):
                RM1.match([core, self.image(bad)])
