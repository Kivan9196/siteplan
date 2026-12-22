from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import importlib.util
import numpy as np

from jijeokdo import app, __main__
from jijeokdo.site3d import rhino_export as export


class OutputTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / '대지모델.skp'
        self.src.write_bytes(b'source')

    def test_repeated_export_preserves_previous(self):
        def worker(source, staged):
            staged.write_bytes(b'new')
            return {'objects': 1, 'layers': 1}
        dest = self.src.with_suffix('.3dm')
        dest.write_bytes(b'old')
        with patch.object(export, '_worker', side_effect=worker):
            other = export.export(self.src)
        self.assertEqual(other.parent, self.src.parent)
        self.assertEqual(other.read_bytes(), b'new')
        self.assertEqual(dest.read_bytes(), b'old')
        self.assertEqual(self.src.read_bytes(), b'source')

    def test_source_change_or_worker_failure_never_publishes(self):
        def changed(source, target):
            target.write_bytes(b'staged')
            source.write_bytes(b'edited')
            return {'objects': 1}
        for fail in (changed, ValueError('invalid')):
            with patch.object(export, '_worker', side_effect=fail), self.assertRaises(ValueError):
                export.alongside(SimpleNamespace(rhino=True), self.src)
            self.assertEqual(list(self.src.parent.iterdir()), [self.src])

    def test_optional_cli(self):
        with patch.object(export, 'export') as worker:
            export.alongside(SimpleNamespace(), self.src)
            worker.assert_not_called()
            __main__.main(['rhino', '--skp', str(self.src)])
            worker.assert_called_once_with(str(self.src))
        with patch.object(__main__, 'cmd_model') as cmd:
            __main__.main(['model', '--worksdir', '.', '--pick', 'A', '--rhino'])
            self.assertTrue(cmd.call_args.args[0].rhino)

    def test_window_options(self):
        root = app.tk.Tk()
        self.addCleanup(root.destroy)
        root.geometry('760x690')
        with patch.object(app.App,'refresh'), patch.object(app,'works',return_value=[]), patch('jijeokdo.sketchup_versions.resolve',return_value={'version':2026}):
            view = app.build_window(root)
        root.update_idletasks()
        self.assertEqual(app.rhino_args(view), ['--rhino'])
        view.rhino.set(app.OUTPUT_FORMATS[2])
        self.assertEqual(app.rhino_args(view), [])
        btn = view.b_rhino
        self.assertLessEqual(btn.winfo_rootx()+btn.winfo_width(),root.winfo_rootx()+root.winfo_width())
        with patch.object(app.filedialog, 'askopenfilename', return_value=str(self.src)), patch.object(view,'run') as run:
            btn.invoke()
            self.assertEqual(run.call_args.args[0], ['rhino','--skp',str(self.src)])
        with patch.object(app.filedialog, 'askopenfilename', return_value=''), patch.object(view,'run') as run:
            btn.invoke()
            run.assert_not_called()


@skipUnless(importlib.util.find_spec('rhino3dm'), 'Rhino output dependency not installed')
class GeometryTest(TestCase):
    def setUp(self):
        from jijeokdo.site3d import rhino_writer
        self.w = rhino_writer

    def test_rhino8_closed_courtyard_round_trip(self):
        r = self.w.rh
        d = r.File3dm()
        d.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
        rings = [[(100,200),(100,500),(500,500),(500,200)],
                 [(210,310),(260,310),(260,360),(210,360)]]
        solid = self.w.extrusion(rings, -500, 12500)
        d.Objects.AddExtrusion(solid)
        with TemporaryDirectory() as tmp:
            path = str(Path(tmp)/'중정.3dm')
            self.assertTrue(d.Write(path, 8))
            saved = r.File3dm.Read(path)
            self.assertEqual(saved.ArchiveVersion, 80)
            self.assertEqual(saved.Settings.ModelUnitSystem, r.UnitSystem.Millimeters)
            item = next(iter(saved.Objects))
            g = item.Geometry
            self.assertTrue(g.IsSolid and g.IsValid)
            self.assertEqual(g.ProfileCount, 2)
            self.assertEqual(tuple(g.Profile3d(1,0).GetBoundingBox(True).Min),(210,310,-500))
            self.assertAlmostEqual(g.GetBoundingBox(True).Max.Z,12000)

    def test_no_zero_height_or_collapsed_profile(self):
        self.assertIsNone(self.w.extrusion([[(0,0),(1,1),(2,2)]],0,3))
        self.assertIsNone(self.w.extrusion([],0,0))

    def test_branch_and_duplicate_edges(self):
        a,b,c,d = range(4)
        paths = list(self.w.chains([(a,b),(b,c),(b,d)]))
        self.assertEqual(len(paths),3)
        self.assertEqual(list(self.w.chains([(a,b),(b,a)])), [[a,b],[b,a]])

    def test_block_preserves_scale_rotation_and_inch_origin(self):
        matrix = np.array([[0.,-2,0,5],[2,0,0,-3],[0,0,2,6],[0,0,0,1]])
        xf = self.w.block_transform(matrix)
        self.assertEqual(xf.M01, -2)
        self.assertAlmostEqual(xf.M03,127.)
        self.assertAlmostEqual(xf.M13,-76.2)
        self.assertAlmostEqual(xf.M23,152.4)
