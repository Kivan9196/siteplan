"""Installed Rhino selection, archive constraints and safe launch behavior."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jijeokdo import installed, rhino_versions as versions
from jijeokdo.site3d import rhino_export


class RhinoChoiceTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.builds = {}
        self.files = []
        self.enterContext(patch.dict(os.environ, SITEPLAN_RHINO='', SITEPLAN_3DM=''))
        self.enterContext(patch.object(versions, '_mcneel', return_value=[]))
        self.enterContext(patch.object(installed, 'candidates', return_value=self.files))
        self.enterContext(patch.object(installed, 'version', side_effect=self.builds.get))

    def add(self, name, build):
        path = self.root / name / 'System' / 'Rhino.exe'
        path.parent.mkdir(parents=True)
        path.touch()
        self.builds[path] = build
        self.files.append(path)
        return path

    def test_build_preference_explicit_and_missing(self):
        older = self.add('Rhino 8', (7, 24))
        self.add('another', (8, 1))
        selected = self.add('newest', (8, 4))
        future = self.add('unsupported', (11, 2))
        self.files.append(selected)
        self.add('unknown', ())
        rows = versions.discover()
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({r['label'] for r in rows}), len(rows))
        self.assertEqual(versions.resolve()['path'], str(selected))
        self.assertEqual(versions.target(), 8)
        os.environ['SITEPLAN_RHINO'] = str(future)
        with self.assertRaises(ValueError):
            versions.target()
        self.files.remove(older)  # outside all default installation folders
        os.environ['SITEPLAN_RHINO'] = str(older)
        self.assertEqual(versions.target(), 7)
        os.environ['SITEPLAN_3DM'] = '6'
        self.assertEqual(versions.target(), 6)
        os.environ['SITEPLAN_3DM'] = '8'
        with self.assertRaises(ValueError):
            versions.target()
        older.unlink()
        with self.assertRaises(ValueError):
            versions.resolve()

    def test_no_installation(self):
        self.assertIsNone(versions.resolve())
        self.assertEqual(versions.target(), 8)
        self.assertEqual(versions.format_for(None, '6'), 6)
        for invalid in ('5', '9', '80', 'x'):
            with self.assertRaises(ValueError):
                versions.format_for(None, invalid)
        with patch.object(rhino_export.subprocess, 'Popen') as launch:
            rhino_export.open_result(self.root/'a.3dm')
            launch.assert_not_called()

    def test_only_compatible_host_is_started(self):
        exe = self.add('host', (7, 0))
        model = self.root/'a.3dm'
        with patch.object(versions, 'archive', side_effect=[8, 6]), \
                patch.object(rhino_export.subprocess, 'Popen') as launch:
            rhino_export.open_result(model)
            launch.assert_not_called()
            rhino_export.open_result(model)
            self.assertEqual(launch.call_args.args[0], [str(exe), str(model)])
