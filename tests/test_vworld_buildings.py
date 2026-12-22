import json
import unittest
import urllib.request
from unittest.mock import patch

from jijeokdo.site3d import vworld_buildings as vb, vworld_geometry, vworld_view


class VWorldBuildingBridgeTest(unittest.TestCase):
    def setUp(self):
        self.model = dict(origin=[200000, 600000, 250], radius=220, buildings=[{}],
                          site=[[[0, 0], [10, 0], [10, 10]]], address='private-address')
        self.env = {'VWORLD_API_KEY': 'example'}

    def test_no_fetch_on_invalid_origin_empty_site_or_radius(self):
        with patch.object(vworld_view, 'capture') as capture:
            for overrides in (dict(origin=[float('nan'), 0, 0]), dict(buildings=[]),
                              dict(radius=float('nan')), dict(radius=-3), dict(origin=[])):
                r = vb.prepare({**self.model, **overrides}, self.env)
                self.assertEqual((r['status'], r['items']), ('held', []))
            capture.assert_not_called()

    def test_derive_margin_extent_in_metres(self):
        lon, lat, radius, _ = vb._location(dict(self.model, radius=None, nodes=[[3, 4, 0], [5, 12, 0]]))
        self.assertAlmostEqual(lon, 127)
        self.assertAlmostEqual(lat, 38)
        self.assertEqual(radius, 13)

    @patch.dict('sys.modules', {'DracoPy': object()})
    def test_provider_failure_does_not_expose_configuration(self):
        with patch.object(vworld_view, 'capture', side_effect=RuntimeError(self.env['VWORLD_API_KEY'])):
            r = vb.prepare(self.model, self.env)
        self.assertEqual(r['status'], 'held')
        self.assertNotIn(self.env['VWORLD_API_KEY'], json.dumps(r))

    @patch.dict('sys.modules', {'DracoPy': object()})
    def test_approved_viewer_handoff_only_keeps_geometry_payload(self):
        tiles = [dict(data=b'raw')]
        with patch.object(vworld_view, 'capture', return_value=tiles) as capture, \
             patch.object(vworld_geometry, 'prepare', return_value=dict(items=[])) as engine:
            r = vb.prepare(self.model, self.env)
        engine.assert_called_once_with(self.model, tiles)
        self.assertEqual(capture.call_args.kwargs['elevation'], 250)
        self.assertEqual((r['sourceType'], r['visibleTiles']), ('vworld', 1))
        self.assertNotIn('raw', json.dumps(r))
        self.assertIn('브이월드', r['credit'])

    def test_preview_only_opens_in_memory_site_page(self):
        def browse(url, new):
            self.assertTrue(url.startswith('http://localhost:'))
            self.assertNotIn(self.env['VWORLD_API_KEY'], url)
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as response:
                html = response.read().decode()
            self.assertIn('대지 경계', html)
            self.assertNotIn('__LOCATION__', html)
            self.assertNotIn(self.model['address'], html)
            self.assertNotIn('3dmap.kr', html)
            return True
        with patch.object(vb.webbrowser, 'open', side_effect=browse), \
             patch.object(vworld_view, 'capture') as capture:
            vb.preview(self.model, self.env)
        capture.assert_not_called()

    @patch.dict('sys.modules', {'DracoPy': object()})
    def test_large_area_keeps_original_extent_and_focuses_view(self):
        model = dict(self.model, radius=1500)
        with patch.object(vworld_view, 'capture', return_value=[{}]) as capture, \
             patch.object(vworld_geometry, 'prepare', return_value=dict(items=[])):
            result = vb.prepare(model, self.env)
        self.assertEqual(capture.call_args.args[2], 400)
        self.assertEqual(model['radius'], 1500)
        self.assertIn('400m', result['warnings'][0])

    def test_malformed_boundary_never_reaches_browser(self):
        with patch.object(vb.webbrowser, 'open') as browser:
            with self.assertRaises(ValueError):
                vb.preview(dict(self.model, site=[[[float('inf'), 0]]]), self.env)
            browser.assert_not_called()
