"""Release boundaries, using only disposable files and mocked user choices."""
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from jijeokdo import disclosure as d, preferences, __main__, ngii
from tools import package_windows as pack


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.parent=SimpleNamespace()
        self.parent.winfo_toplevel=lambda:self.parent

    def test_saved_key_stays_in_the_profile(self):
        from jijeokdo import vworld
        from jijeokdo.site3d import run
        import secrets
        marker=secrets.token_hex(18)
        with patch.dict(os.environ,VWORLD_API_KEY=marker),patch.object(preferences,'_active',None):
            preferences.activate(dict(preferences.defaults(),key=marker))
            self.assertNotIn('VWORLD_API_KEY',os.environ)
            self.assertNotIn(marker,preferences.public_env().values())
            self.assertEqual(vworld._key(),marker)
            self.assertEqual(run._vworld_env()['VWORLD_API_KEY'],marker)
            preferences.activate(preferences.defaults())
            with self.assertRaises(vworld.VWorldError):
                vworld._key()

    def test_log_scrubs_path_variants_and_short_purpose(self):
        path=str(Path(tempfile.gettempdir())/'HiddenProject')
        profile=dict(preferences.defaults(),purpose='설계',work=path)
        with patch.object(preferences,'_active',profile):
            for label in [path,path.upper(),path.replace('\\','/'),path.replace('\\','\\\\')]:
                value=preferences.safe_message(label+' 설계 domain=private.example&api_key=sentinel')
                for token in ['hiddenproject','설계','private.example','sentinel']:
                    self.assertNotIn(token,value.casefold())

    def test_log_redacts_the_complete_key_before_overlapping_form_values(self):
        import secrets
        key=secrets.token_hex(15)
        with patch.object(preferences,'_active',dict(preferences.defaults(),purpose=key[:3],key=key)):
            self.assertEqual(preferences.safe_message(key),'[숨김]')

    def test_cancel_embedding_does_not_launch_automation(self):
        from jijeokdo import app
        from unittest.mock import Mock
        ui=SimpleNamespace(out_dir='sample',run=Mock())
        with patch.object(app.messagebox,'askokcancel',return_value=False) as ask:
            app.App.do_embed(ui)
            self.assertIn('클립보드',ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs['default'],'cancel')
            ui.run.assert_not_called()

    def test_manual_embed_never_overwrites_user_dwg(self):
        from jijeokdo import embed
        def converter(source,folder):
            f=Path(folder)/'sample.dwg'
            f.write_bytes(b'converted')
            return str(f)
        with tempfile.TemporaryDirectory() as root,patch.object(__main__,'load_cfg',return_value={}), \
             patch.object(embed,'gstarcad_selected',return_value=True),patch.object(embed,'gstarcad_running',return_value=False), \
             patch.object(embed,'items_from_dxf',return_value=[{}]),patch.object(__main__.draw,'to_dwg',side_effect=converter), \
             patch.object(embed,'embed_output',side_effect=[0,1]):
            (Path(root)/'sample.dxf').write_bytes(b'input')
            original=Path(root)/'sample.dwg'
            original.write_bytes(b'edited')
            for count in (0,1):
                self.assertEqual(__main__.cmd_embed(SimpleNamespace(out=root)),0 if count else 6)
                self.assertEqual(original.read_bytes(),b'edited')
                self.assertEqual(len(list(Path(root).glob('*.dwg'))),1+count)

    def test_external_image_is_not_copied_to_clipboard(self):
        import ezdxf
        from jijeokdo import embed
        im=SimpleNamespace(image_def=SimpleNamespace(dxf=SimpleNamespace(filename='../outside.png')))
        drawing=SimpleNamespace(modelspace=lambda:SimpleNamespace(query=lambda kind:[im]))
        with patch.object(ezdxf,'readfile',return_value=drawing):
            with self.assertRaisesRegex(ValueError,'같은 폴더'):
                embed.items_from_dxf('sample/test.dxf',{})

    def test_optional_categories_and_decline(self):
        with patch.object(d.messagebox,'askyesno',side_effect=[False,True,False]) as ask:
            self.assertFalse(d.authorize(self.parent,['prepare']))
            self.assertTrue(d.authorize(self.parent,['prepare']))
            self.assertFalse(d.authorize(self.parent,['model']))
            self.assertEqual(ask.call_count,3)
            self.assertEqual(self.parent._network_choices,{'map'})
            self.assertTrue(all(row.kwargs['default']=='no' for row in ask.call_args_list))

    def test_local_routes(self):
        for args in (['model','--reopen'],['model','--estimate-cost'],['diagnose'],['rhino-only'],
                     ['apply-building-glb'],['rollback-auto'],['model','--reopen','--ortho','map.tif']):
            self.assertEqual(d.scopes(args),[])
        self.assertEqual(d.scopes(['model','--reopen','--ngii-ortho']),['ngii'])
        self.assertIn('map',d.scopes(['apply-actual','--query-outlines']))

    def test_service_permission_does_not_allow_storage(self):
        self.parent._network_choices={'preview','map','model'}
        with patch.object(d.messagebox,'askyesno',return_value=False) as ask:
            for args in (['build','--aerial'],['build','--shot3d'],['model','--vworld-buildings'],
                         ['apply-vworld-buildings']):
                self.assertFalse(d.authorize(self.parent,args))
            self.assertTrue(d.authorize(self.parent,['model','--photo']))
            self.assertEqual(ask.call_count,4)

    def test_cli_storage_requires_explicit_choice(self):
        with patch.object(preferences,'start') as start:
            for args in (['apply-vworld-buildings','--folder','.'],['build','--aerial'],
                         ['model','--vworld-buildings','--worksdir','.','--pick','sample']):
                with self.subTest(args=args),redirect_stderr(StringIO()) as msg,self.assertRaises(SystemExit):
                    __main__.main(args)
                self.assertIn('--confirm-data-rights',msg.getvalue())
            start.assert_not_called()

    def test_no_automatic_third_party_agreement(self):
        tab=SimpleNamespace(call=lambda *a,**k:None,ws=SimpleNamespace(close=lambda:None))
        scripts=[]
        def evaluate(js):
            scripts.append(js)
            if "typeof downloadMapData==='function'" in js:
                return True
            return ngii.BASE if js=='location.origin' else None
        tab.js=evaluate
        with tempfile.TemporaryDirectory() as temp,patch.object(ngii,'_tab',return_value=tab),patch('time.sleep'):
            ngii.request([],temp,dict(brthdy='20000101',purpose='테스트'),wait=0,log=lambda msg:None)
            self.assertEqual(list(Path(temp).iterdir()),[])
        code='\n'.join(scripts)
        self.assertIn('onBrthdy',code)
        for forbidden in ('.click(','.checked','동의합니다','.submit('):
            self.assertNotIn(forbidden,code)

    @unittest.skipUnless(os.name=='nt','Windows profile')
    def test_legacy_form_not_opted_in(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,LOCALAPPDATA=tmp):
            path=preferences.directory()/preferences.NAME
            path.parent.mkdir()
            values=dict(preferences.defaults(),version=1,auto=True,birth='20000101',purpose='test')
            path.write_bytes(preferences.crypt(json.dumps(values).encode()))
            self.assertFalse(preferences.load()['auto'])
            self.assertEqual(preferences.load()['birth'],'')

    def test_credit_notice_without_personal_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            d.credits(tmp,model=True)
            f=next(Path(tmp).glob('*.txt'))
            value=f.read_text('utf-8-sig')
            self.assertIn('브이월드',value)
            self.assertIn('WorldCover',value)
            self.assertIn('Copernicus',value)
            self.assertNotIn(tmp,value)
            f.write_text('edited','utf8')
            d.credits(tmp)
            self.assertEqual(f.read_text('utf8'),'edited')

    def test_build_contains_only_project_files(self):
        payload=dict(pack.payload())
        for item in ['LICENSE','PRIVACY.md','THIRD_PARTY_NOTICES.md','dependencies.json']:
            self.assertTrue(payload[item])
        self.assertIn(b'Permission is hereby granted',payload['LICENSE'])
        self.assertFalse(any(x.lower().endswith(('.dll','.pyd','.exe','.zip','.ttf','.whl','.dat','.pfb')) for x in payload))
        rows=pack.lock()
        self.assertEqual(len(rows),33)
        for r in rows:
            self.assertIn(r['source'],payload['THIRD_PARTY_NOTICES.md'].decode())

    def test_bad_distribution_url_or_digest(self):
        for field,bad in [('url','http://invalid.example/a.whl'),('sha256','0'),('size',-1)]:
            rows=pack.lock()
            rows[1][field]=bad
            with patch.object(pack.json,'loads',return_value=rows),self.assertRaises(ValueError):
                pack.lock()

    def test_declined_prepare_never_records_a_work_address(self):
        from jijeokdo import app
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp,patch.object(app,'work_dir',return_value=temp), \
             patch.object(app,'save_memo') as save,patch.object(d,'authorize',return_value=False):
            view=SimpleNamespace(_can_run=lambda:True,addr=Mock(),name=Mock(),open_sites=Mock(),
                                 _work_radius=lambda:200,pending=None,new_pick=None,runner=Mock())
            view.addr.get.return_value='가상 주소'
            view.name.get.return_value='example'
            view.open_sites.get.return_value=False
            view.run=lambda *args:app.App.run(view,*args)
            app.App.do_prepare(view)
            save.assert_not_called()
            view.runner.start.assert_not_called()
            self.assertEqual((view.pending,view.new_pick),(None,None))
            view.run=Mock(return_value=True)
            app.App.do_prepare(view)
            save.assert_called_once_with('example',addr='가상 주소')
            self.assertEqual(view.pending,('example',200))

    def test_command_log_hides_location_and_project_values(self):
        from jijeokdo.app import _log_args
        text=_log_args(['model','--address','비공개 주소','--pick','project-dir','--parcel-center','1234.5','54321',
                        '200','--pnus','1234567890123456789','--out=classified','--ortho','a.tif','b.tif','--rhino-only'])
        self.assertIn('--rhino-only',text)
        for term in ['비공개','project-dir','1234','54321','classified','.tif']:
            self.assertNotIn(term,text)

    def test_refresh_rejects_external_call(self):
        from jijeokdo.site3d import refresh_ui
        from unittest.mock import Mock
        obj=SimpleNamespace(spec=lambda:(0,'','',False),owner=Mock(),invalidate=Mock())
        with patch.object(refresh_ui.messagebox,'askyesno',return_value=False):
            refresh_ui.Revisions.fetch(obj)
        obj.owner.launch.assert_not_called()
        obj.invalidate.assert_not_called()

    def test_declined_refresh_cache_miss_does_not_go_online(self):
        from jijeokdo.site3d import refresh
        with patch.object(refresh,'project_of'),patch.object(refresh,'hashes'),patch.object(refresh,'query_key'), \
             patch.object(refresh,'recent',return_value=None),patch.object(refresh.subprocess,'run') as run:
            with self.assertRaisesRegex(ValueError,'외부 조회'):
                refresh.preview(Path('.'),Path('.'),'roads',reuse=True,allow_network=False)
            run.assert_not_called()

    def test_pinned_client_dependency(self):
        from importlib.metadata import version
        client=next(row for row in pack.lock() if row['name']=='aiohttp')
        self.assertEqual(version('aiohttp'),client['version'])
