import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jijeokdo.site3d import glb_replay


class GLBReplayTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.old = self.root / '20261103_100000_000001'
        self.old.mkdir()
        self.original = {
            'model.json': b'{"buildings":[],"glbBuildings":{"items":[{"obsolete":true}]}}',
            'input.json': b'{"center":[0,0],"bounds":[-1,-1,1,1],"costSettingsFingerprint":"old"}',
            'ground.png': b'ground', 'land.png': b'land', '대지모델.skp': b'user-edited',
            'reopened.pass': b'', '자동보정이력.json': b'old history',
        }
        for name, data in self.original.items():
            (self.old / name).write_bytes(data)
        self.picked = self.root / 'requested.glb'
        self.glb = dict(items=[{'index': 0}], status='applied', reason='prepared', sha256='a' * 64)

    def _render(self, stage, data, spec, exe, template, verify):
        self.assertFalse(verify)
        self.assertEqual(stage.parent, self.root)
        self.assertEqual(data['glbBuildings'], self.glb)
        self.assertEqual(spec['detailMode'], 'full')
        self.assertFalse((stage / '자동보정이력.json').exists())
        self.assertFalse((stage / '대지모델.skp').exists())
        self.assertEqual((stage / 'ground.png').read_bytes(), b'ground')
        (stage / '대지모델.skp').write_bytes(b'rendered')
        (stage / '대지지형_3D.dxf').write_bytes(b'dxf')
        return dict(version='2026', glbBuildings=dict(applied=1)), None

    def test_sibling_is_published_once_initial_snapshot_and_reopen_are_valid(self):
        with (patch.object(glb_replay, 'prepare', return_value=self.glb),
              patch.object(glb_replay.run, '_application', return_value=('exe', 'template')),
              patch.object(glb_replay.run, '_render', side_effect=self._render),
              patch.object(glb_replay.run, '_write_city_diagnostic') as audit,
              patch.object(glb_replay.run, '_open_live') as view):
            result = glb_replay.replay(self.old, self.picked, no_view=True)
        self.assertNotEqual(result, self.old)
        self.assertEqual(result.parent, self.old.parent)
        self.assertEqual(set(self.root.iterdir()), {self.old, result})
        self.assertEqual({name: (self.old / name).read_bytes() for name in self.original}, self.original)
        self.assertEqual((result / '대지모델.skp').read_bytes(), b'rendered')
        evidence = json.loads((result / 'GLB재생성.json').read_bytes())
        self.assertEqual(evidence['sourceHashes']['model.json'], hashlib.sha256(self.original['model.json']).hexdigest())
        self.assertEqual(evidence['reopened'], 1)
        self.assertNotIn(str(self.picked), (result / 'input.json').read_text(encoding='utf8'))
        audit.assert_called_once_with(result)
        view.assert_not_called()

    def test_no_matches_leaves_no_sibling_and_sketchup_is_untouched(self):
        with (patch.object(glb_replay, 'prepare', return_value=dict(status='held', items=[], reason='대조 보류')),
              patch.object(glb_replay.run, '_application') as application):
            with self.assertRaisesRegex(ValueError, '대조 보류'):
                glb_replay.replay(self.old, self.picked)
        application.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.old])

    def test_native_verification_failure_removes_only_staged_result(self):
        with (patch.object(glb_replay, 'prepare', return_value=self.glb),
              patch.object(glb_replay.run, '_application', return_value=('exe', 'template')),
              patch.object(glb_replay.run, '_render', side_effect=glb_replay.run._BuildingGLBVerificationError('changed'))):
            with self.assertRaisesRegex(ValueError, '증거가 일치'):
                glb_replay.replay(self.old, self.picked)
        self.assertEqual(list(self.root.iterdir()), [self.old])
        self.assertEqual((self.old / '대지모델.skp').read_bytes(), self.original['대지모델.skp'])


if __name__ == '__main__':
    unittest.main()
