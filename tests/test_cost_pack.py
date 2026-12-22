import io
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

from jijeokdo.site3d import cost_pack


def fixture():
    base = io.BytesIO()
    with zipfile.ZipFile(base,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as archive:
        archive.writestr('materials/재질.png',b'original material')
        archive.writestr('model.dat',(b'derived geometry pattern with small values\n' * 60_000))
    original = bytearray(base.getvalue())
    with zipfile.ZipFile(io.BytesIO(original)) as archive:
        target = archive.getinfo('model.dat')
        central = original.rfind(b'PK\x01\x02',archive.start_dir,-22)
    struct.pack_into('<H',original,target.header_offset+6,6)
    struct.pack_into('<H',original,central+8,6)
    return cost_pack._MAGIC + b'siteplan-test-wrapper' + original


class CostPackTests(unittest.TestCase):
    def test_preserves_raw_archive_names_metadata_and_contents(self):
        raw = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'model.skp'
            path.write_bytes(raw)
            result = cost_pack.compact(path)
            revised = path.read_bytes()
        self.assertEqual(result['status'],'compacted')
        self.assertEqual(result['saved'],len(raw)-len(revised))
        with zipfile.ZipFile(io.BytesIO(raw)) as before, zipfile.ZipFile(io.BytesIO(revised)) as after:
            self.assertEqual(before.namelist(),after.namelist())
            self.assertIsNone(after.testzip())
            for name in before.namelist():
                self.assertEqual(before.read(name),after.read(name))
            target = before.getinfo('model.dat')
            central = raw.rfind(b'PK\x01\x02',before.start_dir,-22)
            start = target.header_offset
            self.assertEqual(raw[:start+18],revised[:start+18])
            self.assertEqual(raw[start+22:start+30+len('model.dat')],revised[start+22:start+30+len('model.dat')])
            self.assertEqual(raw[before.start_dir:central+20],revised[after.start_dir:central+20-result['saved']])
            self.assertEqual(raw[central+24:-6],revised[central+24-result['saved']:-6])
            self.assertEqual(raw[-2:],revised[-2:])

    def test_unsupported_or_corrupt_formats_remain_unchanged(self):
        raw = fixture()
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            target = archive.getinfo('model.dat')
        corrupted = bytearray(raw)
        corrupted[target.header_offset+30+len('model.dat')+2] ^= 0xFF
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'model.skp'
            cases = [raw[:-1], raw+b'detached signature', raw[len(cost_pack._MAGIC):], corrupted]
            for candidate in cases:
                with self.subTest(length=len(candidate)):
                    path.write_bytes(candidate)
                    result = cost_pack.compact(path)
                    self.assertEqual(result['saved'],0)
                    self.assertEqual(path.read_bytes(),candidate)
