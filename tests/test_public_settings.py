"""Offline checks with disposable user profiles and generated DXF files."""
from datetime import date
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import patch
import ezdxf
from jijeokdo import preferences as p, templates, ngii


@unittest.skipUnless(os.name=='nt','Windows profile')
class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.secret=secrets.token_hex(16)
        self.enterContext(patch.dict(os.environ,LOCALAPPDATA=str(self.folder),
                                     JIJEOK_HOME=str(self.folder/'other'),VWORLD_API_KEY=self.secret))
        self.enterContext(patch.object(p,'_active',None))
        self.enterContext(patch.object(p,'problem',''))
        p.start()
        self.path=p.directory()/p.NAME

    def test_no_import(self):
        self.assertFalse(self.path.exists())
        self.assertFalse(p.current()['key'])
        self.assertNotIn('VWORLD_API_KEY',os.environ)
        self.assertEqual(Path(os.environ['JIJEOK_HOME']),p.directory())
        self.assertFalse(p.current()['auto'])
        self.assertIsNone(ngii.profile_port())

    def test_protection_reset_and_output(self):
        birth=date(2000,1,1).strftime('%Y%m%d')
        work=self.folder/'개인 작업'
        p.save(dict(key=self.secret,birth=birth,purpose='테스트 목적',auto=True,work=str(work)))
        data=self.path.read_bytes()
        for value in (self.secret,birth,'테스트 목적',str(work)):
            self.assertNotIn(value.encode(),data)
            self.assertNotIn(value,p.safe_message(value))
        p.start()
        self.assertEqual(p.current()['key'],self.secret)
        self.assertEqual(p.current()['birth'],birth)
        self.assertNotIn('VWORLD_API_KEY',p.public_env())
        self.assertEqual(p.location('work'),work)
        p.save(dict(p.current(),key='',auto=False))
        self.assertEqual(p.load()['birth'],'')
        self.assertEqual(p.load()['purpose'],'')
        self.assertNotIn('VWORLD_API_KEY',os.environ)
        p.reset()
        self.assertTrue(work.exists())
        self.assertFalse(self.path.exists())

    def test_damaged_profile_cannot_be_overwritten(self):
        self.path.write_bytes(b'corrupt')
        p.start()
        self.assertTrue(p.problem)
        self.assertNotIn('VWORLD_API_KEY',os.environ)
        with self.assertRaises(ValueError):
            p.save({})
        self.assertEqual(self.path.read_bytes(),b'corrupt')

    def test_reject_paths_and_invalid_input(self):
        for d in [dict(domain='https://localhost/?token=X'),dict(domain='https://user@localhost'),
                  dict(work=str(p.ROOT/'my-output')),dict(topo=str(p.ROOT)),dict(key='one two'),
                  dict(auto=True,birth='00000000',purpose='test'),dict(local_shp=True)]:
            with self.subTest(keys=list(d)),self.assertRaises(ValueError):
                p.save(d)

    def test_connection_never_echoes_key(self):
        with patch('urllib.request.build_opener') as mock:
            mock.return_value.open.side_effect=OSError(self.secret)
            with self.assertRaises(ValueError) as err:
                p.test_vworld(self.secret,'http://localhost')
            self.assertNotIn(self.secret,str(err.exception))
            self.assertEqual(mock.return_value.open.call_count,1)
        with patch('urllib.request.build_opener') as mock:
            mock.return_value.open.return_value=BytesIO(b'{"response":{"status":"OK"}}')
            self.assertIn('정상',p.test_vworld(self.secret,'http://localhost'))

    def test_ngii_rejects_another_session_and_host(self):
        folder=p.directory()/'국토정보_브라우저'
        folder.mkdir()
        (folder/'DevToolsActivePort').write_text('8700\n/devtools/browser/one')
        with patch('urllib.request.urlopen',return_value=BytesIO(
                b'{"webSocketDebuggerUrl":"ws://127.0.0.1:8700/devtools/browser/two"}')):
            self.assertIsNone(ngii.profile_port())
        unrelated=[dict(type='page',url=ngii.BASE+'.invalid/',webSocketDebuggerUrl='ws://127.0.0.1:8700/devtools/page/id')]
        with patch.object(ngii,'profile_port',return_value=8700),patch('urllib.request.urlopen',return_value=BytesIO(json.dumps(unrelated).encode())):
            with self.assertRaises(ValueError):
                ngii._tab()

    def test_builtin_and_user_frame(self):
        sample=templates.proof(p.validate({}))
        doc=ezdxf.readfile(sample)
        self.assertIn(templates.BUILTIN,doc.blocks)
        self.assertNotIn('LOGO',doc.blocks)
        source=self.folder/'drawing.dxf'
        custom=ezdxf.new('R2013')
        sheet=custom.blocks.new('A3')
        sheet.add_lwpolyline([(0,0),(420,0),(420,297),(0,297)],close=True)
        sheet.add_attdef('SITE',insert=(12,12),height=3)
        custom.modelspace().add_blockref('A3',(0,0))
        custom.saveas(source)
        original=source.read_bytes()
        options=dict(template=str(source),block='A3',factor=2,width=420,height=297,
                     frame=[10,10,410,280],tags=['SITE','','',''])
        val=p.save(options)
        self.assertEqual(val,p.load())
        target=ezdxf.readfile(templates.proof(val)).modelspace()
        ref=target.query('INSERT[name=="A3"]').first
        self.assertEqual(ref.dxf.xscale,2)
        self.assertEqual(ref.get_attrib_text('SITE'),'SAMPLE')
        self.assertTrue(templates.proof(p.validate(dict(options,block=templates.SPACE))).exists())
        for bad in [dict(frame=[15,10,12,8]),dict(block='missing'),dict(tags=['A','a','',''])]:
            with self.assertRaises(ValueError):
                p.save(dict(options,**bad))
        self.assertEqual(original,source.read_bytes())
        self.assertEqual(val,p.load())

    def test_window_keeps_masked_values_and_applies_workdir(self):
        from jijeokdo import app
        from jijeokdo.settings_ui import Settings
        try:
            root=app.tk.Tk()
        except app.tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.geometry('780x600')
        p.save(dict(key=self.secret,auto=True,birth=date(2000,1,1).strftime('%Y%m%d'),purpose='시험용'))
        ui=app.build_window(root)
        dlg=Settings(ui)
        for i in range(6):
            dlg.show(i)
            root.update_idletasks()
        self.assertEqual(len(dlg.pickers),6)
        initial=os.environ.get('SITEPLAN_3DM')
        for key in ['3dm','dwg']:
            dlg.pickers[key].current(1)
            dlg.pick_version(key)
        self.assertEqual(os.environ.get('SITEPLAN_3DM'),initial)
        self.assertIn('3DM 6',dlg.output_label['text'])
        self.assertIn('2010',dlg.output_label['text'])
        dlg.reset_versions()
        self.assertFalse(any(dlg.output_values().values()))
        dlg.pickers['3dm'].current(1)
        dlg.pick_version('3dm')
        self.assertEqual(dlg.get('key'),'')
        self.assertEqual(dlg.get('birth'),'')
        self.assertEqual(dlg.key(),self.secret)
        dest=self.folder/'new'
        dlg.vars['work'].set(str(dest))
        dlg.save()
        self.assertEqual(p.load()['key'],self.secret)
        self.assertEqual(p.load()['3dm'],'6')
        self.assertEqual(Path(app.work_dir()),dest)
        self.assertEqual(ui.pick.get(),'')
        self.assertTrue(ui.ex_3d.get() and ui.ex_aerial.get() and ui.ex_ole.get())
