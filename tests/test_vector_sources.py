"""Conservative ground link elevations and photo-free reporting."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from shapely.geometry import box, LineString

from jijeokdo.site3d import actual, lane_elevation as lane, run


class RoadHeight(TestCase):
    def setUp(self):
        self.nodes=[[0.,0.,0.,0.,0.],[-2.,-2.,0.,0.,0.],[2.,-2.,0.,0.,0.],[0.,2.,0.,0.,0.]]
        self.triangles=[[0,1,2],[0,2,3],[0,3,1]]
        self.rows=[(dict(id='A',roadtype='1',linktype='6',r_linkid='B',updatedate='2023'),
                    LineString([(-6,1.5,10.03),(6,1.5,10.03)])),
                   (dict(id='B',roadtype='1',linktype='6',l_linkid='A',updatedate='2023'),
                    LineString([(-6,-1.5,10.09),(6,-1.5,10.09)]))]

    def compute(self, **overrides):
        args=dict(fill=[0],triangles=self.triangles,origin=[0.,0.,10.],network=self.rows,
                  roads=[box(-8,-8,8,8)],site=box(22,22,24,24),obstacles=[])
        return lane.refine(self.nodes,**{**args,**overrides})

    def test_link_interpolation_is_proposal_only(self):
        result=self.compute()
        self.assertEqual(result['applied'],1)
        self.assertEqual(result['changes'][0]['links'],['A','B'])
        self.assertEqual(result['changes'][0]['afterEl'],10.06)
        self.assertEqual(self.nodes[0][2],0.)

    def test_no_source_points_boundaries_or_obstacles(self):
        for kwargs in (dict(fill=[]),dict(roads=[]),dict(site=box(4,4,5,5)),
                       dict(obstacles=[box(-6,-2,-4,1)]),dict(roads=[box(-1,-1,1,1)])):
            self.assertEqual(self.compute(**kwargs)['applied'],0)

    def test_ambiguous_date_tunnel_grade_and_missing_z(self):
        left,right=self.rows
        for props in (dict(l_linkid='C'),dict(updatedate='2024'),dict(roadtype='4'),dict(linktype='1')):
            self.assertFalse(self.compute(network=[left,({**right[0],**props},right[1])])['changes'])
        self.assertFalse(self.compute(network=[left,(right[0],LineString([(-6,-1.5),(6,-1.5)]))])['changes'])
        self.assertFalse(self.compute(network=[left,right,(dict(roadtype='3'),left[1])])['changes'])
        self.assertFalse(self.compute(origin=[0,0,9])['changes'])
        self.nodes[2][2]=1.
        self.assertFalse(self.compute()['changes'])

    def test_no_extrapolation_and_no_opposite_lanes(self):
        a,b=(g for _,g in self.rows)
        from shapely.geometry import Point
        for point in (Point(0,2),Point(6,0),Point(2,-3)):
            self.assertIsNone(lane.between(a,b,point))
        self.assertIsNone(lane.between(a,b.reverse(),Point(0,0)))

    def test_provenance_without_municipal_data(self):
        with TemporaryDirectory() as directory:
            f=Path(directory)
            actual.provenance(f,dict(detail=dict(laneElevation=self.compute()),origin=[0,0,10],
                                     buildings=[dict(estimated=True)]))
            self.assertIn('층수로 높이를 계산한 건물 1동',(f/'기본모델_자료구분.txt').read_text('utf-8-sig'))
            self.assertEqual(json.loads((f/'도로차로표고.json').read_bytes())['applied'],1)

    def test_empty_photo_folder_does_not_query_a_catalogue(self):
        from jijeokdo.site3d import ortho
        with TemporaryDirectory() as directory, patch.object(ortho,'catalogue') as catalogue:
            folder=Path(directory)/'site'/'run'
            folder.mkdir(parents=True)
            self.assertEqual(ortho.receive(folder,{}),[])
            (Path(directory)/'정사영상').mkdir()
            (Path(directory)/'정사영상'/'broken.zip').write_bytes(b'incomplete')
            self.assertEqual(ortho.receive(folder,{},output='3DM'),[])
            catalogue.assert_not_called()

    def test_plain_even_if_environment_would_request_imagery(self):
        with patch.object(run,'_site_env',return_value={}),patch.object(run,'_launch') as launch:
            run._open_live(None,Path('.'),Path('x.skp'),{},False)
            self.assertEqual(launch.call_args.kwargs['extra_env']['SITEPLAN_PLAIN'],'1')
            run._open_live(None,Path('.'),Path('x.skp'),{},False,plain=False)
            self.assertEqual(launch.call_args.kwargs['extra_env']['SITEPLAN_PLAIN'],'0')
