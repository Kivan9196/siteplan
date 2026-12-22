import base64
import json
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

from jijeokdo.site3d import vworld_view as view


class ViewerTest(unittest.TestCase):
    def setUp(self):
        self.env = {'VWORLD_API_KEY': 'sample&<test>"', 'VWORLD_DOMAIN': 'http://localhost'}
        self.site = 127.0001, 37.5001, 330
        self.row = dict(url='https://cdn.vworld.kr/visible.b3dm?value=1', upAxis='Y',
                        transform=[int(i % 5 == 0) for i in range(16)])

    def test_registered_map_only_and_html_escaping(self):
        html = view.viewer_page(*self.site, self.env).decode('utf-8')
        self.assertIn('https://map.vworld.kr/js/webglMapInit.js.do?version=3.0', html)
        self.assertIn('new vw.CoordZ(127.0001,37.5001,760.0)', html)
        self.assertIn('width:100%;height:100%', html)
        self.assertIn('&amp;apiKey=sample%26%3Ctest%3E%22', html)
        self.assertNotIn(self.env['VWORLD_API_KEY'], html)
        self.assertNotIn('3dmap.kr', html)

    def test_camera_includes_site_elevation(self):
        html = view.viewer_page(*self.site, self.env, elevation=650).decode('utf-8')
        self.assertIn('new vw.CoordZ(127.0001,37.5001,1410.0)', html)
        with self.assertRaises(view.ViewerError):
            view.viewer_page(*self.site, self.env, elevation=float('inf'))

    def test_no_browser_for_invalid_setup(self):
        with patch.object(view, '_open_browser') as open_browser:
            for args, env in [(self.site, {}), (self.site, dict(self.env, VWORLD_DOMAIN='https://example.org')),
                              ((0, 0, 200), self.env), ((127, 37, float('nan')), self.env),
                              ((127, 37, 10001), self.env), ((127, 37, 0), self.env)]:
                with self.assertRaises(view.ViewerError):
                    view.capture(*args, env)
            open_browser.assert_not_called()

    def test_memory_page_random_route_no_cache_or_folder_listing(self):
        event = threading.Event()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with view.local_page(b'html', event) as url:
            host = urllib.parse.urlparse(url).netloc
            address = url.replace('localhost', '127.0.0.1')
            for request in [urllib.request.Request(address.rsplit('/', 1)[0] + '/', headers={'Host': host}),
                            urllib.request.Request(address, headers={'Host': 'example.org'})]:
                with self.assertRaises(urllib.error.HTTPError) as err:
                    opener.open(request, timeout=3)
                self.assertEqual(err.exception.code, 404)
                err.exception.close()
                self.assertFalse(event.is_set())
            with opener.open(urllib.request.Request(address, headers={'Host': host}), timeout=3) as page:
                self.assertEqual(page.headers['Cache-Control'], 'no-store')
                self.assertEqual(page.headers['Referrer-Policy'], 'origin')
                self.assertEqual(page.read(), b'html')
            self.assertTrue(event.wait(1))

    def test_only_official_3d_responses_are_kept(self):
        tab = view._ViewerTab.__new__(view._ViewerTab)
        tab.n = 0
        tab.ws = Mock()
        tab.responses = {}
        events = []
        for index, pair in enumerate([(200, self.row['url']), (403, 'https://cdn.vworld.kr/a.b3dm'),
                                      (200, 'https://other-vworld.kr/a.b3dm'),
                                      (200, 'https://cdn.vworld.kr/image.jpg')]):
            status, url = pair
            event = dict(requestId=str(index), response=dict(status=status, url=url))
            events.append(json.dumps(dict(method='Network.responseReceived', params=event)))
        tab.ws.recv.side_effect = events + [json.dumps(dict(id=1, result={}))]
        tab.call('Page.enable')
        self.assertEqual(tab.responses, {self.row['url']: '0'})

    @patch.object(view.time, 'sleep')
    def test_frames_must_stabilize_at_requested_camera(self, _):
        tab = Mock()
        frame = dict(lon=127.0001, lat=37.5001, height=760.5, ready=True, rows=[self.row])
        altered = dict(frame, rows=[dict(self.row, upAxis='Z')])
        tab.js.side_effect = [None, dict(frame, lon=126), frame, dict(frame, ready=False),
                              frame, altered, frame, frame]
        self.assertEqual(view._stable_rows(tab, view._camera(*self.site), 3), [self.row])
        self.assertEqual(tab.js.call_count, 8)
        with self.assertRaises(view.ViewerError):
            view._stable_rows(tab, view._camera(*self.site), 0)

    def test_match_visible_response_without_forwarding_url(self):
        tab = Mock(responses={self.row['url']: 'one', 'unused': 'two'})
        tab.call.return_value = dict(body=base64.b64encode(b'b3dmtest').decode(), base64Encoded=True)
        result = view._read_visible(tab, [self.row])
        self.assertEqual(result, [dict(data=b'b3dmtest', upAxis='Y', transform=self.row['transform'])])
        tab.call.assert_called_once_with('Network.getResponseBody', requestId='one')
        for row in [dict(self.row, transform=[float('inf')] * 16),
                    dict(self.row, upAxis='?'), dict(self.row, url='unknown')]:
            with self.assertRaises(view.ViewerError):
                view._read_visible(tab, [row])
        tab.call.return_value = dict(base64Encoded=False, body='notice')
        with self.assertRaises(view.ViewerError):
            view._read_visible(tab, [self.row])

    def test_other_errors_do_not_leak_keys(self):
        with patch.object(view, 'local_page', side_effect=OSError(self.env['VWORLD_API_KEY'])):
            with self.assertRaises(view.ViewerError) as err:
                view.capture(*self.site, self.env)
            self.assertNotIn(self.env['VWORLD_API_KEY'], str(err.exception))
            self.assertTrue(err.exception.__suppress_context__)
