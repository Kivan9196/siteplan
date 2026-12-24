"""No login, application, network or installed CAD required."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Args
from unittest import TestCase
from unittest.mock import Mock, patch
import zipfile
import ezdxf
from jijeokdo import __main__ as cli, ngii, auto_topo as auto, disclosure, draw


class AutoTerrain(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root/'수치지형도'
        self.folder.mkdir()
        self.meta = {'bbox':[185950,548950,186050,549050]}
        self.codes = ['376081789','376081790']
        self.enterContext(patch.object(ngii,'codes_for',return_value=self.codes))
        self.lookup = self.enterContext(patch.object(ngii,'sheets_for',
            return_value=[dict(code=c) for c in self.codes]))
        self.browser = self.enterContext(patch.object(ngii,'open_browser',return_value=True))
        self.login = self.enterContext(patch.object(ngii,'logged_in',return_value=True))
        self.request = self.enterContext(patch.object(ngii,'request',side_effect=self.deliver))

    def sheet(self,where,code):
        path = Path(where)/('수치지도_'+code+'_2026.dxf')
        doc=ezdxf.new()
        doc.modelspace().add_point((1,1,3),dxfattribs={'layer':'F002'})
        doc.saveas(path)
        return path

    def deliver(self,need,where,form=None):
        for row in need:
            self.sheet(where,row['code'])
        return 'downloaded'

    def test_existing_skips_network(self):
        for code in self.codes:
            self.sheet(self.folder,code)
        self.assertTrue(auto.receive(self.root,self.meta))
        self.lookup.assert_not_called()
        self.browser.assert_not_called()

    def test_partial_resumes_after_login_and_preserves_original(self):
        first=self.sheet(self.folder,self.codes[0])
        content=first.read_bytes()
        self.login.side_effect=[False,True]
        with patch.object(auto.time,'sleep'):
            self.assertTrue(auto.receive(self.root,self.meta))
        self.assertEqual(self.request.call_args.args[0],[dict(code=self.codes[1])])
        self.assertEqual(first.read_bytes(),content)
        self.assertEqual(auto.available(self.folder),set(self.codes))
        self.assertEqual(self.login.call_count,2)

    def test_incomplete_and_pending(self):
        self.request.side_effect=['downloaded','requested']
        self.assertFalse(auto.receive(self.root,self.meta))
        self.assertFalse(auto.receive(self.root,self.meta))
        self.assertFalse(auto.receive(self.root,self.meta))
        self.assertEqual(self.request.call_count,2)
        self.assertEqual(json.loads((self.folder/'_신청.json').read_text('utf8'))[-1]['result'],'requested')

    def test_cancel_no_fabricated_coverage(self):
        self.request.side_effect=['cancelled']
        self.assertFalse(auto.receive(self.root,self.meta))
        self.assertFalse(auto.available(self.folder))
        self.assertEqual(len(list(self.folder.glob('*.dxf'))),0)

    def test_manual_zip_and_invalid_dxf(self):
        self.sheet(self.root,self.codes[0])
        local=self.sheet(self.folder,self.codes[1])
        (self.folder/'376081789.dxf').write_bytes(b'error')
        self.assertEqual(auto.available(self.folder),{self.codes[1]})
        with zipfile.ZipFile(self.folder/'map.zip','w') as z:
            for f in self.root.glob('*.dxf'):
                z.write(f,'files/'+f.name)
            z.writestr(local.name,b'duplicate')
        self.assertTrue(auto.receive(self.root,self.meta,automatic=False))
        self.browser.assert_not_called()

    def test_maintenance_never_submits(self):
        self.lookup.side_effect=ngii.PlatformOffline
        self.assertFalse(auto.receive(self.root,self.meta))
        self.browser.assert_not_called()
        self.request.assert_not_called()

    def test_sign_in_after_old_timeout_finishes_one_order(self):
        now = [0]
        self.login.side_effect = lambda: now[0] >= 242
        with patch.object(auto.time,'monotonic',side_effect=lambda:now[0]), \
             patch.object(auto.time,'sleep',side_effect=lambda n: now.__setitem__(0,now[0]+n)):
            self.assertTrue(auto.receive(self.root,self.meta))
        self.assertEqual(now[0],242)
        self.request.assert_called_once()

    def test_login_redirect_temporarily_loses_tab_and_browser(self):
        self.login.side_effect=[ValueError(),OSError(),False,True]
        with patch.object(ngii,'profile_port',return_value=None),patch.object(auto.time,'sleep'):
            self.assertTrue(auto.receive(self.root,self.meta))
        self.request.assert_called_once()

    def test_closed_browser_does_not_order(self):
        self.login.side_effect=ValueError()
        with patch.object(ngii,'profile_port',return_value=None),patch.object(auto.time,'sleep'):
            self.assertFalse(auto.receive(self.root,self.meta))
        self.request.assert_not_called()
        self.assertFalse((self.folder/'_신청.json').exists())

    def test_timeout_then_compare_retries_once_and_reuses(self):
        self.login.return_value=False
        with patch.object(auto.time,'monotonic',side_effect=[0,601]):
            self.assertFalse(auto.receive(self.root,self.meta))
        self.request.assert_not_called()
        self.login.return_value=True
        settings=dict(auto=True,birth='20000101',purpose='test',notice='saved',auto_submit=True)
        with patch.object(auto.preferences,'current',return_value=settings):
            for _ in range(2):
                auto.before_comparison(Args(auto_topo=True,compare_topo=True),self.root,self.meta)
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.kwargs['form']['notice'],'saved')
        self.assertEqual(auto.available(self.folder),set(self.codes))
        self.assertEqual(len(json.loads((self.folder/'_신청.json').read_text('utf8'))),1)

    def test_comparison_requires_both_switches_and_no_explicit_source(self):
        for args in [Args(compare_topo=True),Args(auto_topo=True),
                     Args(compare_topo=True,auto_topo=True,topo='local')]:
            auto.before_comparison(args,self.root,self.meta)
        self.lookup.assert_not_called()
        args=['build','--auto-topo','--compare-topo']
        with patch.object(disclosure,'permit',side_effect=[True,False]):
            self.assertTrue(disclosure.authorize(None,args))
        self.assertEqual(args,['build','--compare-topo'])
        with patch.object(cli,'cmd_build') as build:
            cli.main(['build','--auto-topo','--compare-topo'])
            self.assertTrue(build.call_args.args[0].auto_topo)

    def test_concurrent_window_cannot_send_another_order(self):
        def overlap(*a,**kw):
            self.assertFalse(auto.receive(self.root,self.meta))
            return self.deliver(*a,**kw)
        self.request.side_effect=overlap
        self.assertTrue(auto.receive(self.root,self.meta))
        self.request.assert_called_once()

    def test_declined_cancelled_or_pending_is_never_replayed_on_build(self):
        for result in ('cancelled','timeout','submitting','partial','requested'):
            (self.folder/'_신청.json').write_text(json.dumps(
                [dict(result=result,sheets=self.codes)]),'utf8')
            auto.before_comparison(Args(compare_topo=True,auto_topo=True),self.root,self.meta)
        self.browser.assert_not_called()
        self.request.assert_not_called()

    def test_lost_before_form_can_retry_but_uncertain_submission_cannot(self):
        settings=dict(auto=True,birth='20000101',purpose='test',notice='saved',auto_submit=True)
        self.request.side_effect=[ngii.LoginInterrupted(),OSError()]
        with patch.object(auto.preferences,'current',return_value=settings):
            for _ in range(3):
                self.assertFalse(auto.receive(self.root,self.meta))
        self.assertEqual(self.request.call_count,2)
        rows=json.loads((self.folder/'_신청.json').read_text('utf8'))
        self.assertEqual([r['result'] for r in rows],['login_interrupted','requested'])

    def test_interrupt_after_click_leaves_durable_guard(self):
        settings=dict(auto=True,birth='20000101',purpose='test',notice='saved',auto_submit=True)
        self.request.side_effect=KeyboardInterrupt()
        with patch.object(auto.preferences,'current',return_value=settings):
            with self.assertRaises(KeyboardInterrupt):
                auto.receive(self.root,self.meta)
            self.assertFalse(auto.receive(self.root,self.meta))
        self.request.assert_called_once()

    def test_mixed_scale_reuse_after_public_lookup(self):
        mixed=[self.codes[0],'37608012']
        self.lookup.return_value=[dict(code=c) for c in mixed]
        for code in mixed:
            self.sheet(self.folder,code)
        auto.before_comparison(Args(auto_topo=True,compare_topo=True),self.root,self.meta)
        self.request.assert_not_called()
        self.browser.assert_not_called()

    def test_optional_denial(self):
        args=['prepare','--auto-topo']
        with patch.object(disclosure,'permit',side_effect=[True,False]):
            self.assertTrue(disclosure.authorize(None,args))
        self.assertEqual(args,['prepare'])
        with patch.object(disclosure,'permit',return_value=False):
            self.assertFalse(disclosure.authorize(None,['topo']))

    def test_off_flat_and_network_failure(self):
        with patch.object(auto,'receive',side_effect=TimeoutError) as receive:
            for args in (Args(),Args(auto_topo=True,flat=True)):
                auto.after_save(args,self.root,self.meta)
            receive.assert_not_called()
            auto.after_save(Args(auto_topo=True),self.root,self.meta)
            receive.assert_called_once()

    def test_address_then_extend_uses_saved_extent(self):
        out=self.root/'작업본.dxf'
        def examine(folder,meta):
            self.assertEqual(Path(folder),self.root)
            self.assertEqual(meta,draw.get_meta(ezdxf.readfile(out)))
            return True
        with patch.object(cli.vworld,'geocode',return_value=(186000,549000,'example')), \
             patch.object(cli.vworld,'fetch_all',return_value=dict(parcel=[],zone=[],facil=[])), \
             patch.object(auto,'receive',side_effect=examine) as receive:
            cli.main(['prepare','--address','example','--out',str(out),'--radius','200','--auto-topo'])
            self.assertEqual(receive.call_args.args[1]['bbox'][0],185800)
            cli.main(['extend','--worksdir',str(self.root.parent),'--pick',self.root.name,
                      '--radius','350','--auto-topo'])
            self.assertEqual(receive.call_args.args[1]['bbox'][0],185650)
            self.assertEqual(receive.call_count,2)

    def test_selected_parcel_before_model(self):
        events=[]
        with patch('jijeokdo.parcel_run.prepare_run',return_value=([],self.meta,[])), \
             patch.object(auto,'receive',side_effect=lambda *a:events.append('terrain') or True), \
             patch('jijeokdo.site3d.run.execute',side_effect=lambda *a:events.append('model')):
            cli.main(['model','--worksdir',str(self.root),'--pick','new','--radius','300',
                      '--parcel-center','186000','549000','180','--pnus','test','--auto-topo'])
        self.assertEqual(events,['terrain','model'])


class DedicatedLogin(TestCase):
    def setUp(self):
        self.enterContext(patch.object(ngii,'_confirmed_page',None))
        self.pages=[dict(webSocketDebuggerUrl=k) for k in ('old','new')]
        self.enterContext(patch.object(ngii,'_pages',return_value=self.pages))

    def test_stale_popup_does_not_hide_success_and_correct_tab_is_used(self):
        bad,good,order=Mock(),Mock(),Mock()
        bad.js.side_effect=RuntimeError()
        good.js.side_effect=[ngii.BASE,False,True]
        order.js.return_value=ngii.BASE
        with patch('jijeokdo.shot3d._Tab',side_effect=[bad,good,order]) as connect:
            self.assertTrue(ngii.logged_in())
            self.assertIs(ngii._tab(),order)
            self.assertEqual(connect.call_args.args,('new',))
        bad.ws.close.assert_called_once()
        good.ws.close.assert_called_once()

    def test_signed_out_and_non_boolean_login_do_not_count(self):
        a,b=Mock(),Mock()
        a.js.side_effect=[ngii.BASE,False,False]
        b.js.side_effect=[ngii.BASE,False,'true']
        with patch('jijeokdo.shot3d._Tab',side_effect=[a,b]):
            self.assertFalse(ngii.logged_in())

    def test_closed_confirmed_tab_cannot_switch_to_another_page(self):
        ngii._confirmed_page='closed'
        with self.assertRaises(ngii.LoginInterrupted):
            ngii.request([],None)

    def test_delayed_application_page_only_opens_one_form(self):
        tab=Mock()
        tab.js.side_effect=[RuntimeError(),False,True,None,None]
        with TemporaryDirectory() as d, patch.object(ngii.time,'sleep'):
            result=ngii._request_in_tab(tab,[],d,None,'v1',lambda _:None,0)
        self.assertEqual(result,'timeout')
        self.assertEqual(sum(c.args[0].startswith('downloadMapData(')
                             for c in tab.js.call_args_list),1)

    def test_unavailable_page_never_opens_form(self):
        tab=Mock()
        tab.js.return_value=False
        with patch.object(ngii.time,'sleep'), self.assertRaises(ngii.LoginInterrupted):
            ngii._request_in_tab(tab,[],None,None,'v1',lambda _:None,0)
        self.assertFalse(any(c.args[0].startswith('downloadMapData(')
                             for c in tab.js.call_args_list))
