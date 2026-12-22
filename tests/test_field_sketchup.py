import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jijeokdo.site3d import auto_history, field_sketchup as field, run


class FieldSketchUp(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()/'전국표본'
        self.ident = 'urban-01'
        self.folder = self.root/self.ident/'대지모델링'/'20261218_141200_523417'
        self.folder.mkdir(parents=True)
        self.model = dict(origin=[100,200,0],triangles=[[0,1,2]],buildings=[{}])
        auto_history.store(self.folder,'model.json',self.model)
        auto_history.store(self.folder,'input.json',{'radius':225})
        for name in ('ground.png','land.png','광역지형_출처.txt'):
            (self.folder/name).write_bytes(b'fixture')
        self.files = [dict(name=name,bytes=(self.folder/name).stat().st_size,
                           sha256=auto_history.file_hash(self.folder/name)) for name in field.ASSETS]
        self.row = dict(id=self.ident,state='generated',path=self.folder.relative_to(self.root).as_posix(),
                        metrics=dict(buildings=1,terrainFaces=1,siteArea=484,radius=225),files=self.files)
        self.write_manifest()
        self.extra = dict(status='failed',reason='preserve this record')
        auto_history.store(self.root,field.RESULT,dict(version=1,results={'river-06':self.extra}))

    def write_manifest(self):
        auto_history.store(self.root,field.REPORT,dict(samples=[self.row]))

    def render(self,folder,model,spec,exe,template,*,skp_only):
        self.assertTrue(skp_only)
        self.assertEqual(model,self.model)
        self.assertEqual(spec,{'radius':225})
        self.assertEqual(folder.parent.parent,self.root/field.OUTPUT)
        for name in (entry['name'] for entry in self.row['files']):
            self.assertEqual((folder/name).read_bytes(),(self.folder/name).read_bytes())
        geometry = dict(definitionFaces=10,definitionEdges=18,expandedFaces=10,expandedEdges=18,placed={},protected=[],surfaces=[])
        built = dict(version='2026',stage='built',origin=model['origin'],site_area_m2=484,radius_m=225,
                     triangles=1,buildings=1,solid=1,costGeometry=geometry)
        reopened = {**built,'stage':'reopened'}
        auto_history.store(folder,'built.json',built)
        auto_history.store(folder,'reopened.json',reopened)
        (folder/'reopened.png').write_bytes(b'image')
        (folder/field.SKP).write_bytes(b'sketchup-model')
        return reopened,None

    def test_new_evidence_and_exact_reuse_keep_other_records(self):
        with (patch.object(run,'_application',return_value=(None,None)) as application,
              patch.object(run,'_render',side_effect=self.render) as render):
            first,reused = field.verify_sample(self.root,self.ident)
            self.assertFalse(reused)
            second,reused = field.verify_sample(self.root,self.ident)
            self.assertTrue(reused)
            self.assertEqual(first,second)
            render.assert_called_once()
            application.assert_called_once()
        ledger = json.loads((self.root/field.RESULT).read_bytes())
        self.assertEqual(ledger['results']['river-06'],self.extra)
        self.assertEqual(first['status'],'verified')
        self.assertEqual(first['solid'],1)
        self.assertEqual(first['skpSha256'],auto_history.file_hash(self.root/first['path']))

    def test_legacy_verified_model_reuses_bounded_sibling(self):
        old = self.root.parent/field.OUTPUT/self.ident/field.SKP
        old.parent.mkdir(parents=True)
        old.write_bytes(b'saved')
        record = dict(status='verified',modelSha256=auto_history.file_hash(self.folder/'model.json'),
                      path=f'../{field.OUTPUT}/{self.ident}/{field.SKP}',skpBytes=5,skpSha256=auto_history.file_hash(old))
        auto_history.store(self.root,field.RESULT,dict(version=1,results={self.ident:record}))
        with patch.object(run,'_application') as application:
            self.assertEqual(field.verify_sample(self.root,self.ident),(record,True))
            old.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError,'파일 지문'):
                field.verify_sample(self.root,self.ident)
        application.assert_not_called()

    def test_preflight_refuses_changed_assets_paths_and_invalid_ledger(self):
        ledger = self.root/field.RESULT
        original = ledger.read_bytes()
        with patch.object(run,'_application') as application:
            (self.folder/'ground.png').write_bytes(b'tamper!')
            with self.assertRaisesRegex(ValueError,'입력 파일과'):
                field.verify_sample(self.root,self.ident)
            self.assertEqual(ledger.read_bytes(),original)
            self.row['path'] = '../other/대지모델링/20261218_141200_523417'
            self.write_manifest()
            with self.assertRaisesRegex(ValueError,'표본 입력 경로'):
                field.verify_sample(self.root,self.ident)
            ledger.write_bytes(b'{')
            with self.assertRaises(json.JSONDecodeError):
                field.verify_sample(self.root,self.ident)
            self.assertEqual(ledger.read_bytes(),b'{')
        application.assert_not_called()

    def test_model_fails_when_reopened_counts_change(self):
        def differing(*args,**kwargs):
            reopened,proof = self.render(*args,**kwargs)
            reopened['solid'] = 0
            return reopened,proof

        with patch.object(run,'_application',return_value=(None,None)),patch.object(run,'_render',side_effect=differing):
            with self.assertRaisesRegex(ValueError,'SKP의 지형'):
                field.verify_sample(self.root,self.ident)
        ledger = json.loads((self.root/field.RESULT).read_bytes())
        self.assertEqual(ledger['results'][self.ident]['status'],'failed')
        self.assertEqual(ledger['results']['river-06'],self.extra)

    def test_only_nonregional_source_can_omit_the_regional_notice(self):
        name = '광역지형_출처.txt'
        self.row['files'] = [row for row in self.files if row['name'] != name]
        (self.folder/name).unlink()
        self.model['regional'] = False
        auto_history.store(self.folder,'model.json',self.model)
        for entry in self.row['files']:
            if entry['name'] == 'model.json':
                entry['bytes'] = (self.folder/'model.json').stat().st_size
                entry['sha256'] = auto_history.file_hash(self.folder/'model.json')
        self.row['metrics']['regional'] = False
        self.assertNotIn(name,field._assets(self.folder,self.row))
        self.row['metrics']['regional'] = True
        with self.assertRaisesRegex(ValueError,name):
            field._assets(self.folder,self.row)


if __name__ == '__main__':
    unittest.main()
