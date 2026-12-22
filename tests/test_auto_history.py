import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ezdxf

from jijeokdo.site3d import auto_history, auto_rules, auto_verify, corrections, export_cad, run


def model():
    face = [[0.,0.,.012],[1.,0.,.012],[0.,1.,.012]]
    ring = [[0,0,0],[4,0,0],[4,4,0],[0,0,0]]
    return dict(origin=[210000.,550000.,12.],cadOrigin=[209990.,550000.],flat=True,elements=['centre'],
                site=[ring],nodes=[],triangles=[],buildings=[],contours=[],spots=[],grading=dict(inside=[],outside=[]),
                detail=dict(profiles=[],decks=[],lines={}),streets=dict(mark_hd={'yellow':[face,copy.deepcopy(face)]},
                                 mark_rule={},references={},supported_outputs=[],report=[],marking_pieces={'centre':2}))


class AutoHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / 'work'
        self.folder = self.project / '대지모델링' / '20261218_190000_000000'
        self.folder.mkdir(parents=True)
        self.source = model()
        self.spec = dict(name='work',center=[210000.,550000.],bounds=[209990.,549990.,210010.,550010.],radius=None)
        auto_history.store(self.folder,'input.json',self.spec)
        auto_history.store(self.folder,'model.json',self.source)
        (self.folder/'ground.png').write_bytes(b'ground')

    def _render(self,folder,data,*rest,**kwargs):
        for name in auto_history.OUTPUTS:
            if name!='model.json':
                (folder/name).write_bytes(name.encode('utf-8'))
        proof = dict(skp=dict(geometry='same'),dxf=dict(preserved='same',paint='same',layers='same',
                                                     paintFaces=len(data['streets']['mark_hd']['yellow'])))
        return dict(version='2026'),proof

    def test_apply_rejects_nonduplicate_and_reverse_order(self):
        changes = auto_rules.plan(self.source,enabled_rules=[auto_history.RULE])['changes']
        self.assertEqual(len(changes),1)
        after = auto_history.apply(self.source,changes)
        self.assertEqual(len(after['streets']['mark_hd']['yellow']),1)
        self.assertEqual(auto_history.reverse(after,changes),self.source)
        altered = copy.deepcopy(changes)
        altered[0]['before'][0][2] = 3.
        self.assertRaises(ValueError,auto_history.apply,self.source,altered)
        manual = copy.deepcopy(self.source)
        manual['streets']['mark_hd']['yellow'][0][0][2] = 3.
        self.assertRaises(ValueError,auto_history.apply,manual,changes)

    def test_verified_apply_and_rollback_create_independent_outputs(self):
        exe,template = Path('sketchup.exe'),Path('template.skp')
        lock = self.project/corrections.FILE
        lock.write_text('{}',encoding='utf-8')
        digest = auto_history.file_hash(lock)
        with patch.object(run,'_render',side_effect=self._render):
            after,_,history=run._construction(self.folder,self.source,self.spec,exe,template,[auto_history.RULE],self.project,{},digest)
        self.assertEqual(history['status'],'applied')
        self.assertEqual(len(after['streets']['mark_hd']['yellow']),1)
        self.assertEqual(set(history['reversePatch'][0]),{'rule','op','path','before'})
        self.assertTrue((self.folder/'자동보정_이전.png').is_file())
        (self.folder/'완료.txt').touch()
        original = auto_history.evidence(self.folder)
        lock.write_text('{ }',encoding='utf-8')
        self.assertRaisesRegex(ValueError,'수동 보정 파일이 변경',run.rollback_auto,self.folder,no_view=True)
        lock.write_text('{}',encoding='utf-8')
        with patch.object(run,'_application',return_value=(exe,template)), \
             patch.object(run,'_render',side_effect=self._render),patch.object(run,'_write_city_diagnostic'):
            restored = run.rollback_auto(self.folder,no_view=True)
        self.assertNotEqual(restored,self.folder)
        self.assertEqual(json.loads((restored/'model.json').read_bytes()),self.source)
        self.assertEqual(json.loads((restored/auto_history.HISTORY).read_bytes())['status'],'rolled_back')
        self.assertEqual(auto_history.evidence(self.folder),original)
        self.assertEqual(auto_history.file_hash(lock),digest)
        (self.folder/'ground.png').write_bytes(b'changed')
        self.assertRaisesRegex(ValueError,'파일이 변경',auto_history.restore_from,self.folder)

    def test_candidate_failure_preserves_baseline_and_blocks_later_apply(self):
        def render(folder,*args,**kwargs):
            if folder.name=='candidate':
                raise RuntimeError('candidate proof failed')
            return self._render(folder,*args,**kwargs)

        with patch.object(run,'_render',side_effect=render):
            data,_,history=run._construction(self.folder,self.source,self.spec,None,None,[auto_history.RULE],self.project,{},None)
        self.assertEqual(data,self.source)
        self.assertEqual(history['status'],'fell_back')
        self.assertEqual(history['demoted'],[auto_history.RULE])
        self.assertTrue(history['proposals'])
        self.assertFalse(history['rollbackAvailable'])
        self.assertFalse((self.folder/'완료.txt').exists())
        auto_history.store(self.folder,auto_history.HISTORY,history)
        self.assertEqual(auto_history.demoted_rules(self.project),[auto_history.RULE])
        with patch.object(run,'_render',side_effect=self._render) as render_call:
            _,_,next_history=run._construction(self.folder,self.source,self.spec,None,None,[auto_history.RULE],self.project,{},None)
        self.assertEqual(next_history['status'],'observed')
        self.assertEqual(next_history['demoted'],[auto_history.RULE])
        self.assertEqual(render_call.call_count,1)

    def test_corrupt_history_preserves_observation_without_applying(self):
        broken = self.folder.parent/'past'
        broken.mkdir()
        (broken/auto_history.HISTORY).write_text('[]',encoding='utf-8')
        with patch.object(run,'_render',side_effect=self._render) as render_call:
            _,_,history=run._construction(self.folder,self.source,self.spec,None,None,[auto_history.RULE],self.project,{},None)
        self.assertEqual(history['status'],'observed')
        self.assertEqual(history['demoted'],[auto_history.RULE])
        self.assertTrue(history['warnings'])
        self.assertTrue(history['proposals'])
        self.assertEqual(render_call.call_count,1)

    def test_native_geometry_and_dxf_dimensions_are_independent_checks(self):
        src = self.source
        report = dict(origin=src['origin'],solid=0,triangles=0,groups=[],streets={'23':3},
                      autoGeometry=dict(units=4,cadOrigin=src['cadOrigin'],elements=src['elements'],paint=['shape']))
        self.assertNotIn('23',auto_verify.native(report,report,src)['streets'])
        altered = copy.deepcopy(report)
        altered['autoGeometry']['paint'] = ['wrong shape']
        self.assertRaises(ValueError,auto_verify.native,report,altered,src)
        export_cad.export(self.folder,src,verify_paint=True)
        witness = auto_verify.dxf(self.folder,src)
        self.assertEqual(witness['paintFaces'],2)
        auto_verify.final_dxf(self.folder,src,witness)
        doc = ezdxf.readfile(self.folder/'대지지형_3D.dxf')
        self.assertFalse(any(layer.dxf.name.startswith('AUTO_PAINT_') for layer in doc.layers))
        doc.units=1
        doc.save()
        self.assertRaisesRegex(ValueError,'밀리미터',auto_verify.dxf,self.folder,src,compare_paint=False)


if __name__=='__main__':
    unittest.main()
