"""Version selection without third-party programs or a user profile."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from jijeokdo import installed as scan, outputs, preferences as p


def fake_rows():
    return dict(sketchup=[dict(path='A',label='SketchUp 2026',version=2026,supported=True,note=''),
                          dict(path='B',label='SketchUp 2022',version=2022,supported=True,note='')],
                rhino=[dict(path='C',label='Rhino 7',version=7,supported=True,note='')],
                cad=[dict(path='D',label='AutoCAD 2014',format='ACAD2013',supported=True,note='')],
                oda=[dict(path='E',label='ODA',supported=True,note='')])


class Discovery(TestCase):
    def test_only_product_exes_from_install_locations(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'Example'/'System'/'Rhino.exe'
            path.parent.mkdir(parents=True)
            path.touch()
            other=path.with_name('setup.exe')
            other.touch()
            entries=[(path,None),(other,path.parents[1]),(path.with_name('unknown.exe'),None)]
            with patch.object(scan,'_registry',return_value=iter(entries)),patch.dict(os.environ,{'ProgramFiles':folder},clear=True):
                self.assertEqual(scan.candidates(('Rhino.exe',),('Example/System/Rhino.exe',),('Rhino',)),[path.resolve()])
                self.assertEqual(scan._path(f'"{path}",0'),path)
                self.assertIsNone(scan._path(r'\\host\share\unknown.exe'))
                self.assertIsNone(scan._path('relative.exe'))

    def test_draft_does_not_change_worker_or_admit_other_programs(self):
        with TemporaryDirectory() as folder,patch.dict(os.environ,{'SITEPLAN_RHINO':'unavailable'}):
            f=Path(folder)/'Rhino.exe'
            f.touch()
            with scan.preview(dict(rhino=str(f))):
                self.assertEqual(scan.explicit('rhino',('Rhino.exe',)),[f.resolve()])
                self.assertEqual(scan.explicit('rhino',('SketchUp.exe',)),[])
                self.assertEqual(os.environ['SITEPLAN_RHINO'],'unavailable')
            self.assertEqual(scan.explicit('rhino',('Rhino.exe',)),[])

    def test_automatic_manual_absent_and_conflicts(self):
        rows=fake_rows()
        self.assertEqual(outputs.describe({},rows)[-1],'SketchUp 2026  ·  3DM 7  ·  DWG·DXF 2013')
        choices={'sketchup':'B','3dm':'6','dwg':'ACAD2010'}
        self.assertEqual(outputs.describe(choices,rows)[-1],'SketchUp 2022  ·  3DM 6  ·  DWG·DXF 2010')
        absent={k:[] for k in rows}
        self.assertEqual(outputs.describe({},absent)[-1],'SKP 생성 불가  ·  3DM 8  ·  DXF 2013')
        self.assertEqual(set(outputs.describe({'sketchup':'gone','3dm':'8','dwg':'ACAD2018'},rows)[2]),{'sketchup','3dm','dwg'})

    @skipUnless(os.name=='nt','Windows user profile')
    def test_encrypted_previous_settings_and_format_change(self):
        with TemporaryDirectory() as folder,patch.object(p,'directory',return_value=Path(folder)), \
             patch.object(p,'_active',None),patch.object(p,'problem',''),patch.dict(os.environ), \
             patch.object(outputs,'discover',return_value=fake_rows()):
            legacy={k:v for k,v in p.defaults().items() if k not in outputs.KEYS}
            legacy.update(version=1,purpose='',domain='http://localhost:3456')
            path=Path(folder)/p.NAME
            path.write_bytes(p.crypt(json.dumps(legacy).encode()))
            p.start()
            self.assertFalse(p.problem)
            self.assertEqual(p.current()['domain'],legacy['domain'])
            self.assertEqual(p.current()['rhino'],'')
            new=dict(p.current(),sketchup='B',rhino='C',cad='D',oda='E',dwg='ACAD2010')
            new['3dm']='6'
            p.save(new)
            self.assertEqual(p.load(),new)
            for key in outputs.KEYS:
                self.assertEqual(os.environ['SITEPLAN_'+key.upper()],new[key])
            with self.assertRaises(ValueError):
                p.save(dict(new,rhino='gone'))
            self.assertEqual(p.load(),new)
            p.reset()
            self.assertFalse(any('SITEPLAN_'+k.upper() in os.environ for k in outputs.KEYS))

    def test_without_sketchup_selects_direct_output(self):
        from jijeokdo import app
        with patch('jijeokdo.sketchup_versions.resolve',return_value=None):
            self.assertEqual(app.default_output(),app.OUTPUT_FORMATS[1])

