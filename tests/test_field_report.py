import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jijeokdo import __main__, app
from jijeokdo.site3d import field_report


class IndependentReportTests(unittest.TestCase):
    def make_sample(self, ident, state, **extra):
        return dict(id=ident,kind='도심',label='실제-'+ident,state=state,fieldStatus='unverified',
                    files=[{'name':'model.json','sha256':'a'*64,'bytes':100}],
                    **extra)

    def test_native_proof_must_match_model_digest(self):
        report = {'samples':[self.make_sample('a','generated'),self.make_sample('b','generated'),
                             self.make_sample('c','generated'),self.make_sample('d','pending',sketchupStatus='verified')]}
        native = {'version':1,'results':{
            'a':{'status':'verified','modelSha256':'a'*64,'solid':21,'triangles':800,'skpBytes':1000,'seconds':5.2},
            'b':{'status':'verified','modelSha256':'b'*64,'solid':999},
            'c':{'status':'failed','modelSha256':'a'*64,'reason':'저장 실패'},
        }}
        data=field_report.normalize(report,'source',native,'supplement')
        first,second,third,fourth=data['samples']
        self.assertEqual(data['summary']['sketchupVerified'],1)
        self.assertEqual(data['summary']['sketchupFailed'],1)
        self.assertEqual(first['sketchupRecord']['solid'],21)
        self.assertNotIn('solid',second['sketchupRecord'])
        self.assertEqual(third['sketchupStatus'],'failed')
        self.assertEqual(fourth['sketchupStatus'],'unverified')
        self.assertEqual(fourth['reportedSketchupStatus'],'verified')

    def test_report_distinguishes_missing_data_and_keeps_source_untouched(self):
        attack = '</script><img src=no onerror=alert(1)>'
        samples = [self.make_sample('a','generated',queries=[dict(state='empty',source='자료',count=0)]),
                   self.make_sample('b','generated',dataStatus='sparse',dataGaps=['횡단 원본 미확보']),
                   self.make_sample('c','failed',error='TimeoutExpired')]
        data = {'summary':{'planned':5},'samples':samples,'method':attack,
                'radiusComparisons':[{'id':'a','comparison':{'radiusBefore':380,'radiusAfter':500,
                    'buildings':{'common':20,'changed':[]},'water':{'symmetricDifferenceArea':0}}}]}
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / field_report.RESULT
            original = json.dumps(data,ensure_ascii=False).encode('utf8')
            source.write_bytes(original)
            first = field_report.generate(source)
            self.assertEqual(field_report.generate(source,reuse=True),first)
            self.assertNotEqual(field_report.generate(source),first)
            self.assertEqual(source.read_bytes(),original)
            html=first.read_text('utf8')
            self.assertNotIn(attack,html)
            stored=json.loads(re.search(r'id="field-data">(.*?)</script>',html,re.S)[1])
        self.assertEqual(stored['method'],attack)
        self.assertEqual(stored['summary']['dataGap'],1)
        self.assertEqual(stored['summary']['failed'],1)
        self.assertEqual(stored['samples'][0]['queries'][0]['count'],0)
        self.assertEqual(stored['radiusComparisons'][0]['buildings']['changed'],0)
        self.assertEqual(stored['radiusComparisons'][0]['water']['symmetricDifferenceArea'],0)

    def test_field_report_cli_uses_offline_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/field_report.RESULT
            source.write_text('{"samples":[]}',encoding='utf8')
            with redirect_stdout(io.StringIO()) as result:
                __main__.main(['field-report','--input',tmp,'--no-view'])
            self.assertIn(field_report.HTML,result.getvalue())
            self.assertEqual(len(list(source.parent.glob('전국표본보고서/*/*.html'))),1)

    def test_upstream_gate_is_neither_a_sample_attempt_nor_a_radius_comparison(self):
        gate = dict(stage='source-gate', dataStatus='upstream-gap', warning='공식 조회 리디렉션',
                    upstream={'held':True,'httpStatus':307,'observed':'2026-12-18T12:30:00+09:00'},
                    started='2026-12-18T12:30:00+09:00', elapsedSeconds=0)
        report = dict(samples=[
            self.make_sample('a','generated',radius=380),
            self.make_sample('b','deferred',radius=380,**gate),
            self.make_sample('c','failed'), self.make_sample('d','held'), self.make_sample('e','pending'),
        ], radiusComparisons=[
            dict(id='a',state='deferred',radius=500,**gate),
            dict(id='a',state='generated',radius=510,baseRadius=400,comparisonStatus='unverified'),
            dict(id='a',state='generated',comparison={'radiusBefore':380,'radiusAfter':520,'water':{'symmetricDifferenceArea':0}}),
        ])
        normalized = field_report.normalize(report,'source')
        summary = normalized['summary']
        self.assertEqual({key:summary[key] for key in ('started','deferred','failed','held','pending','dataGap')},
                         dict(started=3,deferred=1,failed=1,held=1,pending=1,dataGap=0))
        gated_sample = normalized['samples'][1]
        self.assertEqual(gated_sample['state'],'deferred')
        self.assertIsNone(gated_sample['started'])
        self.assertIsNone(gated_sample['elapsedSeconds'])
        self.assertEqual(gated_sample['upstreamStatus'],307)
        self.assertEqual(gated_sample['warnings'],['공식 조회 리디렉션'])
        gated_radius,unverified,compared = normalized['radiusComparisons']
        self.assertEqual((gated_radius['comparisonStatus'],gated_radius['before'],gated_radius['after']),('deferred',380,500))
        self.assertIsNone(gated_radius['water']['symmetricDifferenceArea'])
        self.assertEqual(gated_radius['warning'],'공식 조회 리디렉션')
        self.assertEqual((unverified['comparisonStatus'],unverified['before']),('unverified',400))
        self.assertEqual(compared['comparisonStatus'],'compared')
        self.assertEqual(compared['water']['symmetricDifferenceArea'],0)


class FastViewUiTests(unittest.TestCase):
    def test_model_cli_can_explicitly_override_saved_fast_view(self):
        with (
            patch.object(__main__,'_works',return_value=['A']),
            patch.object(__main__,'site_dir',return_value='work'),
            patch('jijeokdo.site3d.run.execute') as execute,
        ):
            for switches,wanted in [([],None),(['--fast-view'],False),(['--no-fast-view'],True)]:
                __main__.main(['model','--worksdir','work','--pick','A','--reopen',*switches])
                self.assertIs(execute.call_args.args[0].no_fast_view,wanted)

    def test_new_and_recent_use_same_current_checkbox(self):
        try:
            root=app.tk.Tk()
        except app.tk.TclError as err:
            self.skipTest(str(err))
        self.addCleanup(root.destroy)
        root.withdraw()
        no=SimpleNamespace(get=lambda:False)
        view=SimpleNamespace(pick=SimpleNamespace(get=lambda:'A'), elements_off=lambda:['crosswalk'],
                             pad3d=SimpleNamespace(get=lambda:'80'),shape3d=SimpleNamespace(get=lambda:'사각 여유(m)'),
                             flat3d=no, photo3d=no,run=Mock(return_value=True))
        view.do_model=app.App.do_model.__get__(view)
        app.App._detail_panel(view,root,0)
        self.assertTrue(view.fast_view.get())
        panel, = root.winfo_children()
        check = next(widget for container in panel.winfo_children() if isinstance(container,app.ttk.Frame)
                     for widget in container.winfo_children() if isinstance(widget,app.ttk.Checkbutton))
        self.assertEqual(check.cget('text'),'이동 중 화면 간소화')
        self.assertTrue(any('전개 면이 8만 개 미만' in str(widget.cget('text'))
                            for widget in panel.winfo_children() if isinstance(widget,app.ttk.Label)))
        with patch.object(app,'works',return_value=['A']),patch.object(app,'work_dir',return_value='works'):
            view.do_model()
            self.assertIn('--fast-view',view.run.call_args.args[0])
            view.fast_view.set(False)
            view.do_model(reopen=True)
            self.assertIn('--reopen',view.run.call_args.args[0])
            self.assertIn('--no-fast-view',view.run.call_args.args[0])
            view.do_model()
            args=view.run.call_args.args[0]
            self.assertEqual(args[args.index('--off')+1],'crosswalk')
            self.assertIn('--no-fast-view',args)
