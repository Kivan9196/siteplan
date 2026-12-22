import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from jijeokdo import installed, sketchup_versions as su
from jijeokdo.site3d import run, skp_reader


class SketchUpVersionsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.paths = []
        self.versions = {}
        self.enterContext(patch.dict(os.environ, SITEPLAN_SKETCHUP=''))
        self.enterContext(patch.object(installed,'candidates',return_value=self.paths))
        self.enterContext(patch.object(installed,'version',side_effect=lambda p:self.versions.get(p,())))

    def app(self, name, major, *, locale='en-US', template='Temp01b - Simple.skp', dll=True):
        exe = self.root/name/'SketchUp.exe'
        exe.parent.mkdir(parents=True)
        exe.touch()
        self.paths.append(exe)
        if major:
            self.versions[exe] = (major,0,1)
        if template:
            stock = exe.parent/'Resources'/locale/'Templates'/template
            stock.parent.mkdir(parents=True)
            stock.touch()
        if dll:
            api = exe.with_name('SketchUpAPI.dll')
            api.touch()
            self.versions[api] = (major,0,1) if major else ()
        return exe

    def test_select_latest_usable_by_exe_version_and_its_own_localized_template(self):
        old = self.app('SketchUp 2026',21)
        new = self.app('설계 도구',25,locale='ko',template='Temp01a - 기본.skp')
        broken = self.app('기본 템플릿 누락',26,template='Temp03a - Arch.skp')
        self.paths.append(new)
        rows = su.discover()
        self.assertEqual([r['version'] for r in rows],[2026,2025,2021])
        self.assertFalse(rows[0]['supported'])
        self.assertIn('Simple',rows[0]['note'])
        self.assertEqual(run._application(),(new,new.parent/'Resources/ko/Templates/Temp01a - 기본.skp'))
        os.environ['SITEPLAN_SKETCHUP'] = str(old)
        self.assertEqual(su.resolve()['version'],2021)
        self.assertIn('2023',su.resolve()['note'])
        os.environ['SITEPLAN_SKETCHUP'] = str(broken)
        with self.assertRaisesRegex(ValueError,'Simple'):
            su.resolve()

    def test_unsupported_unknown_and_removed_selections_never_launch_other_exe(self):
        self.assertIsNone(su.resolve())
        unknown = self.app('SketchUp 2025',None)
        old = self.app('구버전',20)
        self.assertIsNone(su.resolve())
        self.app('최신',26)
        for target in [unknown,old,self.root/'삭제됨/SketchUp.exe']:
            with self.subTest(target=target):
                os.environ['SITEPLAN_SKETCHUP'] = str(target)
                with self.assertRaises(ValueError):
                    run._application()

    def test_explicit_nonstandard_install_and_duplicate_years(self):
        self.app('기본 위치',24)
        custom = self.app('직접 지정',24)
        self.paths.remove(custom)
        self.app('InstallShield Installation Information/setup',26)
        self.assertEqual(len(su.discover()),1)
        os.environ['SITEPLAN_SKETCHUP'] = str(custom)
        self.assertEqual(su.resolve()['path'],str(custom))
        self.assertEqual(len(set(row['label'] for row in su.discover())),2)

    def test_reader_cannot_borrow_a_dll_from_a_different_installation(self):
        self.app('이전 설치',23)
        exe = self.app('선택한 버전',26,dll=False)
        self.assertEqual(su.resolve()['path'],str(exe))
        with self.assertRaisesRegex(ValueError,'SketchUpAPI.dll'):
            skp_reader.Reader()
        api = exe.with_name('SketchUpAPI.dll')
        api.touch()
        self.versions[api] = (23,0,0)
        with self.assertRaisesRegex(ValueError,'SketchUpAPI.dll'):
            skp_reader.Reader()
        self.versions[api] = (26,0,1)
        self.assertEqual(su.resolve()['api'],str(api))

    def test_failed_or_incomplete_load_does_not_export_partial_geometry(self):
        reader = skp_reader.Reader.__new__(skp_reader.Reader)
        reader.label = 'SketchUp 2021'
        for code in (0,12,13):
            reader.api = Mock()
            # Successful return without a clean status is still incomplete.
            reader.api.SUModelCreateFromFileWithStatus.return_value = code
            with self.assertRaisesRegex(ValueError,'최신 SketchUp'):
                with reader.open(self.root/'example.skp'):
                    self.fail('Incomplete model exported')
            reader.api.SUTerminate.assert_called_once()

    def test_render_reports_match_the_chosen_year(self):
        exe = self.app('선택',26)
        su.verify_runtime(exe,'26.0.429')
        su.verify_runtime(exe,'2026')
        for version in [None,'','25.2.1','2021']:
            with self.assertRaisesRegex(ValueError,'버전'):
                su.verify_runtime(exe,version)


if __name__ == '__main__':
    unittest.main()
