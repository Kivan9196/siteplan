"""Closed two-segment plan lines are invalid in Rhino 8."""
from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless


@skipUnless(find_spec('rhino3dm'), 'rhino3dm required')
class PlanLines(TestCase):
    def setUp(self):
        from jijeokdo.site3d.rhino_direct import Site
        self.site = Site()
        self.layer = '11_계획도로'
        self.a, self.b = [1., 2., 3.], [4., 6., 5.]

    def test_exact_retrace_saved_with_unique_endpoints_and_lift(self):
        import rhino3dm as rh
        pts = [self.a, self.a, self.b, self.a]
        before = deepcopy(pts)
        self.site.line(self.layer, pts, .12)
        self.assertEqual(pts, before)
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'plan.3dm'
            stats = self.site.finish(target, 'mm')
            doc = rh.File3dm.Read(str(target))
        self.assertEqual(stats['retracedPlanLines'], 1)
        self.assertEqual(len(doc.Objects), 1)
        obj, = doc.Objects
        self.assertEqual(doc.Layers[obj.Attributes.LayerIndex].Name, self.layer)
        self.assertTrue(obj.Geometry.IsValid)
        self.assertEqual(tuple(obj.Geometry.PointAtStart), (1000, 2000, 3120))
        self.assertEqual(tuple(obj.Geometry.PointAtEnd), (4000, 6000, 5120))

    def test_preserve_nonzero_3d_return_and_true_closed_polygon(self):
        self.site.line(self.layer, [self.a, self.b, [1., 2., 3.001]])
        self.site.line(self.layer, [self.a, self.b, [6., 1., 4.], self.a])
        self.assertEqual(self.site.stats['retracedPlanLines'], 0)
        opened, closed = self.site.doc.Objects
        self.assertEqual(opened.Geometry.PointCount, 3)
        self.assertEqual(closed.Geometry.PointCount, 4)

    def test_other_layers_do_not_silently_repair_invalid_paths(self):
        with self.assertRaisesRegex(ValueError, 'Rhino 개체 오류'):
            self.site.line('04_사업대지', [self.a, self.b, self.a])
