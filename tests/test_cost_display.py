import io
import hashlib
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jijeokdo import __main__, app
from jijeokdo.site3d import cost_display, diagnostics
from jijeokdo.site3d.auto_history import fingerprint


class CostDisplayTests(unittest.TestCase):
    def test_recent_cost_requires_matching_inputs_and_stored_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            source = project/'작업본.dxf'
            source.write_bytes(b'boundary A')
            args = SimpleNamespace(detail_mode='balanced', radius=500, off='crosswalk')
            same = cost_display.settings_fingerprint(args, source, project)
            folder = project/'대지모델링'/'20261218_170000_123000'
            folder.mkdir(parents=True)
            (folder/'완료.txt').write_text('완료',encoding='utf8')
            (folder/'대지모델.skp').write_bytes(b'abcd')
            (folder/'input.json').write_text(json.dumps({'costSettingsFingerprint':same}),encoding='utf8')
            measurement = {'status':'verified','mode':'balanced','usedMode':'balanced',
                           'metrics':{'result':{'bytes':4,'sha256':hashlib.sha256(b'abcd').hexdigest(),
                                                'expandedFaces':10,'expandedEdges':20}}}
            (folder/cost_display.MEASUREMENTS).write_text(json.dumps(measurement),encoding='utf8')
            self.assertIn('SKP 4 B',cost_display.preview(project,same,'balanced'))
            self.assertIsNone(cost_display.recent_cost(project,same,'full'))
            (folder/'자동보정이력.json').write_text('{"mode":"rollback","status":"rolled_back"}',encoding='utf8')
            self.assertIsNone(cost_display.recent_cost(project,same,'balanced'))
            (folder/'자동보정이력.json').write_text('{"mode":"rollback","status":"failed"}',encoding='utf8')
            self.assertIsNone(cost_display.recent_cost(project,same,'balanced'))
            (folder/'자동보정이력.json').unlink()
            source.write_bytes(b'boundary B')
            changed = cost_display.settings_fingerprint(args,source,project)
            self.assertIsNone(cost_display.recent_cost(project,changed,'balanced'))
            (folder/'대지모델.skp').write_bytes(b'efgh')
            self.assertIsNone(cost_display.recent_cost(project,same,'balanced'))
            (folder/'대지모델.skp').write_bytes(b'changed')
            self.assertIsNone(cost_display.recent_cost(project,same,'balanced'))

    def test_cost_cli_preview_does_not_execute_model(self):
        with (
            patch.object(__main__,'_works',return_value=['A']),
            patch.object(__main__,'site_dir',return_value='workspace'),
            patch.object(__main__,'_work_file_raw',return_value='raw.dwg'),
            patch('jijeokdo.site3d.cost_display.settings_fingerprint',return_value='same'),
            patch('jijeokdo.site3d.cost_display.preview',return_value='previous') as previous,
            patch('jijeokdo.site3d.run.execute') as execute,
            redirect_stdout(io.StringIO()),
        ):
            __main__.main(['model','--worksdir','work','--pick','A','--detail-mode','full','--estimate-cost'])
            previous.assert_called_with('workspace','same','full')
            execute.assert_not_called()
            with self.assertRaisesRegex(SystemExit, '함께'):
                __main__.main(['model','--worksdir','work','--pick','A','--reopen','--estimate-cost'])
            execute.assert_not_called()

    def test_cost_tk_defaults_and_does_not_consume_auto_selection_for_preview(self):
        try:
            root = app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        flag = app.tk.BooleanVar(master=root,value=True)
        no = SimpleNamespace(get=lambda:False)
        view = SimpleNamespace(
            pick=SimpleNamespace(get=lambda:'A'), elements_off=lambda:['crosswalk'], pad3d=SimpleNamespace(get=lambda:'80'),
            shape3d=SimpleNamespace(get=lambda:'사각 여유(m)'), flat3d=no, photo3d=no,
            run=Mock(return_value=True), auto_rule_vars={'duplicate_derived_paint':flag}, show_auto_rules=lambda:None,
            refresh_auto_rules=lambda name:None,
        )
        view.do_model = app.App.do_model.__get__(view)
        with patch.object(app,'works',return_value=['A']),patch.object(app,'work_dir',return_value='workspace'):
            app.App._detail_panel(view,root,0)
            self.assertEqual(view.detail_mode.get(),'균형')
            view.detail_mode.set('전체 상세')
            view.b_detail_cost.invoke()
            args = view.run.call_args.args[0]
            self.assertEqual(args[args.index('--detail-mode')+1],'full')
            self.assertIn('--estimate-cost',args)
            self.assertTrue(flag.get())
            view.do_model()
            self.assertFalse(flag.get())

    def test_diagnostic_keeps_only_summary_geometry_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = diagnostics._cost_review(Path(tmp),{'metrics':{}},{
                'summary':{'beforeFaces':100,'afterFaces':75}, 'tiles':[{'id':'A','x':2,'y':3}],
                'merges':[{'path':['streets','walk_hd'],'polygons':[[[0,0,0]]],'x':2}],
            },[],[],[])
        self.assertEqual(report['planning']['tiles'][0]['id'],'A')
        self.assertNotIn('polygons',report['planning']['merges'][0])
        self.assertEqual(report['targets'],{'bytes':10,'expandedFaces':15})

    def test_cost_location_reconstruction_requires_input_and_recorded_adjustments(self):
        model = {'origin':[200000,500000,0],'buildings':[]}
        audit = {'modelHash':fingerprint(model)}
        summary = {'savedFaces':14,'repeatedPlacements':1,'mergedPairs':0,'protectionReasons':{}}
        tile = {'id':'1,0','x':300,'y':100,'savedFaces':14}
        archived = {'summary':summary,'tiles':[tile]}
        report = {'version':1,'mode':'balanced','checks':[{'name':'모델 입력·DXF 보존','ok':True}]}
        rebuilt = {**archived,'tileSize':200,'placements':[{'x':275,'y':180}]}
        with patch('jijeokdo.site3d.cost_plan.plan',return_value=rebuilt) as planner:
            self.assertEqual(diagnostics._rebuild_cost_locations(model,audit,report,archived),rebuilt)
            self.assertIsNone(diagnostics._rebuild_cost_locations({**model,'buildings':[1]},audit,report,archived))
            self.assertEqual(planner.call_count,1)
            changed = {**archived,'tiles':[{**tile,'savedFaces':0}]}
            self.assertIsNone(diagnostics._rebuild_cost_locations(model,audit,report,changed))
