"""Source-only distribution, permissions and Seoul fallback regression checks."""
import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock
from jijeokdo import disclosure
from tools.install_source import inventory, lock

ROOT=Path(__file__).resolve().parents[1]


class SourceRelease(unittest.TestCase):
    def test_downloads_pinned_without_executable_asset(self):
        parts=json.loads((ROOT/'dependencies.json').read_text('utf8'))
        setup=(ROOT/'setup.bat').read_text('utf8')
        self.assertIn(parts[0]['url'].replace('%','%%'),setup)
        self.assertIn(parts[0]['sha256'],setup)
        self.assertIn('Get-FileHash',setup)
        self.assertLess(setup.index('Get-FileHash'),setup.index('tar.exe'))
        self.assertEqual(32,lock(parts).count('--hash=sha256:'))
        self.assertNotIn('ExecutionPolicy',setup)
        for field,wrong in [('url','https://example.org/new.whl'),('sha256','0'*63)]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                lock([*parts[:-1],{**parts[-1],field:wrong}])

    def test_runtime_inventory(self):
        with tempfile.TemporaryDirectory() as home:
            d=Path(home)
            (d/'lib').mkdir()
            f=d/'lib'/'sample.py'
            f.write_text('first')
            before=inventory(d)
            self.assertIn('lib/sample.py',before)
            (d/'.ready').write_text('created')
            (d/'test.pyc').write_bytes(b'x')
            self.assertEqual(before,inventory(d))
            f.write_text('longer')
            self.assertNotEqual(before,inventory(d))
            f.unlink()
            self.assertNotEqual(before,inventory(d))

    def test_no_imagemath_or_native_math_import(self):
        for p in (ROOT/'jijeokdo').rglob('*.py'):
            tree=ast.parse(p.read_text('utf-8-sig'))
            for node in ast.walk(tree):
                if isinstance(node,(ast.ImportFrom,ast.Import)):
                    for k in [getattr(node,'module','') or '']+[n.name for n in node.names]:
                        self.assertFalse({'ImageMath','_imagingmath'}.intersection(k.split('.')),p.name)

    def test_map_permission_mentions_rights(self):
        parent=SimpleNamespace()
        parent.winfo_toplevel=lambda:parent
        with patch.object(disclosure.messagebox,'askyesno',return_value=False) as ask:
            self.assertFalse(disclosure.permit(parent,'map'))
            self.assertIn('저장·가공 근거',ask.call_args.args[1])
            self.assertEqual(ask.call_args.kwargs['default'],'no')
            self.assertEqual(parent._network_choices,set())


class SeoulSources(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.path=self.root/'작업/_지형자료/seoul_OA22241/seoul2.zip'
        self.path.parent.mkdir(parents=True)
        spec=importlib.util.spec_from_file_location('seoul_test',ROOT/'jijeokdo/site3d/seoul.py')
        self.seoul=importlib.util.module_from_spec(spec)
        config=SimpleNamespace(AREA=None, OUT=self.root, home=lambda:self.root)
        # Restoring all of sys.modules drops freshly imported native modules
        # (including NumPy). Only replace the local configuration stub.
        missing=object()
        previous=sys.modules.get('site_data',missing)
        sys.modules['site_data']=config
        try:
            spec.loader.exec_module(self.seoul)
        finally:
            if previous is missing:
                sys.modules.pop('site_data',None)
            else:
                sys.modules['site_data']=previous
        self.seoul.CHECKSUM=hashlib.sha256(b'valid').hexdigest()

    def test_local_validated_without_network(self):
        with patch.object(self.seoul.requests,'post') as post:
            self.path.write_bytes(b'valid')
            self.assertEqual(self.seoul.archive(),self.path)
            self.path.write_bytes(b'user')
            with self.assertRaisesRegex(self.seoul.SeoulSourceError,'보존'):
                self.seoul.archive()
            self.assertEqual(self.path.read_bytes(),b'user')
            post.assert_not_called()

    def test_maintenance_and_non_zip_not_cached(self):
        for code,body,cause in [(503,b'','503'),(200,b'<html>','원본과')]:
            response=MagicMock()
            response.status_code=code
            response.iter_content.return_value=[body]
            with patch.object(self.seoul.requests,'post') as post:
                post.return_value.__enter__.return_value=response
                with self.assertRaisesRegex(self.seoul.SeoulSourceError,cause):
                    self.seoul.archive()
                self.assertEqual(post.call_count,1)
                self.assertFalse(self.path.exists())

    def test_download_verified_then_reused(self):
        with patch.object(self.seoul.requests,'post') as post:
            response=post.return_value.__enter__.return_value
            response.status_code=200
            response.iter_content.return_value=[b'va',b'lid']
            self.assertEqual(self.seoul.archive().read_bytes(),b'valid')
            self.assertEqual(self.seoul.archive(),self.path)
            self.assertEqual(post.call_count,1)
